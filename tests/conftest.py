"""
Pytest fixtures shared across all tests.

Fixtures
--------
local_data_dir : creates a temp directory seeded with sample input.json
sample_ticket_id  : the Jira ticket ID used in all tests
mock_llm          : a fully-configured MagicMock LLM that returns realistic
                    Plan and ReviewerOutput objects without hitting Bedrock

LLM mock strategy
-----------------
`build_planner_node` and `build_reviewer_node` each call
`llm.with_structured_output(Schema)` once at build-time.
We route the mock return value based on the schema class name so the
planner and reviewer get independent AsyncMock callables.

Retry scenario (test_retry_loop):
  planner call 1 → Plan v1
  reviewer call 1 → score=60 (rejected)
  planner call 2 → Plan v2
  reviewer call 2 → score=88 (approved) ← exits loop
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import boto3
import pytest
from moto import mock_aws

from digital_worker.agents.planner.schema import Plan, ReviewerOutput, TerraformPlanStep

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

TEST_TICKET_ID = "INFRA-9999"
TEST_S3_BUCKET = "stt-digital-worker-state"


SAMPLE_ORG_KNOWLEDGE = {
    "organization": {
        "name": "acme-corp",
        "aws_account_id": "123456789012",
        "default_region": "us-east-2",
        "environments": ["dev", "qa", "uat", "prod"],
        "tfe_role": "arn:aws:iam::{account}:role/tfe-role",
    },
    "naming_convention": {
        "pattern": "{org}-{env}-{service}-{resource}",
        "example": "acme-dev-api-lambda",
    },
    "provider_config": {
        "source": "localterraform.com/SSC/aws",
        "version": ">=5.0.0, <6.0.0",
        "required_version": ">= 1.9",
        "l1_alias": "aws.target_region",
        "l2_alias": "aws.region1",
    },
}


# ---------------------------------------------------------------------------
# Sample data — mirrors the real S3 input.json schema
# ---------------------------------------------------------------------------

SAMPLE_INPUT = {
    "jira_ticket_id": TEST_TICKET_ID,
    "title": "Provision VPC with Public and Private Subnets",
    "description": (
        "We need a new AWS VPC in us-east-1 for the payments service. "
        "Requirements:\n"
        "- CIDR 10.10.0.0/16\n"
        "- 2 public subnets (10.10.1.0/24, 10.10.2.0/24) in AZs us-east-1a and us-east-1b\n"
        "- 2 private subnets (10.10.10.0/24, 10.10.20.0/24)\n"
        "- Internet Gateway attached to public subnets\n"
        "- NAT Gateway in each public subnet for private subnet egress\n"
        "- Security group: allow HTTPS inbound from 0.0.0.0/0 on public, "
        "deny all other inbound on private\n"
        "- VPC Flow Logs enabled, shipped to CloudWatch Logs\n"
        "- All resources tagged: Environment=prod, Team=payments, CostCenter=CC-402"
    ),
    "requester": "alice@example.com",
    "priority": "high",
    "context": (
        "This VPC will host the payments ECS cluster. "
        "The account is 123456789012 in us-east-1. "
        "Terraform module: terraform-aws-modules/vpc/aws version ~> 5.0"
    ),
}


# ---------------------------------------------------------------------------
# Canned LLM responses
# ---------------------------------------------------------------------------

def _make_plan_v1() -> Plan:
    """Canned Plan returned by the planner on the first attempt."""
    return Plan(
        jira_ticket_id=TEST_TICKET_ID,
        title="VPC with Public/Private Subnets — INFRA-9999",
        version=1,
        planner_notes=(
            "Using terraform-aws-modules/vpc/aws ~> 5.0. "
            "NAT Gateways placed in each AZ for HA."
        ),
        steps=[
            TerraformPlanStep(
                id="step_01",
                name="Create VPC",
                resource_type="aws_vpc",
                description="Provision the base VPC with CIDR 10.10.0.0/16.",
                dependencies=[],
                terraform_hint="enable_dns_hostnames=true, enable_dns_support=true",
            ),
            TerraformPlanStep(
                id="step_02",
                name="Create Internet Gateway",
                resource_type="aws_internet_gateway",
                description="Attach an IGW to the VPC for public subnet internet access.",
                dependencies=["step_01"],
            ),
            TerraformPlanStep(
                id="step_03",
                name="Create Public Subnets",
                resource_type="aws_subnet",
                description="Two public subnets in us-east-1a and us-east-1b.",
                dependencies=["step_01"],
                terraform_hint="map_public_ip_on_launch=true",
            ),
            TerraformPlanStep(
                id="step_04",
                name="Create Private Subnets",
                resource_type="aws_subnet",
                description="Two private subnets in us-east-1a and us-east-1b.",
                dependencies=["step_01"],
            ),
            TerraformPlanStep(
                id="step_05",
                name="Create Elastic IPs for NAT Gateways",
                resource_type="aws_eip",
                description="One EIP per public subnet for NAT Gateway allocation.",
                dependencies=["step_02"],
                terraform_hint="domain='vpc'",
            ),
            TerraformPlanStep(
                id="step_06",
                name="Create NAT Gateways",
                resource_type="aws_nat_gateway",
                description="One NAT Gateway per public subnet for private egress.",
                dependencies=["step_03", "step_05"],
            ),
            TerraformPlanStep(
                id="step_07",
                name="Create Route Tables",
                resource_type="aws_route_table",
                description=(
                    "Public route table: 0.0.0.0/0 → IGW. "
                    "Private route tables: 0.0.0.0/0 → NAT Gateway."
                ),
                dependencies=["step_02", "step_06"],
            ),
            TerraformPlanStep(
                id="step_08",
                name="Create Security Groups",
                resource_type="aws_security_group",
                description=(
                    "Public SG: allow HTTPS inbound (443) from 0.0.0.0/0. "
                    "Private SG: deny all inbound."
                ),
                dependencies=["step_01"],
            ),
            TerraformPlanStep(
                id="step_09",
                name="Enable VPC Flow Logs",
                resource_type="aws_flow_log",
                description="Ship VPC Flow Logs to CloudWatch Logs group /vpc/flow-logs.",
                dependencies=["step_01"],
                terraform_hint="traffic_type='ALL', iam_role_arn=<flow-logs-role>",
            ),
        ],
        generated_at=datetime.now(timezone.utc),
    )


def _make_plan_v2() -> Plan:
    """Slightly improved Plan returned on the second attempt after reviewer rejection."""
    plan = _make_plan_v1()
    return plan.model_copy(
        update={
            "version": 2,
            "planner_notes": (
                "v2: Added IAM role for VPC Flow Logs (reviewer feedback). "
                "Tags block added to all resources."
            ),
            "steps": plan.steps + [
                TerraformPlanStep(
                    id="step_10",
                    name="Create IAM Role for VPC Flow Logs",
                    resource_type="aws_iam_role",
                    description=(
                        "IAM role with CloudWatch Logs permissions for VPC Flow Logs delivery."
                    ),
                    dependencies=[],
                    terraform_hint=(
                        "Attach AmazonVPCFlowLogsFullAccess-equivalent inline policy"
                    ),
                ),
            ],
        }
    )


def _make_reviewer_reject() -> ReviewerOutput:
    """First reviewer response — rejects the plan (score < 80)."""
    return ReviewerOutput(
        score=62,
        feedback=(
            "The plan is largely correct but is missing a dedicated IAM Role resource "
            "for VPC Flow Logs delivery to CloudWatch. The flow_log resource references "
            "an iam_role_arn but there is no step that creates it. Add an aws_iam_role "
            "step and update step_09's dependencies accordingly. "
            "Also ensure all resource steps include a 'tags' terraform_hint referencing "
            "the required tag map."
        ),
        approved=False,
        reviewed_at=datetime.now(timezone.utc),
    )


def _make_reviewer_approve() -> ReviewerOutput:
    """Second reviewer response — approves the plan (score >= 80)."""
    return ReviewerOutput(
        score=88,
        feedback=(
            "Plan v2 is complete and well-structured. "
            "All required resources are present with correct dependency ordering. "
            "Security group rules are appropriate. "
            "IAM role for Flow Logs is now included. "
            "Minor suggestion: consider adding aws_cloudwatch_log_group as an explicit step, "
            "but this is optional if the Flow Logs resource creates it implicitly."
        ),
        approved=True,
        reviewed_at=datetime.now(timezone.utc),
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="function")
def local_data_dir(tmp_path: Path) -> str:
    """
    Create a temporary local data directory seeded with sample input.json
    and org_knowledge.json.

    Local layout created:
        {tmp_path}/org_knowledge.json
        {tmp_path}/sessions/INFRA-9999/input.json
    """
    session_dir = tmp_path / "sessions" / TEST_TICKET_ID
    session_dir.mkdir(parents=True)
    (session_dir / "input.json").write_text(
        json.dumps(SAMPLE_INPUT, indent=2), encoding="utf-8"
    )
    (tmp_path / "org_knowledge.json").write_text(
        json.dumps(SAMPLE_ORG_KNOWLEDGE, indent=2), encoding="utf-8"
    )
    return str(tmp_path)


@pytest.fixture(scope="function")
def s3_client():
    """
    Return a moto-mocked boto3 S3 client.

    The mock_aws context manager intercepts all boto3 S3 calls so no real
    AWS credentials are needed.
    """
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        yield client


@pytest.fixture(scope="function")
def s3_bucket(s3_client):
    """
    Create a moto-mocked S3 bucket and seed it with sample data.

    Seeded objects:
        org_knowledge.json                          ← bucket root
        sessions/INFRA-9999/input.json              ← sample session input
    """
    s3_client.create_bucket(Bucket=TEST_S3_BUCKET)

    # Seed org_knowledge.json at bucket root
    s3_client.put_object(
        Bucket=TEST_S3_BUCKET,
        Key="org_knowledge.json",
        Body=json.dumps(SAMPLE_ORG_KNOWLEDGE, indent=2),
        ContentType="application/json",
    )

    # Seed session input.json
    s3_client.put_object(
        Bucket=TEST_S3_BUCKET,
        Key=f"sessions/{TEST_TICKET_ID}/input.json",
        Body=json.dumps(SAMPLE_INPUT, indent=2),
        ContentType="application/json",
    )

    return TEST_S3_BUCKET


@pytest.fixture(scope="function")
def sample_ticket_id():
    return TEST_TICKET_ID


@pytest.fixture(scope="function")
def mock_llm():
    """
    LLM mock that returns canned Plan and ReviewerOutput objects.

    Planner calls:   call 1 → Plan v1,  call 2 → Plan v2
    Reviewer calls:  call 1 → reject,   call 2 → approve
    """
    # ----------------------------------------------------------------
    # Planner structured mock (returns Plan objects)
    # ----------------------------------------------------------------
    planner_structured = AsyncMock()
    planner_structured.ainvoke = AsyncMock(
        side_effect=[_make_plan_v1(), _make_plan_v2()]
    )

    # ----------------------------------------------------------------
    # Reviewer structured mock (returns ReviewerOutput objects)
    # ----------------------------------------------------------------
    reviewer_structured = AsyncMock()
    reviewer_structured.ainvoke = AsyncMock(
        side_effect=[_make_reviewer_reject(), _make_reviewer_approve()]
    )

    # ----------------------------------------------------------------
    # Base LLM mock — route with_structured_output by schema class name
    # ----------------------------------------------------------------
    llm = MagicMock()
    llm.bind_tools.return_value = llm  # bind_tools returns itself

    def _with_structured_output(schema):
        name = getattr(schema, "__name__", str(schema))
        if name == "Plan":
            return planner_structured
        if name == "ReviewerOutput":
            return reviewer_structured
        raise ValueError(f"Unexpected schema in mock: {name}")

    llm.with_structured_output.side_effect = _with_structured_output
    return llm

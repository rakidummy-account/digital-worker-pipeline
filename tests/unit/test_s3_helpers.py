"""
Unit tests for Planner helper functions.

Tests cover:
- _load_input_local reads seeded input.json correctly from local filesystem
- _load_input_local raises FileNotFoundError on missing file
- _save_plan_s3 writes plan.json and messages to correct S3 keys

Requirements: 2.1, 2.2, 2.3, 2.4
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from digital_worker.agents.planner.agent import (
    _load_input_local,
    _save_plan_s3,
    _s3_key_messages,
    _s3_key_plan,
)
from digital_worker.agents.planner.schema import Plan, TerraformPlanStep
from tests.conftest import SAMPLE_INPUT, TEST_S3_BUCKET, TEST_TICKET_ID


class TestLoadInputLocal:
    """Tests for _load_input_local."""

    def test_reads_seeded_input(self, local_data_dir):
        """_load_input_local returns the seeded input.json dict."""
        result = _load_input_local(local_data_dir, TEST_TICKET_ID)
        assert result == SAMPLE_INPUT
        assert result["jira_ticket_id"] == TEST_TICKET_ID
        assert result["requester"] == "alice@example.com"

    def test_raises_file_not_found_on_missing_file(self, local_data_dir):
        """_load_input_local raises FileNotFoundError when the file doesn't exist."""
        with pytest.raises(FileNotFoundError, match="Input file not found"):
            _load_input_local(local_data_dir, "NONEXISTENT-999")


class TestSavePlanS3:
    """Tests for _save_plan_s3."""

    def test_writes_plan_and_messages(self, s3_client, s3_bucket):
        """_save_plan_s3 writes plan.json and messages/planner_v{n}.json to S3."""
        plan = Plan(
            jira_ticket_id=TEST_TICKET_ID,
            title="Test Plan",
            version=1,
            steps=[
                TerraformPlanStep(
                    id="step_01",
                    name="Create VPC",
                    resource_type="aws_vpc",
                    description="Base VPC",
                    dependencies=[],
                )
            ],
            generated_at=datetime.now(timezone.utc),
        )

        plan_uri, msg_uri = _save_plan_s3(s3_client, s3_bucket, plan)

        # Verify URIs
        assert plan_uri == f"s3://{TEST_S3_BUCKET}/sessions/{TEST_TICKET_ID}/plan.json"
        assert msg_uri == f"s3://{TEST_S3_BUCKET}/sessions/{TEST_TICKET_ID}/messages/planner_v1.json"

        # Verify plan.json content in S3
        plan_obj = s3_client.get_object(
            Bucket=s3_bucket, Key=_s3_key_plan(TEST_TICKET_ID)
        )
        plan_data = json.loads(plan_obj["Body"].read())
        assert plan_data["jira_ticket_id"] == TEST_TICKET_ID
        assert plan_data["title"] == "Test Plan"
        assert len(plan_data["steps"]) == 1

        # Verify messages file content in S3
        msg_obj = s3_client.get_object(
            Bucket=s3_bucket, Key=_s3_key_messages(TEST_TICKET_ID, 1)
        )
        msg_data = json.loads(msg_obj["Body"].read())
        assert msg_data["jira_ticket_id"] == TEST_TICKET_ID
        assert msg_data["version"] == 1

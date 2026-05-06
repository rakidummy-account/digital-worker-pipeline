"""
Integration tests for the planning subgraph.

Input (input.json, org_knowledge.json) is read from local data directory.
Outputs (plan.json, messages) are written to mocked S3.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import boto3
import pytest
from moto import mock_aws

from digital_worker.agents.planner.schema import (
    MAX_PLANNER_RETRIES,
    Plan,
    ReviewerOutput,
    TerraformPlanStep,
    ToDoStatus,
)
from digital_worker.graphs.subgraphs.planning_subgraph import build_planning_subgraph

from tests.conftest import TEST_TICKET_ID, TEST_S3_BUCKET


def _initial_state(ticket_id: str = TEST_TICKET_ID, data_dir: str = "") -> dict:
    from pathlib import Path
    return {
        "jira_ticket_id": ticket_id,
        "input_uri": str(Path(data_dir) / "sessions" / ticket_id / "input.json"),
        "retry_count": 0,
        "todo_list": [],
        "messages": [],
    }


def _make_approve_llm(mock_llm, plan_version: int = 1) -> MagicMock:
    planner_structured = AsyncMock()
    planner_structured.ainvoke = AsyncMock(
        return_value=Plan(
            jira_ticket_id=TEST_TICKET_ID, title="Test Plan", version=plan_version,
            steps=[TerraformPlanStep(id="step_01", name="Create VPC", resource_type="aws_vpc", description="Base VPC", dependencies=[])],
            generated_at=datetime.now(timezone.utc),
        )
    )
    reviewer_structured = AsyncMock()
    reviewer_structured.ainvoke = AsyncMock(
        return_value=ReviewerOutput(score=90, feedback="Plan is complete.", approved=True, reviewed_at=datetime.now(timezone.utc))
    )
    def _route(schema):
        name = getattr(schema, "__name__", str(schema))
        if name == "Plan": return planner_structured
        if name == "ReviewerOutput": return reviewer_structured
        raise ValueError(f"Unexpected schema: {name}")
    mock_llm.with_structured_output.side_effect = _route
    return mock_llm


def _make_always_reject_llm() -> MagicMock:
    llm = MagicMock()
    llm.bind_tools.return_value = llm
    plan_v = [1]
    async def _plan_ainvoke(_messages):
        p = Plan(jira_ticket_id=TEST_TICKET_ID, title="Test Plan", version=plan_v[0],
                 steps=[TerraformPlanStep(id="step_01", name="Create VPC", resource_type="aws_vpc", description="Base VPC", dependencies=[])],
                 generated_at=datetime.now(timezone.utc))
        plan_v[0] += 1
        return p
    async def _review_ainvoke(_messages):
        return ReviewerOutput(score=40, feedback="Always missing.", approved=False, reviewed_at=datetime.now(timezone.utc))
    planner_structured = AsyncMock()
    planner_structured.ainvoke = AsyncMock(side_effect=_plan_ainvoke)
    reviewer_structured = AsyncMock()
    reviewer_structured.ainvoke = AsyncMock(side_effect=_review_ainvoke)
    def _route(schema):
        name = getattr(schema, "__name__", str(schema))
        if name == "Plan": return planner_structured
        if name == "ReviewerOutput": return reviewer_structured
        raise ValueError(f"Unexpected schema: {name}")
    llm.with_structured_output.side_effect = _route
    return llm


class TestPlannerHappyPath:
    @pytest.mark.asyncio
    async def test_plan_approved_first_attempt(self, s3_bucket, local_data_dir, mock_llm):
        llm = _make_approve_llm(mock_llm)
        graph = build_planning_subgraph(llm=llm, s3_bucket=s3_bucket, data_dir=local_data_dir)
        result = await graph.ainvoke(_initial_state(data_dir=local_data_dir))
        assert result["plan"] is not None
        assert result["plan"]["jira_ticket_id"] == TEST_TICKET_ID
        assert result["reviewer_output"]["approved"] is True
        assert result.get("error") is None
        assert result.get("plan_uri") is not None
        assert result["plan_uri"].startswith("s3://")
        assert result["retry_count"] == 1


class TestPlannerRetryLoop:
    @pytest.mark.asyncio
    async def test_plan_approved_after_one_rejection(self, s3_bucket, local_data_dir, mock_llm):
        graph = build_planning_subgraph(llm=mock_llm, s3_bucket=s3_bucket, data_dir=local_data_dir)
        result = await graph.ainvoke(_initial_state(data_dir=local_data_dir))
        assert result["retry_count"] == 2
        assert result["plan"]["version"] == 2
        assert result["reviewer_output"]["approved"] is True
        assert result.get("error") is None
        assert len(result["messages"]) >= 4

    @pytest.mark.asyncio
    async def test_reviewer_feedback_present_in_second_attempt(self, s3_bucket, local_data_dir, mock_llm):
        graph = build_planning_subgraph(llm=mock_llm, s3_bucket=s3_bucket, data_dir=local_data_dir)
        result = await graph.ainvoke(_initial_state(data_dir=local_data_dir))
        assert result["plan"]["version"] == 2


class TestPlannerMaxRetriesExhausted:
    @pytest.mark.asyncio
    async def test_plan_fails_after_max_retries(self, s3_bucket, local_data_dir):
        llm = _make_always_reject_llm()
        graph = build_planning_subgraph(llm=llm, s3_bucket=s3_bucket, data_dir=local_data_dir)
        result = await graph.ainvoke(_initial_state(data_dir=local_data_dir))
        assert result["retry_count"] == MAX_PLANNER_RETRIES
        assert result.get("error") is not None
        assert "failed" in result["error"].lower()
        assert result["plan"] is not None
        assert result["reviewer_output"]["approved"] is False


class TestS3Artifacts:
    @pytest.mark.asyncio
    async def test_input_loaded_from_local(self, s3_bucket, local_data_dir, mock_llm):
        llm = _make_approve_llm(mock_llm)
        graph = build_planning_subgraph(llm=llm, s3_bucket=s3_bucket, data_dir=local_data_dir)
        result = await graph.ainvoke(_initial_state(data_dir=local_data_dir))
        pi = result.get("planner_input")
        assert pi is not None
        assert pi["jira_ticket_id"] == TEST_TICKET_ID
        assert pi["requester"] == "alice@example.com"
        assert "VPC" in pi["title"]

    @pytest.mark.asyncio
    async def test_plan_json_written_to_s3(self, s3_bucket, s3_client, local_data_dir, mock_llm):
        llm = _make_approve_llm(mock_llm)
        graph = build_planning_subgraph(llm=llm, s3_bucket=s3_bucket, data_dir=local_data_dir)
        await graph.ainvoke(_initial_state(data_dir=local_data_dir))
        plan_key = f"sessions/{TEST_TICKET_ID}/plan.json"
        response = s3_client.get_object(Bucket=s3_bucket, Key=plan_key)
        plan_data = json.loads(response["Body"].read())
        assert plan_data["jira_ticket_id"] == TEST_TICKET_ID
        assert len(plan_data["steps"]) > 0

    @pytest.mark.asyncio
    async def test_message_artifact_written_to_s3(self, s3_bucket, s3_client, local_data_dir, mock_llm):
        llm = _make_approve_llm(mock_llm)
        graph = build_planning_subgraph(llm=llm, s3_bucket=s3_bucket, data_dir=local_data_dir)
        await graph.ainvoke(_initial_state(data_dir=local_data_dir))
        msg_key = f"sessions/{TEST_TICKET_ID}/messages/planner_v1.json"
        response = s3_client.get_object(Bucket=s3_bucket, Key=msg_key)
        assert len(response["Body"].read().decode("utf-8")) > 0

    @pytest.mark.asyncio
    async def test_both_version_artifacts_written_on_retry(self, s3_bucket, s3_client, local_data_dir, mock_llm):
        graph = build_planning_subgraph(llm=mock_llm, s3_bucket=s3_bucket, data_dir=local_data_dir)
        await graph.ainvoke(_initial_state(data_dir=local_data_dir))
        for version in [1, 2]:
            msg_key = f"sessions/{TEST_TICKET_ID}/messages/planner_v{version}.json"
            response = s3_client.get_object(Bucket=s3_bucket, Key=msg_key)
            assert len(response["Body"].read().decode("utf-8")) > 0


class TestToDoTracking:
    @pytest.mark.asyncio
    async def test_todo_list_populated(self, s3_bucket, local_data_dir, mock_llm):
        llm = _make_approve_llm(mock_llm)
        graph = build_planning_subgraph(llm=llm, s3_bucket=s3_bucket, data_dir=local_data_dir)
        result = await graph.ainvoke(_initial_state(data_dir=local_data_dir))
        todo_list = result.get("todo_list", [])
        assert len(todo_list) >= 2
        def _get(item, key): return item[key] if isinstance(item, dict) else getattr(item, key)
        node_names = {_get(item, "node_name") for item in todo_list}
        assert "planner_node" in node_names
        assert "reviewer_node" in node_names

    @pytest.mark.asyncio
    async def test_todo_items_have_timestamps(self, s3_bucket, local_data_dir, mock_llm):
        llm = _make_approve_llm(mock_llm)
        graph = build_planning_subgraph(llm=llm, s3_bucket=s3_bucket, data_dir=local_data_dir)
        result = await graph.ainvoke(_initial_state(data_dir=local_data_dir))
        for item in result.get("todo_list", []):
            def _get(obj, key): return obj[key] if isinstance(obj, dict) else getattr(obj, key)
            if _get(item, "status") == ToDoStatus.COMPLETED:
                assert _get(item, "completed_at") is not None


class TestStateShape:
    @pytest.mark.asyncio
    async def test_all_state_keys_present(self, s3_bucket, local_data_dir, mock_llm):
        llm = _make_approve_llm(mock_llm)
        graph = build_planning_subgraph(llm=llm, s3_bucket=s3_bucket, data_dir=local_data_dir)
        result = await graph.ainvoke(_initial_state(data_dir=local_data_dir))
        for key in ["jira_ticket_id", "input_uri", "planner_input", "plan", "plan_uri", "reviewer_output", "retry_count", "todo_list", "messages"]:
            assert key in result, f"Expected state key '{key}' not found"

    @pytest.mark.asyncio
    async def test_plan_has_correct_structure(self, s3_bucket, local_data_dir, mock_llm):
        llm = _make_approve_llm(mock_llm)
        graph = build_planning_subgraph(llm=llm, s3_bucket=s3_bucket, data_dir=local_data_dir)
        result = await graph.ainvoke(_initial_state(data_dir=local_data_dir))
        plan = result["plan"]
        assert "jira_ticket_id" in plan
        assert "steps" in plan
        assert len(plan["steps"]) > 0
        for step in plan["steps"]:
            for field in ["id", "name", "resource_type", "description", "dependencies"]:
                assert field in step

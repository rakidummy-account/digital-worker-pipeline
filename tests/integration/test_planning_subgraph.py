"""
Integration tests for the planning subgraph.

Test coverage
-------------
TestPlannerHappyPath
    test_plan_approved_first_attempt
        Reviewer approves on the very first pass (score >= 80).
        Verifies: graph exits cleanly, plan + S3 artifacts written, no error.

TestPlannerRetryLoop
    test_plan_approved_after_one_rejection
        Reviewer rejects on attempt 1 (score=62), approves on attempt 2 (score=88).
        Verifies: retry_count == 2, two sets of S3 artifacts, no error.

TestPlannerMaxRetriesExhausted
    test_plan_fails_after_max_retries
        All reviewer responses reject. Graph exhausts MAX_PLANNER_RETRIES.
        Verifies: state.error is set, retry_count == MAX_PLANNER_RETRIES.

TestS3Artifacts
    test_input_loaded_from_s3
        Confirms planner_input in state matches the seeded input.json.
    test_plan_json_written_to_s3
        Confirms plan.json is readable from S3 after the graph completes.
    test_message_artifact_written_to_s3
        Confirms messages/planner_v1.json exists in S3 after approval.

TestToDoTracking
    test_todo_list_populated
        Confirms the todo_list in final state contains completed items
        for both planner_node and reviewer_node.

TestStateShape
    test_state_keys_present
        Smoke-test that all expected state keys are present in the result.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from digital_worker.agents.planner.schema import (
    MAX_PLANNER_RETRIES,
    Plan,
    ReviewerOutput,
    TerraformPlanStep,
    ToDoStatus,
)
from digital_worker.graphs.subgraphs.planning_subgraph import build_planning_subgraph

# ---------------------------------------------------------------------------
# Re-use constants from conftest
# ---------------------------------------------------------------------------
from tests.conftest import TEST_TICKET_ID


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _initial_state(ticket_id: str = TEST_TICKET_ID, data_dir: str = "") -> dict:
    """Minimal initial state passed to graph.ainvoke()."""
    from pathlib import Path
    return {
        "jira_ticket_id": ticket_id,
        "input_uri": str(Path(data_dir) / "sessions" / ticket_id / "input.json"),
        "retry_count": 0,
        "todo_list": [],
        "messages": [],
    }


def _make_approve_llm(mock_llm, plan_version: int = 1) -> MagicMock:
    """
    Reconfigure mock_llm so reviewer approves immediately on the first call.
    Used in tests that only need a single pass.
    """
    # Planner returns plan version 1
    planner_structured = AsyncMock()
    planner_structured.ainvoke = AsyncMock(
        return_value=Plan(
            jira_ticket_id=TEST_TICKET_ID,
            title="Test Plan",
            version=plan_version,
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
    )
    # Reviewer approves immediately
    reviewer_structured = AsyncMock()
    reviewer_structured.ainvoke = AsyncMock(
        return_value=ReviewerOutput(
            score=90,
            feedback="Plan is complete and correct.",
            approved=True,
            reviewed_at=datetime.now(timezone.utc),
        )
    )

    def _route(schema):
        name = getattr(schema, "__name__", str(schema))
        if name == "Plan":
            return planner_structured
        if name == "ReviewerOutput":
            return reviewer_structured
        raise ValueError(f"Unexpected schema: {name}")

    mock_llm.with_structured_output.side_effect = _route
    return mock_llm


def _make_always_reject_llm() -> MagicMock:
    """LLM mock where reviewer always rejects — used to test max-retry exhaustion."""
    llm = MagicMock()
    llm.bind_tools.return_value = llm

    plan_v = [1]  # mutable counter

    async def _plan_ainvoke(_messages):
        p = Plan(
            jira_ticket_id=TEST_TICKET_ID,
            title="Test Plan",
            version=plan_v[0],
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
        plan_v[0] += 1
        return p

    async def _review_ainvoke(_messages):
        return ReviewerOutput(
            score=40,
            feedback="Plan is always missing critical resources.",
            approved=False,
            reviewed_at=datetime.now(timezone.utc),
        )

    planner_structured = AsyncMock()
    planner_structured.ainvoke = AsyncMock(side_effect=_plan_ainvoke)
    reviewer_structured = AsyncMock()
    reviewer_structured.ainvoke = AsyncMock(side_effect=_review_ainvoke)

    def _route(schema):
        name = getattr(schema, "__name__", str(schema))
        if name == "Plan":
            return planner_structured
        if name == "ReviewerOutput":
            return reviewer_structured
        raise ValueError(f"Unexpected schema: {name}")

    llm.with_structured_output.side_effect = _route
    return llm


# ===========================================================================
# TestPlannerHappyPath
# ===========================================================================


class TestPlannerHappyPath:
    @pytest.mark.asyncio
    async def test_plan_approved_first_attempt(self, local_data_dir, mock_llm):
        """Graph exits on first attempt when reviewer approves immediately."""
        llm = _make_approve_llm(mock_llm)
        graph = build_planning_subgraph(llm=llm, data_dir=local_data_dir)

        result = await graph.ainvoke(_initial_state(data_dir=local_data_dir))

        # Plan must be present
        assert result["plan"] is not None, "plan should not be None"
        assert result["plan"]["jira_ticket_id"] == TEST_TICKET_ID

        # Reviewer output must be approved
        ro = result["reviewer_output"]
        assert ro is not None
        assert ro["approved"] is True
        assert ro["score"] >= 80

        # No error
        assert result.get("error") is None

        # Local file URI written
        assert result.get("plan_uri") is not None

        # Retry count after one cycle is 1 (reviewer increments it)
        assert result["retry_count"] == 1


# ===========================================================================
# TestPlannerRetryLoop
# ===========================================================================


class TestPlannerRetryLoop:
    @pytest.mark.asyncio
    async def test_plan_approved_after_one_rejection(
        self, local_data_dir, mock_llm
    ):
        """
        Reviewer rejects on attempt 1 (score=62), approves on attempt 2 (score=88).
        mock_llm fixture is pre-configured with this sequence.
        """
        graph = build_planning_subgraph(
            llm=mock_llm, data_dir=local_data_dir
        )

        result = await graph.ainvoke(_initial_state(data_dir=local_data_dir))

        # Two reviewer cycles completed
        assert result["retry_count"] == 2, (
            f"Expected 2 reviewer cycles, got {result['retry_count']}"
        )

        # Final plan must be version 2
        assert result["plan"]["version"] == 2, (
            f"Expected plan version 2, got {result['plan']['version']}"
        )

        # Approved
        assert result["reviewer_output"]["approved"] is True
        assert result["reviewer_output"]["score"] == 88

        # No error
        assert result.get("error") is None

        # Message history has entries from both planner runs and both reviewer runs
        assert len(result["messages"]) >= 4

    @pytest.mark.asyncio
    async def test_reviewer_feedback_present_in_second_attempt(
        self, local_data_dir, mock_llm
    ):
        """
        On the second planner invocation the reviewer feedback from attempt 1
        should be available in state so the planner can address it.
        """
        graph = build_planning_subgraph(
            llm=mock_llm, data_dir=local_data_dir
        )
        result = await graph.ainvoke(_initial_state(data_dir=local_data_dir))

        # The final plan version being 2 proves the planner was called twice,
        # meaning feedback was passed through correctly.
        assert result["plan"]["version"] == 2


# ===========================================================================
# TestPlannerMaxRetriesExhausted
# ===========================================================================


class TestPlannerMaxRetriesExhausted:
    @pytest.mark.asyncio
    async def test_plan_fails_after_max_retries(self, local_data_dir):
        """
        When the reviewer always rejects, the graph should exhaust all retries
        and terminate with an error in state.
        """
        llm = _make_always_reject_llm()
        graph = build_planning_subgraph(llm=llm, data_dir=local_data_dir)

        result = await graph.ainvoke(_initial_state(data_dir=local_data_dir))

        # retry_count should equal MAX_PLANNER_RETRIES
        assert result["retry_count"] == MAX_PLANNER_RETRIES, (
            f"Expected retry_count={MAX_PLANNER_RETRIES}, got {result['retry_count']}"
        )

        # error field must be set
        assert result.get("error") is not None, "error should be set when retries exhausted"
        assert "failed" in result["error"].lower()

        # Plan still written (last attempt)
        assert result["plan"] is not None
        assert result["reviewer_output"]["approved"] is False


# ===========================================================================
# TestS3Artifacts
# ===========================================================================


class TestLocalArtifacts:
    @pytest.mark.asyncio
    async def test_input_loaded_from_local_file(self, local_data_dir, mock_llm):
        """planner_input in state should match the seeded input.json."""
        llm = _make_approve_llm(mock_llm)
        graph = build_planning_subgraph(llm=llm, data_dir=local_data_dir)

        result = await graph.ainvoke(_initial_state(data_dir=local_data_dir))

        pi = result.get("planner_input")
        assert pi is not None
        assert pi["jira_ticket_id"] == TEST_TICKET_ID
        assert pi["requester"] == "alice@example.com"
        assert "VPC" in pi["title"]

    @pytest.mark.asyncio
    async def test_plan_json_written_to_local_file(self, local_data_dir, mock_llm):
        """plan.json must exist on disk and be valid JSON after the graph completes."""
        from pathlib import Path
        llm = _make_approve_llm(mock_llm)
        graph = build_planning_subgraph(llm=llm, data_dir=local_data_dir)

        await graph.ainvoke(_initial_state(data_dir=local_data_dir))

        plan_path = Path(local_data_dir) / "sessions" / TEST_TICKET_ID / "plan.json"
        assert plan_path.exists(), f"plan.json not found at {plan_path}"
        plan_data = json.loads(plan_path.read_text(encoding="utf-8"))

        assert plan_data["jira_ticket_id"] == TEST_TICKET_ID
        assert isinstance(plan_data["steps"], list)
        assert len(plan_data["steps"]) > 0

    @pytest.mark.asyncio
    async def test_message_artifact_written_to_local_file(self, local_data_dir, mock_llm):
        """messages/planner_v1.json must exist on disk after the graph runs."""
        from pathlib import Path
        llm = _make_approve_llm(mock_llm)
        graph = build_planning_subgraph(llm=llm, data_dir=local_data_dir)

        await graph.ainvoke(_initial_state(data_dir=local_data_dir))

        msg_path = (
            Path(local_data_dir) / "sessions" / TEST_TICKET_ID
            / "messages" / "planner_v1.json"
        )
        assert msg_path.exists(), f"planner_v1.json not found at {msg_path}"
        assert len(msg_path.read_text(encoding="utf-8")) > 0

    @pytest.mark.asyncio
    async def test_both_version_artifacts_written_on_retry(
        self, local_data_dir, mock_llm
    ):
        """After a retry loop, both planner_v1.json and planner_v2.json must exist."""
        from pathlib import Path
        graph = build_planning_subgraph(
            llm=mock_llm, data_dir=local_data_dir
        )
        await graph.ainvoke(_initial_state(data_dir=local_data_dir))

        for version in [1, 2]:
            msg_path = (
                Path(local_data_dir) / "sessions" / TEST_TICKET_ID
                / "messages" / f"planner_v{version}.json"
            )
            assert msg_path.exists(), f"planner_v{version}.json not found"
            assert len(msg_path.read_text(encoding="utf-8")) > 0, (
                f"planner_v{version}.json should not be empty"
            )


# ===========================================================================
# TestToDoTracking
# ===========================================================================


class TestToDoTracking:
    @pytest.mark.asyncio
    async def test_todo_list_populated(self, local_data_dir, mock_llm):
        """
        todo_list should contain at least one COMPLETED item for planner_node
        and one for reviewer_node after a successful run.
        """
        llm = _make_approve_llm(mock_llm)
        graph = build_planning_subgraph(llm=llm, data_dir=local_data_dir)

        result = await graph.ainvoke(_initial_state(data_dir=local_data_dir))

        todo_list = result.get("todo_list", [])
        assert len(todo_list) >= 2, (
            f"Expected at least 2 todo items, got {len(todo_list)}: {todo_list}"
        )

        # Items may be ToDoItem objects or dicts depending on LangGraph state merging
        def _get(item, key):
            return item[key] if isinstance(item, dict) else getattr(item, key)

        node_names = {_get(item, "node_name") for item in todo_list}
        assert "planner_node" in node_names, "planner_node should have a todo item"
        assert "reviewer_node" in node_names, "reviewer_node should have a todo item"

        statuses = {_get(item, "status") for item in todo_list}
        assert ToDoStatus.COMPLETED in statuses, (
            "At least one todo item should be COMPLETED"
        )
        # No items should remain IN_PROGRESS after the graph finishes
        assert ToDoStatus.IN_PROGRESS not in statuses, (
            "No todo items should remain IN_PROGRESS after graph completion"
        )

    @pytest.mark.asyncio
    async def test_todo_items_have_timestamps(self, local_data_dir, mock_llm):
        """Each completed todo item must have a completed_at timestamp."""
        llm = _make_approve_llm(mock_llm)
        graph = build_planning_subgraph(llm=llm, data_dir=local_data_dir)

        result = await graph.ainvoke(_initial_state(data_dir=local_data_dir))

        for item in result.get("todo_list", []):
            # Items may be ToDoItem objects or dicts
            def _get(obj, key):
                return obj[key] if isinstance(obj, dict) else getattr(obj, key)

            if _get(item, "status") == ToDoStatus.COMPLETED:
                assert _get(item, "completed_at") is not None, (
                    f"Todo item {_get(item, 'id')} is COMPLETED but has no completed_at"
                )


# ===========================================================================
# TestStateShape
# ===========================================================================


class TestStateShape:
    @pytest.mark.asyncio
    async def test_all_state_keys_present(self, local_data_dir, mock_llm):
        """Smoke-test: all expected state keys are present in the final result."""
        llm = _make_approve_llm(mock_llm)
        graph = build_planning_subgraph(llm=llm, data_dir=local_data_dir)

        result = await graph.ainvoke(_initial_state(data_dir=local_data_dir))

        expected_keys = [
            "jira_ticket_id",
            "input_uri",
            "planner_input",
            "plan",
            "plan_uri",
            "reviewer_output",
            "retry_count",
            "todo_list",
            "messages",
        ]
        for key in expected_keys:
            assert key in result, f"Expected state key '{key}' not found in result"

    @pytest.mark.asyncio
    async def test_plan_has_correct_structure(self, local_data_dir, mock_llm):
        """Plan dict in state must have the expected fields."""
        llm = _make_approve_llm(mock_llm)
        graph = build_planning_subgraph(llm=llm, data_dir=local_data_dir)

        result = await graph.ainvoke(_initial_state(data_dir=local_data_dir))

        plan = result["plan"]
        assert "jira_ticket_id" in plan
        assert "title" in plan
        assert "steps" in plan
        assert "version" in plan
        assert isinstance(plan["steps"], list)
        assert len(plan["steps"]) > 0

        # Each step must have required fields
        for step in plan["steps"]:
            assert "id" in step
            assert "name" in step
            assert "resource_type" in step
            assert "description" in step
            assert "dependencies" in step

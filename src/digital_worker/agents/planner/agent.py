"""
Planner Agent — node builders and S3 helpers.

Exports
-------
build_planner_node(llm, s3_bucket, tools=None) -> Callable
    Returns an async LangGraph node: planner_node(state) -> dict

build_reviewer_node(llm, s3_bucket) -> Callable
    Returns an async LangGraph node: reviewer_node(state) -> dict

Architecture
------------
                        ┌─────────────────────────────┐
                        │      planning_subgraph       │
  START ──► planner_node ──► reviewer_node ──► (route) │
              │     ▲            │                     │
              │     └── retry ───┘ (graph-level)       │
              └── RetryMiddleware (node-level, transient errors)
              └── ToDoMiddleware  (task tracking)

S3 key layout:
  sessions/{jira_ticket_id}/
      input.json                   ← read by planner_node
      plan.json                    ← written by planner_node
      messages/planner_v{n}.json  ← written by planner_node (per version)

State keys mutated by these nodes:
  planner_node  : planner_input, plan, plan_uri, messages, todo_list
  reviewer_node : reviewer_output, retry_count, todo_list

Tools integration
-----------------
The `tools` parameter is accepted but not wired to actual calls yet.
Pass a list of LangChain BaseTool instances when ready; they will be
bound to the LLM via `llm.bind_tools(tools)`.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any, Callable, List, Optional

import boto3
from botocore.exceptions import ClientError
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from digital_worker.agents.planner.middleware import RetryMiddleware, ToDoMiddleware
from digital_worker.agents.planner.prompts import (
    build_planner_prompt,
    build_reviewer_prompt,
)
from digital_worker.agents.planner.schema import (
    MAX_PLANNER_RETRIES,
    REVIEWER_APPROVAL_THRESHOLD,
    Plan,
    PlannerInput,
    ReviewerOutput,
)

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel
    from langchain_core.tools import BaseTool

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# S3 key helpers (private)
# ---------------------------------------------------------------------------


def _s3_key_input(ticket_id: str) -> str:
    """Return the S3 key for a session's input.json."""
    return f"sessions/{ticket_id}/input.json"


def _s3_key_plan(ticket_id: str) -> str:
    """Return the S3 key for a session's plan.json."""
    return f"sessions/{ticket_id}/plan.json"


def _s3_key_messages(ticket_id: str, version: int) -> str:
    """Return the S3 key for a planner message version file."""
    return f"sessions/{ticket_id}/messages/planner_v{version}.json"


def _load_input_s3(s3_client: Any, bucket: str, ticket_id: str) -> dict:
    """
    Read and parse sessions/{ticket_id}/input.json from S3.

    Returns the raw dict (validated as PlannerInput by the caller).
    Raises FileNotFoundError if the key does not exist.
    """
    key = _s3_key_input(ticket_id)
    logger.info("Loading input from s3://%s/%s", bucket, key)
    try:
        response = s3_client.get_object(Bucket=bucket, Key=key)
        raw: dict = json.loads(response["Body"].read())
        logger.info("Input loaded successfully for ticket %s", ticket_id)
        return raw
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "NoSuchKey":
            raise FileNotFoundError(
                f"Input file not found: s3://{bucket}/{key}"
            ) from exc
        raise


def _save_plan_s3(s3_client: Any, bucket: str, plan: Plan) -> tuple[str, str]:
    """
    Write plan.json and messages/planner_v{version}.json to S3.

    Returns
    -------
    (plan_uri, messages_uri) — S3 URI strings for state storage.
    """
    ticket_id = plan.jira_ticket_id
    plan_key = _s3_key_plan(ticket_id)
    msg_key = _s3_key_messages(ticket_id, plan.version)

    plan_json = plan.model_dump_json(indent=2)

    logger.info("Saving plan to s3://%s/%s", bucket, plan_key)
    s3_client.put_object(
        Bucket=bucket,
        Key=plan_key,
        Body=plan_json,
        ContentType="application/json",
    )

    logger.info("Saving planner messages to s3://%s/%s", bucket, msg_key)
    s3_client.put_object(
        Bucket=bucket,
        Key=msg_key,
        Body=plan_json,
        ContentType="application/json",
    )

    plan_uri = f"s3://{bucket}/{plan_key}"
    msg_uri = f"s3://{bucket}/{msg_key}"
    return plan_uri, msg_uri


# ---------------------------------------------------------------------------
# Planner node builder
# ---------------------------------------------------------------------------


def build_planner_node(
    llm: "BaseChatModel",
    s3_bucket: str,
    tools: Optional[List["BaseTool"]] = None,
) -> Callable:
    """
    Build and return the `planner_node` async callable for LangGraph.

    Parameters
    ----------
    llm       : ChatBedrockConverse (or any BaseChatModel)
    s3_bucket : Name of the S3 bucket containing sessions/{ticket}/input.json.
    tools     : optional list of LangChain tools (wired but not called yet)
    """
    # Tools are accepted for future wiring; bind to LLM for tool-calling support
    active_llm = llm.bind_tools(tools) if tools else llm
    structured_llm = active_llm.with_structured_output(Plan)

    # Create S3 client once at build time (thread-safe, reusable)
    s3_client = boto3.client("s3")

    @ToDoMiddleware("planner_node", task_name="Generate Terraform provisioning plan")
    @RetryMiddleware(max_attempts=3, wait_seconds=1.0)
    async def planner_node(state: dict) -> dict:
        """
        Planner node: loads input from S3, calls the LLM to generate a Plan,
        and writes the plan + messages back to S3.
        """
        jira_ticket_id: str = state["jira_ticket_id"]
        retry_count: int = state.get("retry_count", 0)

        # ----------------------------------------------------------------
        # 1. Load input (cached in state after first load)
        # ----------------------------------------------------------------
        planner_input_dict: dict | None = state.get("planner_input")
        if not planner_input_dict:
            logger.info("Planner node | ticket=%s | loading input from S3", jira_ticket_id)
            raw = _load_input_s3(s3_client, s3_bucket, jira_ticket_id)
            planner_input = PlannerInput.model_validate(raw)
            planner_input_dict = planner_input.model_dump()
        else:
            logger.debug("Planner node | ticket=%s | input loaded from state cache", jira_ticket_id)
            planner_input = PlannerInput.model_validate(planner_input_dict)

        # ----------------------------------------------------------------
        # 2. Build reviewer feedback string (empty on first attempt)
        # ----------------------------------------------------------------
        reviewer_output = state.get("reviewer_output")
        reviewer_feedback: str | None = None
        if reviewer_output and retry_count > 0:
            # reviewer_output may be a dict (from state) or ReviewerOutput object
            if isinstance(reviewer_output, dict):
                reviewer_feedback = reviewer_output.get("feedback")
            else:
                reviewer_feedback = getattr(reviewer_output, "feedback", None)
            logger.info(
                "Planner node | ticket=%s | incorporating reviewer feedback | score=%s",
                jira_ticket_id,
                reviewer_output.get("score") if isinstance(reviewer_output, dict)
                else getattr(reviewer_output, "score", "?"),
            )

        # ----------------------------------------------------------------
        # 3. Build prompt messages
        # ----------------------------------------------------------------
        system_content = build_planner_prompt(
            jira_ticket_id=planner_input.jira_ticket_id,
            title=planner_input.title,
            description=planner_input.description,
            requester=planner_input.requester,
            priority=planner_input.priority,
            context=planner_input.context,
            reviewer_feedback=reviewer_feedback,
        )
        messages = [
            SystemMessage(content=system_content),
            HumanMessage(
                content=(
                    f"Generate the Terraform provisioning plan for Jira ticket "
                    f"{jira_ticket_id}. This is attempt {retry_count + 1} of "
                    f"{MAX_PLANNER_RETRIES}."
                )
            ),
        ]

        logger.info(
            "Planner node | ticket=%s | attempt=%d | invoking LLM",
            jira_ticket_id,
            retry_count + 1,
        )

        # ----------------------------------------------------------------
        # 4. Call LLM with structured output
        # ----------------------------------------------------------------
        plan: Plan = await structured_llm.ainvoke(messages)

        # Stamp version from retry count
        plan = plan.model_copy(update={"version": retry_count + 1})

        logger.info(
            "Planner node | ticket=%s | plan generated | title=%r | steps=%d",
            jira_ticket_id,
            plan.title,
            len(plan.steps),
        )

        # ----------------------------------------------------------------
        # 5. Persist plan to S3
        # ----------------------------------------------------------------
        plan_uri, _msg_uri = _save_plan_s3(s3_client, s3_bucket, plan)

        # Add LLM response to message history (summary only for state efficiency)
        ai_summary = AIMessage(
            content=f"[Planner v{plan.version}] Generated plan with "
                    f"{len(plan.steps)} steps. Stored at {plan_uri}"
        )

        existing_messages = list(state.get("messages", []) or [])

        return {
            "planner_input": planner_input_dict,
            "plan": plan.model_dump(mode="json"),
            "plan_uri": plan_uri,
            "messages": existing_messages + messages + [ai_summary],
        }

    return planner_node


# ---------------------------------------------------------------------------
# Reviewer node builder
# ---------------------------------------------------------------------------


def build_reviewer_node(
    llm: "BaseChatModel",
    s3_bucket: str,  # noqa: ARG001 — kept for API symmetry with build_planner_node
) -> Callable:
    """
    Build and return the `reviewer_node` async callable for LangGraph.

    The reviewer reads the plan directly from state (already in memory)
    so no S3 I/O occurs here.

    Parameters
    ----------
    llm       : ChatBedrockConverse (or any BaseChatModel)
    s3_bucket : S3 bucket name (accepted for API symmetry; not used by reviewer)
    """
    structured_llm = llm.with_structured_output(ReviewerOutput)

    @ToDoMiddleware("reviewer_node", task_name="Review and score Terraform plan")
    @RetryMiddleware(max_attempts=3, wait_seconds=1.0)
    async def reviewer_node(state: dict) -> dict:
        """
        Reviewer node: evaluates the current plan and returns a scored
        ReviewerOutput.  Increments retry_count for routing logic.
        """
        jira_ticket_id: str = state["jira_ticket_id"]
        retry_count: int = state.get("retry_count", 0)

        # ----------------------------------------------------------------
        # 1. Retrieve plan from state
        # ----------------------------------------------------------------
        plan_dict: dict | None = state.get("plan")
        if not plan_dict:
            raise ValueError(
                f"reviewer_node: no plan found in state for ticket {jira_ticket_id}"
            )

        plan = Plan.model_validate(plan_dict)
        plan_json_str = plan.model_dump_json(indent=2)

        # ----------------------------------------------------------------
        # 2. Build reviewer prompt
        # ----------------------------------------------------------------
        planner_input_dict: dict | None = state.get("planner_input", {})
        title = (planner_input_dict or {}).get("title", "")
        description = (planner_input_dict or {}).get("description", "")

        system_content = build_reviewer_prompt(
            jira_ticket_id=jira_ticket_id,
            title=title,
            description=description,
            plan_json=plan_json_str,
            attempt_number=retry_count + 1,
            max_retries=MAX_PLANNER_RETRIES,
            threshold=REVIEWER_APPROVAL_THRESHOLD,
        )
        messages = [
            SystemMessage(content=system_content),
            HumanMessage(
                content=(
                    f"Please review plan version {plan.version} for ticket "
                    f"{jira_ticket_id} and return your structured evaluation."
                )
            ),
        ]

        logger.info(
            "Reviewer node | ticket=%s | plan_version=%d",
            jira_ticket_id,
            plan.version,
        )

        # ----------------------------------------------------------------
        # 3. Call LLM with structured output
        # ----------------------------------------------------------------
        reviewer_output: ReviewerOutput = await structured_llm.ainvoke(messages)

        logger.info(
            "Reviewer node | ticket=%s | score=%d | approved=%s",
            jira_ticket_id,
            reviewer_output.score,
            reviewer_output.approved,
        )

        existing_messages = list(state.get("messages", []) or [])
        ai_summary = AIMessage(
            content=(
                f"[Reviewer v{plan.version}] Score={reviewer_output.score} | "
                f"Approved={reviewer_output.approved} | "
                f"Feedback: {reviewer_output.feedback[:120]}..."
            )
        )

        return {
            "reviewer_output": reviewer_output.model_dump(mode="json"),
            "retry_count": retry_count + 1,
            "messages": existing_messages + messages + [ai_summary],
        }

    return reviewer_node

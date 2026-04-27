"""
Planning Subgraph — LangGraph StateGraph wiring for Planner + Reviewer.

Graph topology
--------------

    START
      │
      ▼
  planner_node          ◄──────────────────────────────────────────────────┐
      │                                                                     │
      ▼                                                                     │
  reviewer_node                                                             │
      │                                                                     │
      ├── approved=True ────────────────────────────────────────► END       │
      │                                                                     │
      ├── approved=False AND retry_count < MAX_PLANNER_RETRIES ─────────────┘
      │
      └── approved=False AND retry_count >= MAX_PLANNER_RETRIES ─► END (error)

Nodes
-----
planner_node  : decorated with ToDoMiddleware + RetryMiddleware
                Loads input from S3, calls LLM → Plan, writes plan to S3.

reviewer_node : decorated with ToDoMiddleware + RetryMiddleware
                Reads plan from state, calls LLM → ReviewerOutput.

Routing
-------
_route_after_reviewer(state) -> str
    Conditional edge from reviewer_node:
    - "planner_node" : retry
    - END            : approved or retries exhausted

Usage
-----
    from digital_worker.graphs.subgraphs.planning_subgraph import (
        build_planning_subgraph,
    )
    from langchain_aws import ChatBedrockConverse
    import boto3

    llm = ChatBedrockConverse(model="us.meta.llama3-3-70b-instruct-v1:0")
    s3  = boto3.client("s3", region_name="us-east-1")

    graph = build_planning_subgraph(llm=llm, data_dir="data")

    # Run the graph
    result = await graph.ainvoke({
        "jira_ticket_id": "INFRA-1234",
        "input_uri": "data/sessions/INFRA-1234/input.json",
        "retry_count": 0,
        "todo_list": [],
        "messages": [],
    })

    print(result["plan"])
    print(result["reviewer_output"])
    print(result["error"])  # None if approved, message if retries exhausted
"""

from __future__ import annotations

import logging
from typing import Any, Literal

from langgraph.graph import END, START, StateGraph

from digital_worker.agents.planner.agent import (
    build_planner_node,
    build_reviewer_node,
)
from digital_worker.agents.planner.schema import MAX_PLANNER_RETRIES
from digital_worker.graphs.state import PlannerGraphState

logger = logging.getLogger(__name__)

# Node name constants — used in edges and tests
NODE_PLANNER = "planner_node"
NODE_REVIEWER = "reviewer_node"


# ---------------------------------------------------------------------------
# Routing logic
# ---------------------------------------------------------------------------


def _route_after_reviewer(
    state: PlannerGraphState,
) -> Literal["planner_node", "__end__"]:
    """
    Conditional edge function called after reviewer_node completes.

    Returns
    -------
    "planner_node"  if the plan was rejected and there are retries remaining.
    "__end__"       if the plan was approved OR retries are exhausted.
    """
    reviewer_output: dict | None = state.get("reviewer_output")
    retry_count: int = state.get("retry_count", 0)

    # Guard: reviewer_output must exist at this point
    if not reviewer_output:
        logger.error("_route_after_reviewer: reviewer_output missing; forcing END")
        return END  # type: ignore[return-value]

    approved: bool = reviewer_output.get("approved", False)
    score: int = reviewer_output.get("score", 0)

    if approved:
        logger.info(
            "Planning subgraph | Plan APPROVED | score=%d | ticket=%s",
            score,
            state.get("jira_ticket_id", "unknown"),
        )
        return END  # type: ignore[return-value]

    if retry_count >= MAX_PLANNER_RETRIES:
        logger.warning(
            "Planning subgraph | Max retries (%d) exhausted | score=%d | "
            "ticket=%s — terminating with error.",
            MAX_PLANNER_RETRIES,
            score,
            state.get("jira_ticket_id", "unknown"),
        )
        return END  # type: ignore[return-value]

    logger.info(
        "Planning subgraph | Plan REJECTED | score=%d | retry=%d/%d | "
        "ticket=%s — routing back to planner.",
        score,
        retry_count,
        MAX_PLANNER_RETRIES,
        state.get("jira_ticket_id", "unknown"),
    )
    return NODE_PLANNER  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# Error annotation node
# ---------------------------------------------------------------------------


def _annotate_error_node(state: PlannerGraphState) -> dict[str, Any]:
    """
    Transparent pass-through node that annotates the state with an error
    message when retries are exhausted.  This keeps routing logic clean and
    avoids complex conditional state mutations inside _route_after_reviewer.

    NOTE: this node is NOT currently wired into the graph because
    langgraph conditional edges cannot route to an intermediate node before
    END without adding extra complexity.  Instead, the error annotation is
    handled inline — see build_planning_subgraph() for the approach used.
    """
    reviewer_output = state.get("reviewer_output", {}) or {}
    score = reviewer_output.get("score", 0)
    feedback = reviewer_output.get("feedback", "")
    return {
        "error": (
            f"Planning failed: plan not approved after {MAX_PLANNER_RETRIES} "
            f"attempts. Final score: {score}. Feedback: {feedback}"
        )
    }


# ---------------------------------------------------------------------------
# Subgraph builder
# ---------------------------------------------------------------------------


def build_planning_subgraph(
    llm: Any,
    data_dir: str,
    tools: list | None = None,
    checkpointer: Any | None = None,
) -> Any:
    """
    Build and compile the planning subgraph.

    Parameters
    ----------
    llm         : BaseChatModel (e.g. ChatBedrockConverse)
    data_dir    : Root directory containing the sessions/ folder tree.
                  Local dev: "data"  →  data/sessions/{ticket_id}/...
                  Production: swap to S3 helpers by changing agent.py only.
    tools       : optional list of LangChain tools for the planner
    checkpointer: optional LangGraph checkpointer for persistence
                  (e.g. DynamoDB saver in production, InMemorySaver locally)

    Returns
    -------
    Compiled LangGraph StateGraph (CompiledGraph)
    """
    # Build node callables
    planner_node = build_planner_node(
        llm=llm,
        data_dir=data_dir,
        tools=tools,
    )
    reviewer_node = build_reviewer_node(
        llm=llm,
        data_dir=data_dir,
    )

    # ----------------------------------------------------------------
    # Wrap reviewer_node to annotate error on retries-exhausted path.
    # We do this in a thin wrapper rather than a separate graph node so
    # the subgraph keeps a simple two-node topology.
    # ----------------------------------------------------------------
    _original_reviewer = reviewer_node

    async def reviewer_node_with_error_guard(state: PlannerGraphState) -> dict:
        result: dict = await _original_reviewer(state)
        # After the reviewer runs, check if retries will be exhausted
        new_retry_count = result.get("retry_count", state.get("retry_count", 0))
        reviewer_out = result.get("reviewer_output", {}) or {}
        approved = reviewer_out.get("approved", False)

        if not approved and new_retry_count >= MAX_PLANNER_RETRIES:
            score = reviewer_out.get("score", 0)
            feedback = reviewer_out.get("feedback", "")
            result["error"] = (
                f"Planning failed: plan not approved after "
                f"{MAX_PLANNER_RETRIES} attempts. "
                f"Final score: {score}. Feedback: {feedback}"
            )

        return result

    # ----------------------------------------------------------------
    # Wire the StateGraph
    # ----------------------------------------------------------------
    graph_builder = StateGraph(PlannerGraphState)

    graph_builder.add_node(NODE_PLANNER, planner_node)
    graph_builder.add_node(NODE_REVIEWER, reviewer_node_with_error_guard)

    # Entry point
    graph_builder.add_edge(START, NODE_PLANNER)

    # Planner always goes to reviewer
    graph_builder.add_edge(NODE_PLANNER, NODE_REVIEWER)

    # Reviewer routes conditionally
    graph_builder.add_conditional_edges(
        NODE_REVIEWER,
        _route_after_reviewer,
        {
            NODE_PLANNER: NODE_PLANNER,
            END: END,
        },
    )

    # Compile
    compile_kwargs: dict[str, Any] = {}
    if checkpointer is not None:
        compile_kwargs["checkpointer"] = checkpointer

    compiled = graph_builder.compile(**compile_kwargs)
    logger.info("Planning subgraph compiled successfully.")
    return compiled



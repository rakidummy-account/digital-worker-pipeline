"""
Main Graph — top-level LangGraph StateGraph wiring Orchestrator + Planner + CodeGen.

Graph topology
--------------

    START
      │
      ▼
  orchestrator_node          ◄──────────────────────────────────┐
      │                                                          │
      ├── next_agent="plan" ─────────────────────────────────►  │
      │                            planning_subgraph (node)      │
      │                                 │                        │
      │                                 ▼                        │
      │                         orchestrator_node  ◄─────────────┘
      │
      ├── next_agent="codegen" ──────────────────────────────► codegen_node
      │                                                             │
      │                                                             ▼
      │                                                     orchestrator_node
      │
      └── next_agent="end" ──────────────────────────────────► END

Nodes
-----
orchestrator_node   : LLM-based router (with_structured_output → NextAction).
                      Reads current state and decides next_agent.

planning_subgraph   : The compiled planning subgraph (planner + reviewer loop).
                      Runs as a single node inside the main graph.

codegen_node        : ReAct agent (create_react_agent) for Terraform file generation.
                      Runs when orchestrator decides plan is approved.

Routing
-------
_route_after_orchestrator(state) -> str
    Conditional edge from orchestrator_node:
    - "planning_subgraph" : plan
    - "codegen_node"      : codegen
    - END                 : end

Usage
-----
    from digital_worker.graphs.main_graph import build_main_graph
    from langchain_aws import ChatBedrockConverse

    llm = ChatBedrockConverse(model="us.meta.llama3-3-70b-instruct-v1:0")

    # Optional: MCP tools from gateway
    # mcp_tools = await build_mcp_tools()
    mcp_tools = []

    graph = build_main_graph(llm=llm, s3_bucket="stt-digital-worker-state", codegen_tools=mcp_tools)

    result = await graph.ainvoke({
        "jira_ticket_id": "INFRA-1234",
        "input_uri": "data/sessions/INFRA-1234/input.json",
        "retry_count": 0,
        "todo_list": [],
        "messages": [],
    })
"""

from __future__ import annotations

import logging
from typing import Any, Literal

from langgraph.graph import END, START, StateGraph

from digital_worker.agents.codegen.agent import build_codegen_node
from digital_worker.agents.orchestrator.agent import build_orchestrator_node
from digital_worker.agents.validation.agent import build_validation_node
from digital_worker.graphs.state import PlannerGraphState
from digital_worker.graphs.subgraphs.planning_subgraph import build_planning_subgraph

logger = logging.getLogger(__name__)

# Node name constants
NODE_ORCHESTRATOR = "orchestrator_node"
NODE_PLANNING = "planning_subgraph"
NODE_CODEGEN = "codegen_node"
NODE_VALIDATION = "validation_node"


# ---------------------------------------------------------------------------
# Routing logic
# ---------------------------------------------------------------------------


def _route_after_orchestrator(
    state: PlannerGraphState,
) -> Literal["planning_subgraph", "codegen_node", "validation_node", "__end__"]:
    """
    Conditional edge from orchestrator_node.

    Reads state["next_action"]["next_agent"] (set by orchestrator LLM) and
    maps it to the correct graph node.

    Returns
    -------
    "planning_subgraph" : if next_agent == "plan"
    "codegen_node"      : if next_agent == "codegen"
    "validation_node"   : if next_agent == "validate"
    "__end__"           : if next_agent == "end" or next_action is missing
    """
    next_action: dict | None = state.get("next_action")
    if not next_action:
        logger.warning("_route_after_orchestrator: next_action missing; forcing END")
        return END  # type: ignore[return-value]

    next_agent = next_action.get("next_agent", "end")
    reason = next_action.get("reason", "")

    logger.info(
        "Main graph routing | next_agent=%s | reason=%s",
        next_agent,
        reason,
    )

    if next_agent == "plan":
        return NODE_PLANNING  # type: ignore[return-value]
    if next_agent == "codegen":
        return NODE_CODEGEN  # type: ignore[return-value]
    if next_agent == "validate":
        return NODE_VALIDATION  # type: ignore[return-value]

    return END  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# Main graph builder
# ---------------------------------------------------------------------------


def build_main_graph(
    llm: Any,
    s3_bucket: str,
    codegen_tools: list | None = None,
    checkpointer: Any | None = None,
) -> Any:
    """
    Build and compile the main workflow graph.

    Parameters
    ----------
    llm           : BaseChatModel (e.g. ChatBedrockConverse)
    s3_bucket     : Name of the S3 bucket containing all artifacts.
    codegen_tools : Optional list of additional tools for the CodeGen agent.
    checkpointer  : Optional LangGraph checkpointer for persistence.

    Returns
    -------
    Compiled LangGraph StateGraph (CompiledGraph)
    """
    # Build individual node callables
    logger.info("Main graph | building nodes ...")
    orchestrator_node = build_orchestrator_node(llm=llm, s3_bucket=s3_bucket)
    logger.info("Main graph | node ready: %s", NODE_ORCHESTRATOR)
    planning_subgraph = build_planning_subgraph(llm=llm, s3_bucket=s3_bucket)
    logger.info("Main graph | node ready: %s", NODE_PLANNING)
    codegen_node = build_codegen_node(
        llm=llm,
        s3_bucket=s3_bucket,
        tools=codegen_tools,
    )
    logger.info(
        "Main graph | node ready: %s | mcp_tools=%d",
        NODE_CODEGEN,
        len(codegen_tools) if codegen_tools else 0,
    )
    validation_node = build_validation_node(llm=llm, s3_bucket=s3_bucket)
    logger.info("Main graph | node ready: %s", NODE_VALIDATION)

    # ----------------------------------------------------------------
    # Wire the StateGraph
    # ----------------------------------------------------------------
    graph_builder = StateGraph(PlannerGraphState)

    graph_builder.add_node(NODE_ORCHESTRATOR, orchestrator_node)
    graph_builder.add_node(NODE_PLANNING, planning_subgraph)
    graph_builder.add_node(NODE_CODEGEN, codegen_node)
    graph_builder.add_node(NODE_VALIDATION, validation_node)

    # Entry point: always start at orchestrator
    graph_builder.add_edge(START, NODE_ORCHESTRATOR)

    # Orchestrator routes conditionally
    graph_builder.add_conditional_edges(
        NODE_ORCHESTRATOR,
        _route_after_orchestrator,
        {
            NODE_PLANNING: NODE_PLANNING,
            NODE_CODEGEN: NODE_CODEGEN,
            NODE_VALIDATION: NODE_VALIDATION,
            END: END,
        },
    )

    # After planning, return to orchestrator to decide next step
    graph_builder.add_edge(NODE_PLANNING, NODE_ORCHESTRATOR)

    # After codegen, return to orchestrator (which will route to validate)
    graph_builder.add_edge(NODE_CODEGEN, NODE_ORCHESTRATOR)

    # After validation, return to orchestrator (which will route to end)
    graph_builder.add_edge(NODE_VALIDATION, NODE_ORCHESTRATOR)

    # Compile
    compile_kwargs: dict[str, Any] = {}
    if checkpointer is not None:
        compile_kwargs["checkpointer"] = checkpointer

    compiled = graph_builder.compile(**compile_kwargs)
    logger.info("Main graph compiled successfully.")
    return compiled

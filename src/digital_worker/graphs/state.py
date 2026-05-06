"""
Shared LangGraph graph state definitions.

PlannerGraphState
-----------------
TypedDict that defines every key in the planning subgraph's state channel.
LangGraph uses this as the single source of truth for state merging.

Design decisions
----------------
- Heavy payloads (full Terraform plans, long message histories) live in state
  only as Python objects during the in-memory execution of one graph run.
- File URIs (local paths for dev, S3 URIs in production) are stored alongside
  so consumers (e.g. CodeGen agent) can retrieve artifacts without passing them
  through the inter-agent message bus.
- `todo_list` is managed exclusively by ToDoMiddleware; no other code
  should append to it directly.
- `retry_count` is the graph-level counter; node-level transient-error
  retries are handled by RetryMiddleware and are invisible to this state.
- `error` is set to a non-None string when the subgraph exhausts all retries
  without an approved plan, allowing the caller to detect and handle failures.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from langchain_core.messages import BaseMessage
from typing_extensions import TypedDict


class PlannerGraphState(TypedDict, total=False):
    """
    Shared state for the planning subgraph.

    Fields
    ------
    jira_ticket_id : str
        Unique Jira ticket identifier, e.g. "INFRA-1234".
        Required. Passed in as the initial state when invoking the subgraph.

    input_uri : str
        Path to the input.json file.
        Local dev : "data/sessions/INFRA-1234/input.json"
        Production: "s3://{bucket}/sessions/INFRA-1234/input.json"
        Set by the caller before starting the subgraph.

    planner_input : dict
        Parsed contents of input.json (matches PlannerInput schema).
        Populated by planner_node on its first execution; cached for
        subsequent retries to avoid repeated file reads.

    plan : dict | None
        The latest Plan object serialised to a plain dict (via
        model.model_dump(mode="json")).  None before the first planner run.

    plan_uri : str | None
        Path where the most recent plan.json was written.
        Local dev : "data/sessions/INFRA-1234/plan.json"
        Production: "s3://{bucket}/sessions/INFRA-1234/plan.json"

    reviewer_output : dict | None
        The latest ReviewerOutput serialised to a plain dict.
        None before the first reviewer run.

    retry_count : int
        Number of completed planner → reviewer cycles.  Starts at 0.
        Incremented by reviewer_node after each evaluation.
        Routing logic uses this to enforce MAX_PLANNER_RETRIES.

    todo_list : list[dict]
        Managed by ToDoMiddleware.  Each element is a serialised ToDoItem
        dict.  Append-only by convention (middleware only adds or updates).

    messages : list[BaseMessage]
        Accumulated LangChain message history (SystemMessage, HumanMessage,
        AIMessage).  Nodes append summaries; full messages are NOT stored to
        keep token overhead low.

    error : str | None
        Set when the subgraph exhausts all retries without an approved plan.
        The caller (e.g. Orchestrator) should check this field on completion.

    next_action : dict | None
        Orchestrator decision: {"next_agent": "plan"|"codegen"|"end", "reason": str}.
        Written by the orchestrator node; consumed by the main graph router.

    codegen_output : dict | None
        Serialised CodegenOutput from the CodeGen agent after it completes.

    codegen_version : int
        Version counter for generated code. Starts at 0, incremented each time
        the CodeGen agent runs. Each version writes to a separate S3 prefix:
        sessions/{ticket_id}/generated/v{codegen_version}/

    files_created : list[str] | None
        List of file paths written by the CodeGen agent (relative S3 keys).

    generated_output_dir : str | None
        Root directory where the CodeGen agent wrote Terraform files.

    validation_output : dict | None
        Serialised ValidationOutput from the Validation agent.
        Contains: passed, error_count, errors, patches_applied, s3_uri.
        None before the first validation run.
    """

    jira_ticket_id: str
    input_uri: str
    planner_input: Optional[Dict[str, Any]]
    plan: Optional[Dict[str, Any]]
    plan_uri: Optional[str]
    reviewer_output: Optional[Dict[str, Any]]
    retry_count: int
    todo_list: List[Dict[str, Any]]
    messages: List[BaseMessage]
    error: Optional[str]

    # Orchestrator routing
    next_action: Optional[Dict[str, Any]]

    # CodeGen outputs
    codegen_output: Optional[Dict[str, Any]]
    codegen_version: int
    files_created: Optional[List[str]]
    generated_output_dir: Optional[str]

    # Validation outputs
    validation_output: Optional[Dict[str, Any]]

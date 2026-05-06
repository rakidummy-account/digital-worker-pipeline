"""
Orchestrator Agent — LLM-based routing node.

Exports
-------
build_orchestrator_node(llm, s3_bucket) -> Callable
    Returns an async LangGraph node: orchestrator_node(state) -> dict

Architecture
------------
The orchestrator reads the current graph state and uses an LLM
(with structured output) to decide which agent to invoke next.

This is intentionally LLM-based (not Python if/else logic) so that
routing decisions can be tested with small models and extended later
with richer context-aware prompts.

State keys read:
  jira_ticket_id, plan, reviewer_output, error, codegen_output

State keys written:
  next_action, todo_list, messages
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Callable

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from digital_worker.agents.orchestrator.middleware import RetryMiddleware, ToDoMiddleware
from digital_worker.agents.orchestrator.prompts import build_orchestrator_prompt
from digital_worker.agents.orchestrator.schema import NextAction

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel

logger = logging.getLogger(__name__)


def build_orchestrator_node(
    llm: "BaseChatModel",
    s3_bucket: str,  # noqa: ARG001 — accepted for API symmetry; not used here
) -> Callable:
    """
    Build and return the `orchestrator_node` async callable for LangGraph.

    Parameters
    ----------
    llm       : BaseChatModel (e.g. ChatBedrockConverse)
    s3_bucket : S3 bucket name (accepted for API symmetry; not used)
    """
    structured_llm = llm.with_structured_output(NextAction)

    @ToDoMiddleware("orchestrator_node", task_name="Decide next workflow action")
    @RetryMiddleware(max_attempts=3, wait_seconds=1.0)
    async def orchestrator_node(state: dict) -> dict:
        """
        Orchestrator node: reads current state, calls LLM to decide which
        agent runs next, writes next_action to state.
        """
        jira_ticket_id: str = state.get("jira_ticket_id", "unknown")

        # Derive concise status strings for the prompt
        plan = state.get("plan")
        reviewer_output = state.get("reviewer_output") or {}
        error = state.get("error")
        codegen_output = state.get("codegen_output")
        validation_output = state.get("validation_output")

        if error:
            plan_status = "failed"
        elif plan and reviewer_output.get("approved"):
            plan_status = "approved"
        elif plan:
            plan_status = "in_progress"
        else:
            plan_status = "not_started"

        codegen_status = "completed" if codegen_output else "not_started"

        if validation_output:
            validation_status = "passed" if validation_output.get("passed") else "failed"
        else:
            validation_status = "not_started"

        error_str = error or "none"

        system_content = build_orchestrator_prompt(
            jira_ticket_id=jira_ticket_id,
            plan_status=plan_status,
            codegen_status=codegen_status,
            validation_status=validation_status,
            error=error_str,
        )
        messages = [
            SystemMessage(content=system_content),
            HumanMessage(
                content=(
                    f"Determine the next action for ticket {jira_ticket_id}. "
                    f"Plan status: {plan_status}. Codegen status: {codegen_status}. "
                    f"Validation status: {validation_status}."
                )
            ),
        ]

        logger.info(
            "Orchestrator node | ticket=%s | plan_status=%s | codegen_status=%s | validation_status=%s",
            jira_ticket_id,
            plan_status,
            codegen_status,
            validation_status,
        )

        next_action: NextAction | None = await structured_llm.ainvoke(messages)

        # Llama 3.3 occasionally returns None when structured output parsing
        # fails — fall back to deterministic routing using the same rules.
        if next_action is None:
            logger.warning(
                "Orchestrator node | ticket=%s | LLM returned None — "
                "applying deterministic fallback routing",
                jira_ticket_id,
            )
            if validation_status == "passed":
                agent, reason = "end", "Validation passed — workflow done."
            elif codegen_status == "completed" and validation_status == "not_started":
                agent, reason = "validate", "CodeGen completed — starting Validation."
            elif validation_status == "failed":
                agent, reason = "end", "Validation failed — aborting workflow."
            elif plan_status == "failed":
                agent, reason = "end", "Plan failed — aborting workflow."
            elif plan_status == "approved" and codegen_status == "not_started":
                agent, reason = "codegen", "Plan approved — starting CodeGen."
            else:
                agent, reason = "plan", "Plan not yet approved — invoking Planner."
            next_action = NextAction(next_agent=agent, reason=reason)

        logger.info(
            "Orchestrator node | ticket=%s | next_agent=%s | reason=%s",
            jira_ticket_id,
            next_action.next_agent,
            next_action.reason,
        )

        ai_summary = AIMessage(
            content=(
                f"[Orchestrator] next_agent={next_action.next_agent} | "
                f"reason={next_action.reason}"
            )
        )

        existing_messages = list(state.get("messages", []) or [])

        return {
            "next_action": next_action.model_dump(),
            "messages": existing_messages + messages + [ai_summary],
        }

    return orchestrator_node

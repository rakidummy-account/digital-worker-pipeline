"""
CodeGen Agent — LangGraph node builder using create_react_agent.

Exports
-------
build_codegen_node(llm, data_dir, tools=None) -> Callable
    Returns an async LangGraph node: codegen_node(state) -> dict

Architecture
------------
Uses langgraph.prebuilt.create_react_agent to build a multi-step tool-calling
ReAct agent.  This is fully compatible with the AgentCore runtime — AgentCore's
@app.entrypoint is a thin wrapper and does not care about the internal agent type.

The codegen_node:
  1. Receives the approved plan from state (plan.json path and plan dict)
  2. Builds file-system tools scoped to the current ticket's session directory
  3. Combines file tools + optional MCP tools (from gateway/) into one tool list
  4. Runs the ReAct agent which calls tools in a loop until done
  5. Returns a state patch with codegen_output, files_created, generated_output_dir

Tool types passed to the agent:
  File tools (from tools.py)  : retrieve_org_knowledge, retrieve_plan_json,
                                create_folder, write_file, list_generated_files,
                                read_file, list_folder
  MCP tools (from gateway/)   : search_providers, get_provider_details
                                (optional — agent works without them gracefully)

State keys read:
  jira_ticket_id, plan_uri, plan

State keys written:
  codegen_output, files_created, generated_output_dir, todo_list, messages
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, List, Optional

from langchain_core.messages import AIMessage, HumanMessage

from digital_worker.agents.codegen.middleware import RetryMiddleware, ToDoMiddleware
from digital_worker.agents.codegen.prompts import (
    CODEGEN_SYSTEM_PROMPT,
    build_codegen_human_message,
)
from digital_worker.agents.codegen.schema import CodegenOutput
from digital_worker.agents.codegen.tools import build_codegen_tools

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel
    from langchain_core.tools import BaseTool

logger = logging.getLogger(__name__)


def build_codegen_node(
    llm: "BaseChatModel",
    data_dir: str,
    tools: Optional[List["BaseTool"]] = None,
) -> Callable:
    """
    Build and return the `codegen_node` async callable for LangGraph.

    Parameters
    ----------
    llm      : BaseChatModel (e.g. ChatBedrockConverse)
    data_dir : Root directory containing the sessions/ folder tree.
               Terraform files are written to:
               {data_dir}/sessions/{ticket_id}/generated/
    tools    : Optional list of additional tools (e.g. MCP tools from gateway/).
               These are appended to the file-system tools built per-ticket.
    """
    mcp_tools: List[Any] = tools or []

    @ToDoMiddleware("codegen_node", task_name="Generate Terraform L1/L2 module")
    @RetryMiddleware(max_attempts=2, wait_seconds=2.0)
    async def codegen_node(state: dict) -> dict:
        """
        CodeGen node: builds the ReAct agent with scoped file tools + MCP tools,
        invokes it to generate Terraform files, and returns a state patch.
        """
        from langgraph.prebuilt import create_react_agent  # noqa: PLC0415

        jira_ticket_id: str = state["jira_ticket_id"]
        output_base_dir = str(
            Path(data_dir) / "sessions" / jira_ticket_id / "generated"
        )

        # Build per-ticket file tools — inject plan from state so retrieve_plan_json
        # reads directly from memory instead of disk.
        file_tools = build_codegen_tools(
            data_dir=data_dir,
            ticket_id=jira_ticket_id,
            plan=state.get("plan"),
        )

        # Combine file tools + MCP tools
        all_tools = file_tools + mcp_tools

        logger.info(
            "CodeGen node | ticket=%s | tools=%s",
            jira_ticket_id,
            [t.name for t in all_tools],
        )

        # Build the ReAct agent with the exact system prompt.
        # prompt accepts a string (becomes SystemMessage) — confirmed valid
        # in langgraph-prebuilt 1.0.x signature.
        codegen_agent = create_react_agent(
            model=llm,
            tools=all_tools,
            prompt=CODEGEN_SYSTEM_PROMPT,
        )

        # Human message triggers the agent workflow
        human_content = build_codegen_human_message(jira_ticket_id=jira_ticket_id)

        agent_input = {
            "messages": [HumanMessage(content=human_content)],
        }

        logger.info(
            "CodeGen node | ticket=%s | invoking ReAct agent",
            jira_ticket_id,
        )

        agent_result = await codegen_agent.ainvoke(agent_input)

        # Extract the final AI message as the agent summary
        agent_messages = agent_result.get("messages", [])
        final_ai_content = ""
        for msg in reversed(agent_messages):
            if hasattr(msg, "content") and isinstance(msg.content, str) and msg.content:
                final_ai_content = msg.content
                break

        # Collect the list of generated files from the output directory
        base = Path(output_base_dir)
        files_created: List[str] = []
        if base.exists():
            files_created = sorted(
                str(p.relative_to(base)) for p in base.rglob("*") if p.is_file()
            )

        logger.info(
            "CodeGen node | ticket=%s | files_created=%d",
            jira_ticket_id,
            len(files_created),
        )

        codegen_output = CodegenOutput(
            files_created=files_created,
            generated_output_dir=output_base_dir,
            summary=final_ai_content[:500] if final_ai_content else None,
        )

        ai_summary = AIMessage(
            content=(
                f"[CodeGen] Generated {len(files_created)} Terraform files "
                f"in {output_base_dir}. Files: {files_created}"
            )
        )

        existing_messages = list(state.get("messages", []) or [])

        return {
            "codegen_output": codegen_output.model_dump(mode="json"),
            "files_created": files_created,
            "generated_output_dir": output_base_dir,
            "messages": existing_messages + [ai_summary],
        }

    return codegen_node

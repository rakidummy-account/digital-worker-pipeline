"""
CodeGen Agent — LangGraph node builder using create_react_agent.

Exports
-------
build_codegen_node(llm, s3_bucket, tools=None) -> Callable
    Returns an async LangGraph node: codegen_node(state) -> dict

Architecture
------------
Uses langgraph.prebuilt.create_react_agent to build a multi-step tool-calling
ReAct agent.  This is fully compatible with the AgentCore runtime — AgentCore's
@app.entrypoint is a thin wrapper and does not care about the internal agent type.

The codegen_node:
  1. Receives the approved plan from state (plan.json path and plan dict)
  2. Builds S3-backed tools scoped to the current ticket's session prefix
  3. Combines S3 tools + optional MCP tools (from gateway/) into one tool list
  4. Runs the ReAct agent which calls tools in a loop until done
  5. Returns a state patch with codegen_output, files_created, generated_output_dir

Tool types passed to the agent:
  S3 tools (from tools.py)  : retrieve_org_knowledge, retrieve_plan_json,
                              create_folder, write_file, list_generated_files,
                              read_file, list_folder
  MCP tools (from gateway/) : search_providers, get_provider_details
                              (optional — agent works without them gracefully)

State keys read:
  jira_ticket_id, plan_uri, plan

State keys written:
  codegen_output, files_created, generated_output_dir, todo_list, messages
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Callable, List, Optional

import boto3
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
    s3_bucket: str,
    tools: Optional[List["BaseTool"]] = None,
) -> Callable:
    """
    Build and return the `codegen_node` async callable for LangGraph.

    Parameters
    ----------
    llm       : BaseChatModel (e.g. ChatBedrockConverse)
    s3_bucket : Name of the S3 bucket containing all artifacts.
    tools     : Optional list of additional tools (e.g. MCP tools from gateway/).
    """
    mcp_tools: List[Any] = tools or []
    s3_client = boto3.client("s3")

    @ToDoMiddleware("codegen_node", task_name="Generate Terraform L1/L2 module")
    @RetryMiddleware(max_attempts=2, wait_seconds=2.0)
    async def codegen_node(state: dict) -> dict:
        """
        CodeGen node: builds the ReAct agent with scoped S3 tools + MCP tools,
        invokes it to generate Terraform files, and returns a state patch.
        """
        from langgraph.prebuilt import create_react_agent  # noqa: PLC0415

        jira_ticket_id: str = state["jira_ticket_id"]
        codegen_version: int = state.get("codegen_version", 0)
        generated_prefix = f"sessions/{jira_ticket_id}/generated/v{codegen_version}/"
        generated_output_dir = f"s3://{s3_bucket}/{generated_prefix}"

        # Build per-ticket S3 tools — inject plan from state so retrieve_plan_json
        # reads directly from memory instead of S3.
        file_tools = build_codegen_tools(
            s3_bucket=s3_bucket,
            ticket_id=jira_ticket_id,
            version=codegen_version,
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

        # Collect the list of generated files from S3
        files_created: List[str] = []
        paginator = s3_client.get_paginator("list_objects_v2")
        pages = paginator.paginate(Bucket=s3_bucket, Prefix=generated_prefix)
        for page in pages:
            for obj in page.get("Contents", []):
                relative_key = obj["Key"][len(generated_prefix):]
                if relative_key:
                    files_created.append(relative_key)
        files_created.sort()

        logger.info(
            "CodeGen node | ticket=%s | files_created=%d",
            jira_ticket_id,
            len(files_created),
        )

        codegen_output = CodegenOutput(
            files_created=files_created,
            generated_output_dir=generated_output_dir,
            summary=final_ai_content[:500] if final_ai_content else None,
        )

        ai_summary = AIMessage(
            content=(
                f"[CodeGen] Generated {len(files_created)} Terraform files "
                f"in {generated_output_dir}. Files: {files_created}"
            )
        )

        existing_messages = list(state.get("messages", []) or [])

        return {
            "codegen_output": codegen_output.model_dump(mode="json"),
            "codegen_version": codegen_version + 1,
            "files_created": files_created,
            "generated_output_dir": generated_output_dir,
            "messages": existing_messages + [ai_summary],
        }

    return codegen_node

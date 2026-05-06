"""
MCP Gateway client — tools loaded from AgentCore Gateway via Docker MCP server.

Provides Terraform provider documentation lookup tools:
  search_providers     : search for a Terraform provider resource by service slug
  get_provider_details : fetch full argument documentation for a provider resource

Usage
-----
    from digital_worker.tools.gateway import build_mcp_tools

    tools = await build_mcp_tools()
    # tools is a list of LangChain BaseTool instances

    # Pass to CodeGen agent
    codegen_node = build_codegen_node(llm=llm, s3_bucket=s3_bucket, tools=tools)

Architecture
------------
Uses MultiServerMCPClient from langchain_mcp_adapters to connect to a locally
running Docker MCP server that exposes the Terraform provider registry docs.

In production (AgentCore), the Docker image is replaced with the actual
AgentCore Gateway endpoint.  The tool interface is identical.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

# Default Docker MCP server configuration
_DEFAULT_MCP_CONFIG: dict[str, Any] = {
    "terraform-docs": {
        "command": "docker",
        "args": [
            "run",
            "--rm",
            "-i",
            "hashicorp/terraform-mcp-server:0.4.0",
        ],
        "transport": "stdio",
    }
}


async def build_mcp_tools(
    mcp_config: dict[str, Any] | None = None,
) -> list[Any]:
    """
    Connect to the MCP Docker server and return LangChain tool instances.

    Parameters
    ----------
    mcp_config : dict, optional
        MCP server configuration. Defaults to the local Docker stdio config.
        Override this in production to point to AgentCore Gateway.

    Returns
    -------
    list[BaseTool]
        LangChain tool instances: search_providers, get_provider_details.
        Returns an empty list if the MCP server is unreachable (graceful
        degradation so the CodeGen agent can still run without MCP).
    """
    config = mcp_config or _DEFAULT_MCP_CONFIG

    try:
        from langchain_mcp_adapters.client import MultiServerMCPClient  # noqa: PLC0415

        # langchain-mcp-adapters 0.2.x: not a context manager — call directly
        client = MultiServerMCPClient(config)
        tools = await client.get_tools()
        logger.info(
            "MCP gateway connected -- loaded %d tools: %s",
            len(tools),
            [t.name for t in tools],
        )
        return tools

    except ImportError:
        logger.warning(
            "langchain_mcp_adapters not installed — falling back to hardcoded demo tools."
        )
        from digital_worker.tools.gateway.fallback_tools import build_fallback_tools  # noqa: PLC0415
        fallback = build_fallback_tools()
        logger.info("MCP fallback active | tools=%s", [t.name for t in fallback])
        return fallback

    except Exception as exc:
        logger.warning(
            "MCP gateway connection failed (%s) — falling back to hardcoded demo tools.",
            exc,
        )
        from digital_worker.tools.gateway.fallback_tools import build_fallback_tools  # noqa: PLC0415
        fallback = build_fallback_tools()
        logger.info("MCP fallback active | tools=%s", [t.name for t in fallback])
        return fallback

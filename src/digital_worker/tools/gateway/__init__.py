"""Gateway package — tools loaded from AgentCore Gateway (MCP)."""

from digital_worker.tools.gateway.mcp_client import build_mcp_tools
from digital_worker.tools.gateway.fallback_tools import build_fallback_tools

__all__ = ["build_mcp_tools", "build_fallback_tools"]

"""
AgentCore entrypoint for the Digital Worker pipeline.

AWS Bedrock AgentCore calls the @app.entrypoint function with the request payload.
The graph is built once at container startup and reused across all invocations.

Payload schema (sent by the caller):
    {
        "jira_ticket_id": "INFRA-9999"   # required — must match a session in S3
    }

Response schema:
    {
        "jira_ticket_id": str,
        "status": "completed" | "error",
        "error": str | None,
        "plan": dict | None,
        "reviewer_score": int | None,
        "retry_count": int,
        "files_created": list[str],
        "generated_output_dir": str | None,
        "validation_passed": bool | None,
        "github_repo_url": str | None
    }

Environment variables:
    BEDROCK_INFERENCE_PROFILE_ID  — Bedrock model / inference profile ID
    AWS_DEFAULT_REGION            — AWS region (default: us-east-1)
    S3_STATE_BUCKET               — S3 bucket for pipeline state
    GITHUB_TOKEN                  — GitHub PAT for pushing artifacts (optional)
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

# Make src/ importable when running inside the container
sys.path.insert(0, str(Path(__file__).parent / "src"))

from bedrock_agentcore.runtime import BedrockAgentCoreApp  # noqa: E402
from langchain_aws import ChatBedrockConverse  # noqa: E402

from digital_worker.graphs.main_graph import build_main_graph  # noqa: E402
from digital_worker.tools.gateway.fallback_tools import build_fallback_tools  # noqa: E402

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s  |  %(message)s",
    datefmt="%H:%M:%S",
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("botocore").setLevel(logging.WARNING)
logging.getLogger("boto3").setLevel(logging.WARNING)
logging.getLogger("urllib3").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)

# ── Configuration ─────────────────────────────────────────────────────────────
MODEL_ID = os.environ.get("BEDROCK_INFERENCE_PROFILE_ID", "us.anthropic.claude-opus-4-6-v1")
AWS_REGION = os.environ.get("AWS_DEFAULT_REGION", "us-east-1")
S3_STATE_BUCKET = os.environ.get("S3_STATE_BUCKET", "stt-digital-worker-state")
# ─────────────────────────────────────────────────────────────────────────────

app = BedrockAgentCoreApp()

# ── Build once at container startup (shared across all requests) ──────────────
logger.info("AgentCore startup | model=%s | region=%s | s3_bucket=%s", MODEL_ID, AWS_REGION, S3_STATE_BUCKET)

_llm = ChatBedrockConverse(model=MODEL_ID, region_name=AWS_REGION)
_codegen_tools = build_fallback_tools()
_graph = build_main_graph(llm=_llm, s3_bucket=S3_STATE_BUCKET, codegen_tools=_codegen_tools)

logger.info("AgentCore startup | graph ready | fallback tools=%s", [t.name for t in _codegen_tools])
# ─────────────────────────────────────────────────────────────────────────────


@app.entrypoint
async def invoke(payload: dict) -> dict:
    """Handle one invocation from AgentCore."""
    ticket_id = payload.get("jira_ticket_id", "INFRA-9999")
    logger.info("invoke | ticket_id=%s", ticket_id)

    initial_state = {
        "jira_ticket_id": ticket_id,
        "input_uri": f"s3://{S3_STATE_BUCKET}/sessions/{ticket_id}/input.json",
        "retry_count": 0,
        "codegen_version": 0,
        "todo_list": [],
        "messages": [],
    }

    result = await _graph.ainvoke(initial_state)

    # ── GitHub push (if token is set) ────────────────────────────────────────
    github_url = None
    codegen_output = result.get("codegen_output")
    if codegen_output and os.environ.get("GITHUB_TOKEN"):
        try:
            from digital_worker.tools.github_push import push_to_github  # noqa: PLC0415

            github_result = push_to_github(
                s3_bucket=S3_STATE_BUCKET,
                ticket_id=ticket_id,
            )
            github_url = github_result.get("repo_url")
            logger.info("invoke | GitHub push done | %s", github_url)
        except Exception as exc:
            logger.warning("invoke | GitHub push failed: %s", exc)

    # ── Build response ───────────────────────────────────────────────────────
    reviewer = result.get("reviewer_output") or {}
    validation = result.get("validation_output") or {}
    response = {
        "jira_ticket_id": ticket_id,
        "status": "error" if result.get("error") else "completed",
        "error": result.get("error"),
        "plan": result.get("plan"),
        "reviewer_score": reviewer.get("score"),
        "retry_count": result.get("retry_count", 0),
        "files_created": result.get("files_created", []),
        "generated_output_dir": result.get("generated_output_dir"),
        "validation_passed": validation.get("passed"),
        "github_repo_url": github_url,
    }

    logger.info(
        "invoke | ticket_id=%s | status=%s | files=%d | validation=%s",
        ticket_id,
        response["status"],
        len(response["files_created"]),
        response["validation_passed"],
    )
    return response


if __name__ == "__main__":
    app.run()

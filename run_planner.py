"""
End-to-end runner for the full Digital Worker pipeline.

Usage
-----
    # From the repo root (venv activated):
    python run_planner.py                           # uses INFRA-9999 (default)
    python run_planner.py --ticket INFRA-1234       # use a different ticket
    python run_planner.py --no-mcp                  # skip MCP Docker tools

What it does
------------
1. Reads  s3://{bucket}/sessions/{ticket_id}/input.json
2. Runs orchestrator → planner_node → reviewer_node (planning loop)
3. On plan approval: orchestrator routes to codegen_node
4. CodeGen agent writes Terraform L1/L2 files to S3
5. Validation agent validates and fixes code across versions
6. Pushes all versions to GitHub as releases
7. Prints approved plan, reviewer score, generated file list

AWS note
--------
The LLM node calls Amazon Bedrock (Llama 3.3 70B by default).
Make sure your environment has valid AWS credentials:
    AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY / AWS_DEFAULT_REGION=us-east-1
Or use an SSO profile:
    aws sso login --profile <your-profile>
    export AWS_PROFILE=<your-profile>

MCP note
--------
MCP tools connect to a locally running Docker MCP server for Terraform provider docs.
Use --no-mcp to skip if Docker is not available (CodeGen agent still works without them).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys

# ── Make sure `src/` is on sys.path when running as a script ──────────────────
from pathlib import Path

_repo_root = Path(__file__).parent
sys.path.insert(0, str(_repo_root / "src"))
# ─────────────────────────────────────────────────────────────────────────────

from langchain_aws import ChatBedrockConverse  # noqa: E402

from digital_worker.graphs.main_graph import build_main_graph  # noqa: E402

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s  |  %(message)s",
    datefmt="%H:%M:%S",
)
# Suppress noisy third-party loggers
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("botocore").setLevel(logging.WARNING)
logging.getLogger("boto3").setLevel(logging.WARNING)
logging.getLogger("urllib3").setLevel(logging.WARNING)
# ── Configuration ─────────────────────────────────────────────────────────────
DEFAULT_TICKET = "INFRA-9999"
S3_STATE_BUCKET = os.environ.get("S3_STATE_BUCKET", "digital-worker-data-365202715966")
MODEL_ID = os.environ.get("BEDROCK_INFERENCE_PROFILE_ID", "us.anthropic.claude-opus-4-6-v1")
AWS_REGION = "us-east-1"
# BEDROCK_GUARDRAIL_ID = os.environ.get("BEDROCK_GUARDRAIL_ID", "dnnsxv3hu09f")
# BEDROCK_GUARDRAIL_VERSION = os.environ.get("BEDROCK_GUARDRAIL_VERSION", "DRAFT")
# ─────────────────────────────────────────────────────────────────────────────


def _separator(char: str = "-", width: int = 70) -> str:
    return char * width


async def run(ticket_id: str, use_mcp: bool = True) -> None:
    input_uri = f"s3://{S3_STATE_BUCKET}/sessions/{ticket_id}/input.json"

    print(_separator("="))
    print(f"  Digital Worker — End-to-End Run")
    print(f"  Ticket  : {ticket_id}")
    print(f"  Input   : {input_uri}")
    print(f"  Bucket  : {S3_STATE_BUCKET}")
    print(f"  Model   : {MODEL_ID}")
    print(f"  MCP     : {'enabled' if use_mcp else 'disabled'}")
    print(_separator("="))

    # ── Build LLM ────────────────────────────────────────────────────────────
    # guardrails = (
    #     {"guardrailIdentifier": BEDROCK_GUARDRAIL_ID, "guardrailVersion": BEDROCK_GUARDRAIL_VERSION}
    #     if BEDROCK_GUARDRAIL_ID
    #     else None
    # )
    llm = ChatBedrockConverse(
        model=MODEL_ID,
        region_name=AWS_REGION,
        # guardrails=guardrails,
    )

    # ── Load MCP tools from gateway (optional) ───────────────────────────────
    codegen_tools = []
    if use_mcp:
        try:
            from digital_worker.tools.gateway import build_mcp_tools  # noqa: PLC0415
            print("\nConnecting to MCP gateway ...")
            codegen_tools = await build_mcp_tools()
            if codegen_tools:
                print(f"  MCP tools loaded: {[t.name for t in codegen_tools]}")
            else:
                print("  MCP tools unavailable — continuing without them.")
        except Exception as exc:
            print(f"  MCP gateway error ({exc}) — continuing without MCP tools.")
    else:
        from digital_worker.tools.gateway import build_fallback_tools  # noqa: PLC0415
        codegen_tools = build_fallback_tools()
        print(f"\n  MCP disabled — fallback tools loaded: {[t.name for t in codegen_tools]}")

    # ── Build main graph ─────────────────────────────────────────────────────
    graph = build_main_graph(
        llm=llm,
        s3_bucket=S3_STATE_BUCKET,
        codegen_tools=codegen_tools,
    )

    initial_state = {
        "jira_ticket_id": ticket_id,
        "input_uri": input_uri,
        "retry_count": 0,
        "codegen_version": 0,
        "todo_list": [],
        "messages": [],
    }

    # ── Run ──────────────────────────────────────────────────────────────────
    print("\nRunning graph …\n")
    result = await graph.ainvoke(initial_state)

    # ── Results ──────────────────────────────────────────────────────────────
    plan = result.get("plan")
    reviewer = result.get("reviewer_output")
    error = result.get("error")
    plan_uri = result.get("plan_uri")
    retry_count = result.get("retry_count", 0)
    codegen_output = result.get("codegen_output")
    files_created = result.get("files_created", [])
    generated_output_dir = result.get("generated_output_dir")
    next_action = result.get("next_action")

    print(_separator())
    if error:
        print(f"  STATUS  : FAILED after {retry_count} attempt(s)")
        print(f"  ERROR   : {error}")
        if reviewer:
            print(f"\n  Last reviewer feedback:")
            print(f"    Score   : {reviewer.get('score')}")
            print(f"    Feedback: {reviewer.get('feedback')}")
    else:
        print(f"  STATUS  : COMPLETED")
        if reviewer:
            print(f"  Plan    : APPROVED on attempt {retry_count}")
            print(f"  Score   : {reviewer.get('score')} / 100")
            print(f"  Plan URI: {plan_uri}")

    print(_separator())

    if plan:
        print(f"\n  Plan: {plan.get('title')}")
        print(f"  Steps ({len(plan.get('steps', []))}):")
        for step in plan.get("steps", []):
            deps = ", ".join(step.get("dependencies", [])) or "none"
            print(f"    [{step['id']}] {step['name']}")
            print(f"          resource : {step.get('resource_type', 'n/a')}")
            print(f"          depends  : {deps}")

    print(_separator())

    if codegen_output:
        print(f"\n  CodeGen: COMPLETED")
        print(f"  Output dir: {generated_output_dir}")
        print(f"  Files created ({len(files_created)}):")
        for f in files_created:
            print(f"    {f}")
    else:
        print("\n  CodeGen: not run")

    print(_separator())

    print("\n  ToDo list:")
    for item in result.get("todo_list", []):
        if isinstance(item, dict):
            name   = item.get("task_name", "?")
            status = item.get("status", "?")
            node   = item.get("node_name", "?")
        else:
            name   = getattr(item, "task_name", "?")
            status = getattr(item, "status", "?")
            node   = getattr(item, "node_name", "?")
        print(f"    [{status:>11}]  {node} -> {name}")

    if next_action:
        print(_separator())
        print(f"\n  Final orchestrator decision: next_agent={next_action.get('next_agent')}")
        print(f"  Reason: {next_action.get('reason')}")

    # ── Push to GitHub ───────────────────────────────────────────────────────
    validation_output = result.get("validation_output")
    if codegen_output and os.environ.get("GITHUB_TOKEN"):
        print(_separator())
        print("\n  Pushing to GitHub ...")
        try:
            from digital_worker.tools.github_push import push_to_github  # noqa: PLC0415

            github_result = push_to_github(
                s3_bucket=S3_STATE_BUCKET,
                ticket_id=ticket_id,
            )
            val_status = "PASSED" if validation_output and validation_output.get("passed") else "FAILED"
            print(f"  GitHub push: DONE")
            print(f"  Branch     : {github_result['branch']}")
            print(f"  Releases   : {len(github_result['releases'])}")
            for r in github_result["releases"]:
                print(f"    {r['tag']} -> {r['url']}")
            print(f"  Validation : {val_status}")
            print(f"  Repo URL   : {github_result['repo_url']}")
        except Exception as exc:
            print(f"  GitHub push FAILED: {exc}")
    elif not os.environ.get("GITHUB_TOKEN"):
        print(_separator())
        print("\n  GitHub push: SKIPPED (GITHUB_TOKEN not set)")

    print(_separator("="))
    print()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the Digital Worker end-to-end (Planner + CodeGen)."
    )
    parser.add_argument(
        "--ticket",
        default=DEFAULT_TICKET,
        help=f"Jira ticket ID to process (default: {DEFAULT_TICKET})",
    )
    parser.add_argument(
        "--no-mcp",
        action="store_true",
        help="Disable MCP Docker tools for CodeGen agent",
    )
    args = parser.parse_args()
    asyncio.run(run(args.ticket, use_mcp=not args.no_mcp))


if __name__ == "__main__":
    main()

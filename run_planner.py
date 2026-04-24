"""
End-to-end runner for the Planner Agent (local file mode).

Usage
-----
    # From the repo root (venv activated):
    python run_planner.py                           # uses INFRA-9999 (default)
    python run_planner.py --ticket INFRA-1234       # use a different ticket

What it does
------------
1. Reads  data/sessions/{ticket_id}/input.json
2. Runs the planning subgraph (planner_node -> reviewer_node)
3. On success:  prints the approved plan + reviewer score
4. On failure:  prints the error and final reviewer feedback
5. Writes plan.json + messages/ to data/sessions/{ticket_id}/ (handled by the agent)

AWS note
--------
The LLM node calls Amazon Bedrock (Claude 3 Haiku).
Make sure your environment has valid AWS credentials:
    AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY / AWS_DEFAULT_REGION=us-east-1
Or use an SSO profile:
    aws sso login --profile <your-profile>
    export AWS_PROFILE=<your-profile>
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

# ── Make sure `src/` is on sys.path when running as a script ──────────────────
from pathlib import Path

_repo_root = Path(__file__).parent
sys.path.insert(0, str(_repo_root / "src"))
# ─────────────────────────────────────────────────────────────────────────────

from langchain_aws import ChatBedrockConverse  # noqa: E402

from digital_worker.graphs.subgraphs.planning_subgraph import (  # noqa: E402
    build_planning_subgraph,
)

# ── Configuration ─────────────────────────────────────────────────────────────
DEFAULT_TICKET = "INFRA-1234"
DATA_DIR = str(_repo_root / "data")
MODEL_ID = "us.meta.llama3-3-70b-instruct-v1:0"
AWS_REGION = "us-east-1"

# Set these directly in code when the client wants one shared guardrail
# applied to all LLM calls made by this runner.
BEDROCK_GUARDRAIL_ID = None
BEDROCK_GUARDRAIL_VERSION = "DRAFT"
BEDROCK_GUARD_LAST_TURN_ONLY = False
# ─────────────────────────────────────────────────────────────────────────────


def _separator(char: str = "─", width: int = 70) -> str:
    return char * width


def _build_guardrails_config() -> dict | None:
    """Return Bedrock guardrail config from code constants if enabled."""
    if not BEDROCK_GUARDRAIL_ID:
        return None

    return {
        "guardrailIdentifier": BEDROCK_GUARDRAIL_ID,
        "guardrailVersion": BEDROCK_GUARDRAIL_VERSION or "DRAFT",
    }


async def run(ticket_id: str) -> None:
    input_path = Path(DATA_DIR) / "sessions" / ticket_id / "input.json"
    if not input_path.exists():
        print(f"[ERROR] input.json not found at: {input_path}")
        print("  Create it first or pick a ticket with an existing file.")
        sys.exit(1)

    guardrails = _build_guardrails_config()

    print(_separator("═"))
    print(f"  Planner Agent — End-to-End Run")
    print(f"  Ticket  : {ticket_id}")
    print(f"  Input   : {input_path}")
    print(f"  Model   : {MODEL_ID}")
    print(
        "  Guardrail: "
        + (
            f"{guardrails['guardrailIdentifier']}"
            f" (version={guardrails['guardrailVersion']}, "
            f"last_turn_only={BEDROCK_GUARD_LAST_TURN_ONLY})"
            if guardrails
            else "disabled"
        )
    )
    print(_separator("═"))

    # ── Build LLM + graph ────────────────────────────────────────────────────
    llm = ChatBedrockConverse(
        model=MODEL_ID,
        region_name=AWS_REGION,
        guardrails=guardrails,
        guard_last_turn_only=BEDROCK_GUARD_LAST_TURN_ONLY,
    )
    graph = build_planning_subgraph(llm=llm, data_dir=DATA_DIR)

    initial_state = {
        "jira_ticket_id": ticket_id,
        "input_uri": str(input_path),
        "retry_count": 0,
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

    print(_separator())
    if error:
        print(f"  STATUS  : FAILED after {retry_count} attempt(s)")
        print(f"  ERROR   : {error}")
        if reviewer:
            print(f"\n  Last reviewer feedback:")
            print(f"    Score   : {reviewer.get('score')}")
            print(f"    Feedback: {reviewer.get('feedback')}")
    else:
        print(f"  STATUS  : APPROVED on attempt {retry_count}")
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
        print(f"    [{status:>11}]  {node} → {name}")

    print(_separator("═"))
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Planner Agent end-to-end.")
    parser.add_argument(
        "--ticket",
        default=DEFAULT_TICKET,
        help=f"Jira ticket ID to process (default: {DEFAULT_TICKET})",
    )
    args = parser.parse_args()
    asyncio.run(run(args.ticket))


if __name__ == "__main__":
    main()

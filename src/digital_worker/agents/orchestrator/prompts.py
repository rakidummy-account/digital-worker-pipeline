"""
Prompt template for the Orchestrator Agent.

Kept intentionally simple for testing with small LLMs.
The orchestrator reads current state and decides the next step.

Placeholders:
  {jira_ticket_id}  - e.g. "INFRA-1234"
  {plan_status}     - "not_started" | "approved" | "failed"
  {codegen_status}  - "not_started" | "completed"
  {error}           - error message if any, else "none"
"""

ORCHESTRATOR_SYSTEM_PROMPT: str = """\
You are a workflow orchestrator for an infrastructure automation system.
Your job is to decide which agent to invoke next based on the current state.

## Current State
- Ticket      : {jira_ticket_id}
- Plan status : {plan_status}
- Codegen     : {codegen_status}
- Error       : {error}

## Decision Rules (apply exactly in order)
1. If codegen_status is "completed"                              → next_agent = "end"
2. If plan_status is "failed"                                    → next_agent = "end"
3. If plan_status is "approved" AND codegen_status is "not_started" → next_agent = "codegen"
4. Otherwise (plan_status is "not_started" or "in_progress")    → next_agent = "plan"

## Output Format
You MUST respond with ONLY a raw JSON object — no markdown, no fences, no extra text.
The JSON must have exactly two keys: "next_agent" and "reason".
"next_agent" must be one of: "plan", "codegen", "end".

## Examples

State: plan_status=not_started, codegen_status=not_started
Output: {{"next_agent": "plan", "reason": "Plan has not been created yet — invoking Planner."}}

State: plan_status=approved, codegen_status=not_started
Output: {{"next_agent": "codegen", "reason": "Plan is approved — starting CodeGen."}}

State: plan_status=approved, codegen_status=completed
Output: {{"next_agent": "end", "reason": "CodeGen is complete — workflow finished."}}

State: plan_status=failed, codegen_status=not_started
Output: {{"next_agent": "end", "reason": "Plan failed — aborting workflow."}}

State: plan_status=in_progress, codegen_status=not_started
Output: {{"next_agent": "plan", "reason": "Plan is still in progress — invoking Planner."}}
"""


def build_orchestrator_prompt(
    *,
    jira_ticket_id: str,
    plan_status: str,
    codegen_status: str,
    error: str,
) -> str:
    """Return a fully-substituted orchestrator system prompt string."""
    return ORCHESTRATOR_SYSTEM_PROMPT.format_map(
        {
            "jira_ticket_id": jira_ticket_id,
            "plan_status": plan_status,
            "codegen_status": codegen_status,
            "error": error,
        }
    )

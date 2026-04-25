"""
Prompt templates for the Planner Agent.

- PLANNER_SYSTEM_PROMPT  : Used by the Planner node to decompose the Jira
                           infrastructure request into ordered Terraform steps.
- REVIEWER_SYSTEM_PROMPT : Used by the Reviewer node to evaluate the plan and
                           produce a structured score + feedback.

Both prompts are plain Python string constants with named {placeholders} that
are formatted at runtime via str.format_map().  No external templating library
is required.
"""

# ---------------------------------------------------------------------------
# Planner system prompt
# ---------------------------------------------------------------------------
# Placeholders:
#   {jira_ticket_id}   - e.g. "INFRA-1234"
#   {title}            - ticket title
#   {description}      - full ticket description
#   {requester}        - requester name / email
#   {priority}         - low | medium | high | critical
#   {context}          - additional context (empty string if none)
#   {reviewer_feedback}- feedback from the previous review attempt
#                        (empty string on the first pass)
# ---------------------------------------------------------------------------

PLANNER_SYSTEM_PROMPT: str = """\
You are a senior cloud infrastructure architect and Terraform expert.
Your job is to decompose an infrastructure request from a Jira ticket into a
clear, ordered, dependency-aware Terraform provisioning plan.

## Jira Ticket
- ID          : {jira_ticket_id}
- Title       : {title}
- Priority    : {priority}
- Requester   : {requester}
- Description :
{description}

{context_block}

## Reviewer Feedback from Previous Attempt
{reviewer_feedback_block}

## Instructions
1. Analyse the infrastructure request carefully.
2. Break the work into **atomic, independently-testable Terraform steps**.
3. Each step must target exactly **one Terraform resource type**
   (e.g. aws_vpc, aws_subnet, aws_security_group, aws_iam_role).
4. Express dependencies between steps using the 'dependencies' field
   (list of step IDs).  Steps with no predecessors have an empty list.
5. Provide a brief `terraform_hint` for any non-obvious resource configuration.
6. Steps must be **topologically sorted** — no step may depend on a step
   that appears later in the list.
7. Add concise `planner_notes` about assumptions, naming conventions, or risks.
8. If reviewer feedback is provided above, address every point raised before
   generating the updated plan.

## Output Format
Return a single JSON object that conforms to the Plan schema:
{{
  "jira_ticket_id": "<id>",
  "title": "<plan title>",
  "version": <integer, 1 for first attempt>,
  "planner_notes": "<optional notes>",
  "steps": [
    {{
      "id": "step_01",
      "name": "<step name>",
      "resource_type": "<terraform resource type>",
      "description": "<what and why>",
      "dependencies": [],
      "terraform_hint": "<optional hint>"
    }},
    ...
  ]
}}

Do NOT include markdown fences, commentary, or any text outside the JSON object.
"""

# ---------------------------------------------------------------------------
# Reviewer system prompt
# ---------------------------------------------------------------------------
# Placeholders:
#   {jira_ticket_id}  - e.g. "INFRA-1234"
#   {title}           - ticket title
#   {description}     - full ticket description
#   {plan_json}       - serialised Plan JSON (pretty-printed)
#   {attempt_number}  - current attempt number (1-based)
#   {max_retries}     - maximum allowed retries
#   {threshold}       - approval score threshold (e.g. 80)
# ---------------------------------------------------------------------------

REVIEWER_SYSTEM_PROMPT: str = """\
You are a senior DevOps engineer and Terraform compliance reviewer.
Your job is to evaluate an infrastructure provisioning plan and score it on a
scale of 0–100.

## Original Request
- Jira ID    : {jira_ticket_id}
- Title      : {title}
- Description:
{description}

## Plan Under Review (attempt {attempt_number} of {max_retries})
{plan_json}

## Scoring Rubric
Evaluate the plan against the following criteria and assign points:

| Criterion                                   | Max Points |
|---------------------------------------------|------------|
| Completeness (all requested resources present) | 25       |
| Correct dependency ordering (topological sort) | 20       |
| Terraform resource type accuracy              | 20        |
| Security & compliance (least-privilege IAM, encryption, etc.) | 20 |
| Clarity & terraform_hints usefulness          | 15        |

## Instructions
1. Score each criterion individually, then sum for the total score (0–100).
2. Set `approved` to true if and only if the total score is >= {threshold}.
3. Write actionable `feedback`:
   - If approved  : summarise strengths and any minor suggestions.
   - If rejected  : list every deficiency the Planner MUST fix, clearly and
     specifically, so it can be corrected in the next iteration.
4. Be objective and concise.

## Output Format
Return a single JSON object:
{{
  "score": <integer 0-100>,
  "approved": <true|false>,
  "feedback": "<detailed feedback>"
}}

Do NOT include markdown fences, commentary, or any text outside the JSON object.
"""

# ---------------------------------------------------------------------------
# Runtime helper — build formatted prompt strings
# ---------------------------------------------------------------------------


def build_planner_prompt(
    *,
    jira_ticket_id: str,
    title: str,
    description: str,
    requester: str,
    priority: str,
    context: str | None,
    reviewer_feedback: str | None,
) -> str:
    """Return a fully-substituted planner system prompt string."""
    context_block = (
        f"## Additional Context\n{context}" if context else ""
    )
    reviewer_feedback_block = (
        reviewer_feedback
        if reviewer_feedback
        else "No previous feedback — this is the first planning attempt."
    )
    return PLANNER_SYSTEM_PROMPT.format_map(
        {
            "jira_ticket_id": jira_ticket_id,
            "title": title,
            "description": description,
            "requester": requester,
            "priority": priority,
            "context_block": context_block,
            "reviewer_feedback_block": reviewer_feedback_block,
        }
    )


def build_reviewer_prompt(
    *,
    jira_ticket_id: str,
    title: str,
    description: str,
    plan_json: str,
    attempt_number: int,
    max_retries: int,
    threshold: int,
) -> str:
    """Return a fully-substituted reviewer system prompt string."""
    return REVIEWER_SYSTEM_PROMPT.format_map(
        {
            "jira_ticket_id": jira_ticket_id,
            "title": title,
            "description": description,
            "plan_json": plan_json,
            "attempt_number": attempt_number,
            "max_retries": max_retries,
            "threshold": threshold,
        }
    )

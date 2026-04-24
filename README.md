# Planner Agent

This repository contains a LangGraph-based planner agent that converts an infrastructure request into a structured Terraform provisioning plan.

The current implementation runs in local-file mode for input and output artifacts:

- It reads a Jira-style request from `data/sessions/{ticket_id}/input.json`
- It runs a two-step planning workflow: `planner_node -> reviewer_node`
- It retries planning when the reviewer rejects the plan
- It writes the generated plan back to `data/sessions/{ticket_id}/plan.json`
- It writes versioned planner artifacts to `data/sessions/{ticket_id}/messages/`

The runtime entrypoint for the end-to-end flow is `run_planner.py`.

## What This Does

At a high level, the planner agent does the following:

1. Reads an infrastructure request from a local JSON file.
2. Validates that request against the planner input schema.
3. Sends the request to an LLM through Amazon Bedrock.
4. Produces a structured plan made of Terraform-oriented provisioning steps.
5. Sends that plan to a reviewer node for scoring and approval.
6. Retries the plan generation loop until approval or retry exhaustion.
7. Saves the resulting plan and message artifacts locally.

## Relevant Folder Structure

Only the folders and files relevant to the planner flow are shown below.

```text
STT_IAC/
|-- run_planner.py
|-- requirements.txt
|-- data/
|   `-- sessions/
|       |-- INFRA-1234/
|       |   `-- input.json
|       `-- INFRA-9999/
|           |-- input.json
|           |-- plan.json
|           `-- messages/
|               `-- planner_v1.json
`-- src/
    `-- digital_worker/
        |-- agents/
        |   `-- planner/
        |       |-- agent.py
        |       |-- prompts.py
        |       |-- schema.py
        |       `-- middleware/
        |           |-- retry_middleware.py
        |           `-- todo_middleware.py
        `-- graphs/
            |-- state.py
            `-- subgraphs/
                `-- planning_subgraph.py
```

## Key Files

- `run_planner.py`
  End-to-end runner script. This is what you execute manually.

- `src/digital_worker/graphs/subgraphs/planning_subgraph.py`
  Builds the LangGraph planning workflow and routing logic.

- `src/digital_worker/agents/planner/agent.py`
  Implements the planner node and reviewer node, including local artifact reads and writes.

- `src/digital_worker/agents/planner/schema.py`
  Defines the request, plan, reviewer, and ToDo tracking schemas.

- `src/digital_worker/agents/planner/prompts.py`
  Contains the planner and reviewer prompt builders.

- `src/digital_worker/agents/planner/middleware/todo_middleware.py`
  Tracks node progress in a ToDo list stored in graph state.

- `src/digital_worker/agents/planner/middleware/retry_middleware.py`
  Adds retry behavior for transient node-level failures.

- `data/sessions/{ticket_id}/input.json`
  Input request file for a specific Jira-style infrastructure request.

## Input File Format

Each request is stored as:

```json
{
  "jira_ticket_id": "INFRA-1234",
  "title": "Provision S3 Data Lake with IAM Access Controls",
  "description": "...",
  "requester": "bob@example.com",
  "priority": "medium",
  "context": "..."
}
```

Required fields:

- `jira_ticket_id`
- `title`
- `description`
- `requester`
- `priority`
- `context`

## Output Artifacts

For a ticket like `INFRA-1234`, the planner uses this layout:

```text
data/sessions/INFRA-1234/
|-- input.json
|-- plan.json
`-- messages/
    |-- planner_v1.json
    |-- planner_v2.json
    `-- ...
```

- `input.json`
  Original infrastructure request.

- `plan.json`
  Latest generated plan.

- `messages/planner_v{n}.json`
  Versioned planner artifacts for each planner attempt.

## Prerequisites

Before running the planner, make sure you have:

- Python 3.10+
- Access to Amazon Bedrock in `us-east-1`
- A usable Bedrock inference profile for the configured chat model
- Valid AWS credentials available in your shell
- If the client has set up a Bedrock guardrail: the guardrail ID and version number

The current runner uses this model ID:

```text
us.meta.llama3-3-70b-instruct-v1:0
```

This is an inference-profile-backed Bedrock model ID. A plain on-demand model ID is not sufficient for this setup.

## Setup

From the repository root:

```powershell
python -m venv stt_iac_venv
stt_iac_venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

If your PowerShell execution policy blocks activation, use:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
stt_iac_venv\Scripts\Activate.ps1
```

## Configure AWS Credentials

You need Bedrock access before running the planner.

### Option 1: Static environment variables

```powershell
$env:AWS_ACCESS_KEY_ID = "<your-access-key>"
$env:AWS_SECRET_ACCESS_KEY = "<your-secret-key>"
$env:AWS_DEFAULT_REGION = "us-east-1"
```

### Option 2: AWS profile or SSO

```powershell
aws sso login --profile <your-profile>
$env:AWS_PROFILE = "<your-profile>"
$env:AWS_DEFAULT_REGION = "us-east-1"
```

## Configure Bedrock Guardrail

If the client has set up a Bedrock guardrail, configure it directly in `run_planner.py` alongside the model settings:

```python
MODEL_ID = "us.meta.llama3-3-70b-instruct-v1:0"
AWS_REGION = "us-east-1"

BEDROCK_GUARDRAIL_ID = "gr-abc123xyz"     # guardrail identifier from AWS console
BEDROCK_GUARDRAIL_VERSION = "1"           # published version number, or "DRAFT"
BEDROCK_GUARD_LAST_TURN_ONLY = False      # True to guard only the latest user turn
```

The same guardrail is automatically applied to every LLM call in the planner flow — both the planner node and the reviewer node use the same shared `ChatBedrockConverse` instance built in `run_planner.py`.

To disable the guardrail, set `BEDROCK_GUARDRAIL_ID = None`.

The startup output will confirm whether guardrails are active:

```text
Guardrail: gr-abc123xyz (version=1, last_turn_only=False)
```

or when disabled:

```text
Guardrail: disabled
```

## How To Run

### Run the default sample ticket

```powershell
python run_planner.py
```

This uses the default ticket:

```text
INFRA-9999
```

### Run a specific ticket

```powershell
python run_planner.py --ticket INFRA-1234
```

## What Happens During a Run

When you execute `run_planner.py`, it:

1. Locates `data/sessions/{ticket_id}/input.json`
2. Builds a `ChatBedrockConverse` client
3. Builds the planning subgraph
4. Starts the graph with initial state
5. Runs planner and reviewer nodes
6. Prints approval status, reviewer score, plan summary, and ToDo status
7. Persists the plan and versioned planner artifacts locally

## Expected Console Output

On success, you should see output similar to:

```text
Planner Agent — End-to-End Run
Ticket    : INFRA-9999
Input     : ...\data\sessions\INFRA-9999\input.json
Model     : us.meta.llama3-3-70b-instruct-v1:0
Guardrail : gr-abc123xyz (version=1, last_turn_only=False)

Running graph ...

STATUS  : APPROVED on attempt 1
Score   : 88 / 100
Plan URI: ...\data\sessions\INFRA-9999\plan.json
```

When no guardrail is configured, the guardrail line reads `disabled`.

If the reviewer rejects the plan, the graph retries automatically until it is approved or the retry limit is reached.

## Current Sample Tickets

Two sample input files are already present:

- `data/sessions/INFRA-9999/input.json`
  Example request for a VPC with public and private subnets.

- `data/sessions/INFRA-1234/input.json`
  Example request for an S3 data lake with IAM access controls.

## Creating a New Input Ticket

To test a new request:

1. Create a new folder at `data/sessions/<YOUR-TICKET-ID>/`
2. Add an `input.json` file using the required schema
3. Run:

```powershell
python run_planner.py --ticket <YOUR-TICKET-ID>
```

Example:

```powershell
python run_planner.py --ticket INFRA-5678
```

## Troubleshooting

### `input.json not found`

Make sure the file exists at:

```text
data/sessions/<ticket_id>/input.json
```

### Bedrock validation or access errors

Check the following:

- Your AWS credentials are valid
- Your AWS region is set to `us-east-1`
- Your account has Bedrock access for the configured inference profile
- The configured model ID is available in your account

### Retries exhausted

If the run ends after the retry limit, inspect:

- The reviewer feedback printed in the console
- The saved `plan.json`
- The versioned files in `messages/`

## Summary

This project slice provides a local end-to-end planner workflow that:

- accepts a Jira-style infrastructure request from `data/`
- routes it through a LangGraph planner-reviewer loop
- uses Amazon Bedrock for structured plan generation and review
- stores all artifacts locally
- can be run directly through `run_planner.py`
# Repository Structure Plan

Stack: **LangGraph** (orchestration / state machines) · **LangChain** (LLM, tools, retrievers, memory) · **AWS Bedrock AgentCore** (managed runtime, gateway, identity, memory, observability) · **SSRAI** (internal observability/client wrappers already in `docs/`).

---

## 1. High-Level Goals

- Clear separation between **agents**, **graphs (workflows)**, **tools**, **models**, and **runtime/deployment**.
- Each agent is independently testable and deployable to **Bedrock AgentCore Runtime**.
- LangGraph graphs compose one or more agents (supervisor / router / hierarchical patterns).
- Centralized **config**, **observability** (SSRAI + AgentCore), and **infra-as-code**.
- Support local dev (LangChain only) and cloud runtime (AgentCore) with the same codebase.

---

## 2. Proposed Top-Level Structure

```
digital_worker/
├── README.md
├── pyproject.toml                # poetry / uv / hatch — single source for deps
├── uv.lock / poetry.lock
├── .env.example
├── .gitignore
├── Makefile                      # common dev commands (lint, test, run, deploy)
│
├── docs/                         # existing docs stay here
│   ├── architecture.md
│   ├── agents/                   # one md per agent
│   └── runbooks/
│
├── infra/                        # IaC for AWS (AgentCore, IAM, Bedrock, S3, DDB) — Terraform
│   ├── terraform/
│   │   ├── main.tf
│   │   ├── variables.tf
│   │   ├── outputs.tf
│   │   ├── providers.tf          # aws, awscc (for AgentCore resources)
│   │   ├── backend.tf            # S3 + DynamoDB state lock
│   │   ├── envs/
│   │   │   ├── dev.tfvars
│   │   │   ├── stage.tfvars
│   │   │   └── prod.tfvars
│   │   └── modules/
│   │       ├── agentcore_runtime/     # awscc_bedrockagentcore_runtime
│   │       ├── agentcore_gateway/     # gateway + targets (MCP)
│   │       ├── agentcore_identity/    # workload identity + OAuth providers
│   │       ├── agentcore_memory/      # memory store + strategies
│   │       ├── bedrock_guardrail/
│   │       ├── ecr_repository/
│   │       ├── iam/                   # execution + invocation roles
│   │       ├── dynamodb/              # checkpointer + session tables
│   │       └── observability/         # CloudWatch log groups, OTel config
│   └── README.md
│
├── deployment/
│   ├── Dockerfile                # ARM64 image required by AgentCore Runtime
│   ├── docker-compose.yml        # local dev (LangGraph server, redis, etc.)
│   ├── entrypoint.py             # AgentCore Runtime entrypoint (BedrockAgentCoreApp)
│   └── scripts/
│       ├── deploy_agent.sh       # agentcore configure + launch
│       └── invoke_agent.sh
│
├── src/
│   └── digital_worker/
│       ├── __init__.py
│       │
│       ├── config/               # pydantic-settings, env loading, model registry
│       │   ├── __init__.py
│       │   ├── settings.py
│       │   ├── models.py         # Bedrock model IDs, temperatures, regions
│       │   └── prompts/          # prompt templates (jinja / .md / .txt)
│       │
│       ├── models/               # LLM client factories [SSRAI Gateway (LangChain wrappers)]
│       │   ├── __init__.py
│       │   ├── bedrock.py        # ChatBedrockConverse factory
│       │   └── embeddings.py     # BedrockEmbeddings factory
│       │
│       ├── tools/                # LangChain @tool definitions
│       │   ├── __init__.py
│       │   ├── base.py
│       │   ├── retrieval/        # KB / vector store tools
│       │   ├── api/              # external REST/SOAP wrappers
│       │   ├── aws/              # S3, DDB, Lambda invokers
│       │   └── gateway/          # tools loaded from AgentCore Gateway (MCP)
│       │
│       ├── memory/               # AgentCore Memory + LangGraph checkpointers
│       │   ├── __init__.py
│       │   ├── agentcore_memory.py
│       │   ├── checkpointer.py   # DynamoDB / Redis / Postgres saver
│       │   └── store.py          # long-term store abstraction
│       │
│       ├── agents/               # individual agents (one folder each)
│       │   ├── __init__.py
│       │   ├── base.py           # BaseAgent contract
│       │   ├── orchestrator/     # routes work, owns global state, delegates
│       │   │   ├── __init__.py
│       │   │   ├── agent.py
│       │   │   ├── prompts.py
│       │   │   └── schema.py
│       │   ├── planner/          # decomposes task into ordered steps / DAG
│       │   │   ├── __init__.py
│       │   │   ├── agent.py
│       │   │   ├── prompts.py
│       │   │   └── schema.py
│       │   ├── codegen/          # generates / edits code for each plan step
│       │   │   ├── __init__.py
│       │   │   ├── agent.py
│       │   │   ├── prompts.py
│       │   │   └── schema.py
│       │   └── validator/        # static checks, tests, lint, policy validation
│       │       ├── __init__.py
│       │       ├── agent.py
│       │       ├── prompts.py
│       │       └── schema.py
│       │
│       ├── graphs/               # LangGraph workflows composing agents
│       │   ├── __init__.py
│       │   ├── state.py          # shared TypedDict / pydantic state
│       │   ├── router.py         # orchestrator conditional edges
│       │   ├── main_graph.py     # Orchestrator -> Planner -> CodeGen -> Validator (loop)
│       │   └── subgraphs/
│       │       ├── planning_subgraph.py
│       │       └── codegen_validate_subgraph.py   # CodeGen <-> Validator feedback loop
│       │
│       ├── runtime/              # AgentCore Runtime integration
│       │   ├── __init__.py
│       │   ├── app.py            # BedrockAgentCoreApp() + @app.entrypoint
│       │   ├── identity.py       # AgentCore Identity / inbound + outbound auth
│       │   └── streaming.py
│       │
│       ├── observability/        # SSRAI + AgentCore observability glue
│       │   ├── __init__.py
│       │   ├── ssrai_client.py   # wraps docs/SSRAIClient_usage.md
│       │   ├── tracing.py        # OpenTelemetry / GenAI semconv
│       │   └── logging.py
│       │
│       ├── guardrails/           # Bedrock Guardrails integration
│       │   ├── __init__.py
│       │   └── policies.py
│       │
│       └── utils/
│           ├── __init__.py
│           ├── retry.py
│           └── ids.py
│
├── tests/
│   ├── unit/
│   │   ├── agents/
│   │   ├── tools/
│   │   └── graphs/
│   ├── integration/
│   │   ├── test_bedrock_runtime.py
│   │   └── test_agentcore_invoke.py
│   └── evals/                    # langsmith / ragas / custom evals
│
├── notebooks/                    # exploration & demos
│   ├── 01_local_langgraph.ipynb
│   ├── 02_bedrock_chat.ipynb
│   └── 03_agentcore_invoke.ipynb
│
└── .github/
    └── workflows/
        ├── ci.yml                # lint + unit tests
        ├── eval.yml              # nightly evals
        └── deploy.yml            # build ARM64 image -> ECR -> AgentCore
```

---

## 3. Component Responsibilities

### 3.1 `agents/`
Four agents, each a folder exposing `build_agent() -> Runnable` (LangChain) or `build_node() -> Callable` (LangGraph node). Each declares its **tools**, **prompt**, **model**, and **schema** locally. No agent imports `graphs/` or `runtime/`.

| Agent | Role | Primary tools | Output schema |
|-------|------|---------------|---------------|
| **Orchestrator** | Entry point. Maintains global state, decides next agent, handles retries, escalations, human-in-the-loop. | memory read/write, routing | `NextAction` (agent id + reason) |
| **Planner** | Breaks the user goal into an ordered list of atomic steps (DAG). Re-plans when Validator rejects. | retrieval (KB / repo index), schema tools | `Plan` (list of `Step`) |
| **CodeGen** | Executes one plan step: generates or edits code, produces diffs/patches. Calls file and repo tools. | fs read/write, repo search, exec sandbox | `CodeArtifact` (files, diff, rationale) |
| **Validator** | Runs lint, type-check, unit tests, policy/guardrail checks on the artifact. Emits pass/fail + findings. | test runner, linters, Bedrock Guardrails | `ValidationReport` (status, findings) |

Control flow (see [graphs/main_graph.py](src/digital_worker/graphs/main_graph.py)):

```
USER ──► Orchestrator ──► Planner ──► Orchestrator
                                         │
                                         ▼
                     ┌──────────► CodeGen ──► Validator ──► Orchestrator
                     │                                         │
                     └────────── (fail / re-plan) ◄────────────┘
                                                              │ (pass all steps)
                                                              ▼
                                                           FINAL
```

### 3.2 `graphs/`
- Defines `StateGraph` workflows:
  - **Orchestrator-as-supervisor**: conditional edges from Orchestrator to Planner / CodeGen / Validator / END.
  - **CodeGen ↔ Validator loop**: subgraph retries on validation failure (bounded by `max_attempts`).
  - **Human-in-the-loop**: interrupt before destructive CodeGen writes; checkpointer resumes after approval.
- `state.py` is the single source of truth for shared state (`goal`, `plan`, `current_step`, `artifacts`, `validation`, `history`).

### 3.3 `runtime/app.py` (AgentCore entrypoint)
```python
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from digital_worker.graphs.main_graph import build_graph

app = BedrockAgentCoreApp()
graph = build_graph()

@app.entrypoint
async def invoke(payload, context):
    async for event in graph.astream(payload, config={"configurable": {"thread_id": context.session_id}}):
        yield event

if __name__ == "__main__":
    app.run()
```

### 3.4 `memory/`
- **Short-term** = LangGraph checkpointer (DynamoDB/Redis).
- **Long-term** = AgentCore Memory (semantic / summary / user preferences).
- Adapter pattern so local dev can swap to `InMemorySaver`.

### 3.5 `tools/gateway/`
- Tools surfaced via **AgentCore Gateway** (MCP) — loaded dynamically at startup so new tools require no redeploy.

### 3.6 `observability/`
- Wraps the existing **SSRAI** client (`docs/SSRAIClient_usage.md`).
- Emits OTel spans following GenAI semantic conventions; AgentCore Observability picks them up in CloudWatch GenAI Dashboard.

### 3.7 `guardrails/`
- Centralized Bedrock Guardrail IDs + helpers applied to every model call.

---

## 4. Dependency Layering (import direction)

```
config  ──►  models / prompts
tools   ──►  models, config
memory  ──►  config
agents  ──►  models, tools, memory, prompts, observability, guardrails
graphs  ──►  agents, memory, observability
runtime ──►  graphs, observability, identity
```

No upward imports. `agents/` must never import `graphs/` or `runtime/`.

---

## 5. Configuration Strategy

- `pydantic-settings` in [src/digital_worker/config/settings.py](src/digital_worker/config/settings.py) reads:
  - `AWS_REGION`, `BEDROCK_MODEL_ID`, `AGENTCORE_RUNTIME_ARN`
  - `AGENTCORE_MEMORY_ID`, `AGENTCORE_GATEWAY_URL`
  - `SSRAI_*` (per existing docs)
- `.env.example` documents every variable.

---

## 6. Local vs Cloud Execution

| Concern        | Local dev                          | AgentCore Runtime                |
|----------------|------------------------------------|----------------------------------|
| Entrypoint     | `langgraph dev` / `python -m ...`  | `app.run()` in container         |
| Checkpointer   | `InMemorySaver`                    | DynamoDB saver                   |
| Memory         | local dict                         | AgentCore Memory                 |
| Tools          | python-imported                    | Gateway (MCP) + local            |
| Auth           | env creds                          | AgentCore Identity (inbound/outbound) |
| Observability  | console + SSRAI                    | CloudWatch + SSRAI               |

Switch is driven entirely by `settings.ENV` — no code branches inside agents/graphs.

---

## 7. Testing Strategy

- **Unit**: mock LLM via `FakeListChatModel`; assert tool call sequences and graph transitions.
- **Integration**: hit Bedrock with a cheap model (e.g. Haiku) behind a marker `@pytest.mark.bedrock`.
- **Evals**: dataset-driven, run nightly in CI; results pushed to  S3.

---
 
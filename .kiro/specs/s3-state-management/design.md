# Design Document: S3 State Management

## Overview

This design migrates the Digital Worker pipeline from local filesystem state management to Amazon S3. A single centralized S3 bucket replaces the local `data/` directory. The `data_dir` parameter threaded through all builders is replaced with `s3_bucket`. All read/write operations in the Planner agent, CodeGen tools, and Validation agent are converted from `Path()`/`os` calls to `boto3` S3 API calls. The S3 key structure mirrors the existing folder layout exactly.

The bucket name comes from the `S3_STATE_BUCKET` environment variable with a static default (`stt-digital-worker-state`) for testing. Every agent creates its own `boto3.client("s3")` at build time. No local temp cache is used; every tool invocation hits S3 directly.

## Architecture

```mermaid
graph TD
    A[run_planner.py / agentcore_app.py] -->|s3_bucket| B[build_main_graph]
    B -->|s3_bucket| C[build_orchestrator_node]
    B -->|s3_bucket| D[build_planning_subgraph]
    B -->|s3_bucket| E[build_codegen_node]
    D -->|s3_bucket| F[build_planner_node]
    D -->|s3_bucket| G[build_reviewer_node]
    E -->|s3_bucket| H[build_codegen_tools]

    F -->|get_object / put_object| S3[(S3 State Bucket)]
    H -->|get_object / put_object / list_objects_v2| S3
```

### S3 Key Layout

```
s3://{S3_STATE_BUCKET}/
├── org_knowledge.json                          ← root level, read by CodeGen
└── sessions/
    └── {ticket_id}/
        ├── input.json                          ← read by Planner
        ├── plan.json                           ← written by Planner (versioned)
        ├── messages/
        │   ├── planner_v1.json
        │   └── planner_v2.json
        └── generated/
            └── terraform/modules/{name}/
                ├── versions.tf
                ├── variable.tf
                ├── data.tf
                ├── main.tf
                ├── outputs.tf
                └── example/
                    ├── provider.tf
                    ├── variables.tf
                    ├── data.tf
                    ├── main.tf
                    ├── terraform.tfvars
                    └── outputs.tf
```

## Components and Interfaces

### 1. S3 Configuration Constant

```python
# In run_planner.py and agentcore_app.py
S3_STATE_BUCKET = os.environ.get("S3_STATE_BUCKET", "stt-digital-worker-state")
```

### 2. Planner Agent S3 Helpers

Current local helpers in `planner/agent.py`:

```python
# Before
def _local_path_input(data_dir, ticket_id) -> Path
def _local_path_plan(data_dir, ticket_id) -> Path
def _local_path_messages(data_dir, ticket_id, version) -> Path
def _load_input_local(data_dir, ticket_id) -> dict
def _save_plan_local(data_dir, plan) -> tuple[str, str]
```

New S3 helpers:

```python
# After
def _s3_key_input(ticket_id) -> str
def _s3_key_plan(ticket_id) -> str
def _s3_key_messages(ticket_id, version) -> str
def _load_input_s3(s3_client, bucket, ticket_id) -> dict
def _save_plan_s3(s3_client, bucket, plan) -> tuple[str, str]
```

Key mapping:
- `_s3_key_input(ticket_id)` → `sessions/{ticket_id}/input.json`
- `_s3_key_plan(ticket_id)` → `sessions/{ticket_id}/plan.json`
- `_s3_key_messages(ticket_id, version)` → `sessions/{ticket_id}/messages/planner_v{version}.json`

`_load_input_s3` calls `s3_client.get_object(Bucket=bucket, Key=key)` and parses the JSON body. On `NoSuchKey`, it raises `FileNotFoundError` with a clear message.

`_save_plan_s3` calls `s3_client.put_object()` for both `plan.json` and `messages/planner_v{n}.json`, returns S3 URIs (`s3://{bucket}/...`).

### 3. CodeGen Tools S3 Interface

Each tool's signature stays the same (the ReAct agent calls them by name with the same arguments). Only the internal implementation changes from `Path()` to `boto3`:

| Tool | Current I/O | New I/O |
|------|-------------|---------|
| `retrieve_org_knowledge` | `open(org_knowledge_path)` | `s3.get_object(Key="org_knowledge.json")` |
| `retrieve_plan_json` | plan from state or `open(plan_json_path)` | plan from state or `s3.get_object(Key="sessions/{ticket}/plan.json")` |
| `create_folder` | `Path.mkdir()` | No-op (S3 doesn't need explicit folders) |
| `write_file` | `Path.write_text()` | `s3.put_object(Key="sessions/{ticket}/generated/{path}")` |
| `read_file` | `Path.read_text()` | `s3.get_object(Key="sessions/{ticket}/generated/{path}")` |
| `list_generated_files` | `Path.rglob("*")` | `s3.list_objects_v2(Prefix="sessions/{ticket}/generated/")` |
| `list_folder` | `Path.iterdir()` | `s3.list_objects_v2(Prefix=..., Delimiter="/")` |

### 4. Builder Parameter Change

All builder functions change their signature:

```python
# Before
def build_main_graph(llm, data_dir: str, codegen_tools=None, checkpointer=None)
def build_planning_subgraph(llm, data_dir: str, tools=None, checkpointer=None)
def build_planner_node(llm, data_dir: str, tools=None)
def build_reviewer_node(llm, data_dir: str)
def build_orchestrator_node(llm, data_dir: str)
def build_codegen_node(llm, data_dir: str, tools=None)
def build_codegen_tools(data_dir: str, ticket_id: str, plan=None)

# After
def build_main_graph(llm, s3_bucket: str, codegen_tools=None, checkpointer=None)
def build_planning_subgraph(llm, s3_bucket: str, tools=None, checkpointer=None)
def build_planner_node(llm, s3_bucket: str, tools=None)
def build_reviewer_node(llm, s3_bucket: str)
def build_orchestrator_node(llm, s3_bucket: str)
def build_codegen_node(llm, s3_bucket: str, tools=None)
def build_codegen_tools(s3_bucket: str, ticket_id: str, plan=None)
```

### 5. boto3 Client Management

Each agent creates its own `boto3.client("s3")` at build time (inside the builder function, not per-invocation). This is thread-safe and reusable.

```python
def build_planner_node(llm, s3_bucket: str, tools=None):
    s3_client = boto3.client("s3")
    # ... s3_client captured in closure
```

### 6. Validation Agent

`validation/agent.py` uses the same pattern. `build_validation_tools(data_dir, ticket_id)` becomes `build_validation_tools(s3_bucket, ticket_id)`. The three tools (`terraform_init`, `list_tf_files`, `read_tf_file`) and the `_apply_tf_patches` function switch from `Path()` reads/writes to S3 get/put operations. `run_validation()` accepts `s3_bucket` instead of `data_dir`.

### 7. Files That Do NOT Change

- `src/digital_worker/agents/planner/schema.py` — no filesystem references
- `src/digital_worker/agents/planner/prompts.py` — no filesystem references
- `src/digital_worker/agents/codegen/schema.py` — no filesystem references
- `src/digital_worker/agents/codegen/prompts.py` — no filesystem references
- `src/digital_worker/agents/orchestrator/schema.py` — no filesystem references
- `src/digital_worker/agents/orchestrator/prompts.py` — no filesystem references
- All middleware files — no filesystem references
- `src/digital_worker/tools/gateway/` — MCP/fallback tools, no filesystem references

## Data Models

`PlannerGraphState` in `src/digital_worker/graphs/state.py` already stores URIs as strings. No schema changes are needed. The `input_uri`, `plan_uri`, and `generated_output_dir` fields become S3 URIs (`s3://{bucket}/sessions/{ticket_id}/...`) instead of local paths.

`CodegenOutput` schema's `generated_output_dir` field becomes an S3 prefix string (`s3://{bucket}/sessions/{ticket_id}/generated/`). The `files_created` list becomes relative S3 keys instead of local relative paths.


## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: S3 bucket name resolution

*For any* string value assigned to the `S3_STATE_BUCKET` environment variable, the resolved bucket name used by the pipeline SHALL equal that string. When the variable is unset, the resolved bucket name SHALL equal the static default `stt-digital-worker-state`.

**Validates: Requirements 1.1**

### Property 2: S3 key structure matches local folder layout

*For any* ticket ID string, the S3 keys generated by the helper functions (`_s3_key_input`, `_s3_key_plan`, `_s3_key_messages`) SHALL follow the pattern `sessions/{ticket_id}/input.json`, `sessions/{ticket_id}/plan.json`, and `sessions/{ticket_id}/messages/planner_v{n}.json` respectively.

**Validates: Requirements 1.3**

### Property 3: Planner input round-trip via S3

*For any* valid input JSON dict written to `sessions/{ticket_id}/input.json` in S3, calling `_load_input_s3` with the same bucket and ticket ID SHALL return a dict equal to the original.

**Validates: Requirements 2.1**

### Property 4: Planner plan persistence round-trip via S3

*For any* valid Plan object, calling `_save_plan_s3` followed by reading `sessions/{ticket_id}/plan.json` and `sessions/{ticket_id}/messages/planner_v{n}.json` from S3 SHALL produce JSON content that round-trips to an equivalent Plan.

**Validates: Requirements 2.2, 2.3**

### Property 5: CodeGen org_knowledge round-trip via S3

*For any* valid org_knowledge JSON dict written to `org_knowledge.json` in S3, calling the `retrieve_org_knowledge` tool SHALL return JSON content that parses to an equivalent dict.

**Validates: Requirements 3.1**

### Property 6: CodeGen write_file/read_file round-trip via S3

*For any* file path string and content string, calling `write_file(file_path, content)` followed by `read_file(file_path)` SHALL return the original content.

**Validates: Requirements 3.3, 3.4**

### Property 7: CodeGen list_generated_files completeness

*For any* set of file paths written via `write_file`, calling `list_generated_files` SHALL return a set of relative keys that is equal to the set of written file paths.

**Validates: Requirements 3.5**

### Property 8: CodeGen list_folder single-level listing

*For any* set of files written at various directory depths, calling `list_folder(prefix)` SHALL return only the immediate children (files and sub-prefixes) under that prefix, not deeply nested objects.

**Validates: Requirements 3.7**

### Property 9: S3 URI format consistency in graph state

*For any* ticket ID and bucket name, the `plan_uri`, `input_uri`, and `generated_output_dir` state fields SHALL match the format `s3://{bucket}/sessions/{ticket_id}/...` where the path component corresponds to the correct S3 key.

**Validates: Requirements 5.1, 5.2, 5.3**

## Error Handling

| Scenario | Handling |
|----------|----------|
| `input.json` missing in S3 | `_load_input_s3` catches `ClientError` with code `NoSuchKey` and raises `FileNotFoundError` with message including the bucket and key. |
| `org_knowledge.json` missing | `retrieve_org_knowledge` tool returns `"Org knowledge file not found."` string (same behavior as current local version). |
| `plan.json` missing (no state cache) | `retrieve_plan_json` tool returns `"plan.json not found."` string. |
| `read_file` for non-existent key | Returns `"File not found: {file_path}"` string. |
| S3 permission errors | Allowed to propagate as `ClientError` — the caller (LangGraph node) handles retries via `RetryMiddleware`. |
| S3 throttling | boto3 built-in retry handles transient 503/throttle errors. |

## Testing Strategy

### Testing Framework

- Test runner: `pytest` with `pytest-asyncio` (already configured in `pyproject.toml`)
- AWS mocking: `moto[s3]` (already in dev dependencies) — provides in-process S3 mock, no real AWS credentials needed
- Property-based testing: `hypothesis` library — must be added to dev dependencies in `pyproject.toml`

### Dual Testing Approach

**Unit tests** verify specific examples and edge cases:
- Planner reads seeded `input.json` from mocked S3 and populates state correctly
- Plan written to S3 is valid JSON and readable
- Missing `input.json` raises `FileNotFoundError`
- CodeGen tools return expected strings for missing files
- `create_folder` is a no-op (no S3 objects created)
- Integration test: full planning subgraph runs against mocked S3 bucket

**Property-based tests** verify universal properties across all inputs:
- Each correctness property (1–9) is implemented as a single property-based test using `hypothesis`
- Each test is configured to run a minimum of 100 iterations
- Each test is tagged with a comment: `**Feature: s3-state-management, Property {number}: {property_text}**`
- Generators produce random ticket IDs, file paths, JSON content, and bucket names constrained to valid S3 naming rules

### Test File Organization

- `tests/conftest.py` — updated with moto S3 fixtures (mocked bucket, seeded data)
- `tests/unit/test_s3_helpers.py` — unit tests for planner S3 helper functions
- `tests/unit/test_codegen_tools_s3.py` — unit tests for CodeGen S3 tools
- `tests/properties/test_s3_properties.py` — all property-based tests for correctness properties 1–9
- `tests/integration/test_planning_subgraph.py` — updated to use mocked S3 instead of local filesystem

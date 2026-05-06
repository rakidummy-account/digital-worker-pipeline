# Requirements Document

## Introduction

This feature migrates the Digital Worker pipeline's state management from local filesystem operations to a centralized Amazon S3 bucket. Currently, all agents (Planner, CodeGen, Validation) read and write artifacts (input.json, plan.json, planner messages, generated Terraform files, org_knowledge.json) to a local `data/` directory. After this migration, all state will be stored in a single shared S3 bucket, enabling multi-user concurrent access, durability, versioning, and production-readiness for the AWS Bedrock AgentCore deployment.

## Glossary

- **Digital Worker Pipeline**: The LangGraph-based multi-agent system that converts Jira infrastructure requests into Terraform code.
- **S3 State Bucket**: The single centralized Amazon S3 bucket where all pipeline artifacts are stored.
- **Planner Agent**: The agent that reads input.json and generates a structured Terraform provisioning plan (plan.json).
- **CodeGen Agent**: The ReAct agent that reads the plan and org_knowledge.json, then generates L1/L2 Terraform module files.
- **Validation Agent**: The standalone agent that reads generated Terraform files, diagnoses errors, and writes patches.
- **Session**: A folder structure under `sessions/{ticket_id}/` containing all artifacts for one Jira ticket.
- **L1 Module**: A reusable, generic Terraform module (5 files: versions.tf, variable.tf, data.tf, main.tf, outputs.tf).
- **L2 Example**: A concrete deployment consuming the L1 module (6 files: provider.tf, variables.tf, data.tf, main.tf, terraform.tfvars, outputs.tf).
- **S3_STATE_BUCKET**: Environment variable holding the S3 bucket name used for state storage.
- **data_dir**: The current local filesystem path parameter threaded through all agent builders, to be replaced by s3_bucket.

## Requirements

### Requirement 1

**User Story:** As a pipeline operator, I want all pipeline artifacts stored in a single S3 bucket, so that the system supports durable, centralized state management for multi-user production deployments.

#### Acceptance Criteria

1. WHEN the pipeline starts, THE Digital Worker Pipeline SHALL read the S3 bucket name from the `S3_STATE_BUCKET` environment variable with a static default value for testing.
2. WHEN any agent reads or writes an artifact, THE Digital Worker Pipeline SHALL use S3 `get_object` and `put_object` operations instead of local filesystem operations.
3. WHEN the S3 bucket is configured, THE S3 State Bucket SHALL store all artifacts under the same key structure as the current local folder layout (`org_knowledge.json` at root, `sessions/{ticket_id}/...` for session data).

### Requirement 2

**User Story:** As a pipeline operator, I want the Planner Agent to read input and write plans to S3, so that planning artifacts are centrally stored and versioned.

#### Acceptance Criteria

1. WHEN the Planner Agent starts processing a ticket, THE Planner Agent SHALL read `sessions/{ticket_id}/input.json` from the S3 State Bucket.
2. WHEN the Planner Agent generates a plan, THE Planner Agent SHALL write `sessions/{ticket_id}/plan.json` to the S3 State Bucket.
3. WHEN the Planner Agent generates a plan, THE Planner Agent SHALL write `sessions/{ticket_id}/messages/planner_v{n}.json` to the S3 State Bucket for each plan version.
4. IF the input.json key does not exist in S3, THEN THE Planner Agent SHALL raise a clear error indicating the missing input file.

### Requirement 3

**User Story:** As a pipeline operator, I want the CodeGen Agent tools to operate against S3, so that generated Terraform files are stored centrally.

#### Acceptance Criteria

1. WHEN the CodeGen Agent calls `retrieve_org_knowledge`, THE CodeGen tool SHALL read `org_knowledge.json` from the S3 State Bucket root.
2. WHEN the CodeGen Agent calls `retrieve_plan_json`, THE CodeGen tool SHALL read `sessions/{ticket_id}/plan.json` from the S3 State Bucket (or return the plan from graph state if already loaded).
3. WHEN the CodeGen Agent calls `write_file`, THE CodeGen tool SHALL write the file content to the S3 State Bucket under `sessions/{ticket_id}/generated/{file_path}`.
4. WHEN the CodeGen Agent calls `read_file`, THE CodeGen tool SHALL read the file content from the S3 State Bucket under `sessions/{ticket_id}/generated/{file_path}`.
5. WHEN the CodeGen Agent calls `list_generated_files`, THE CodeGen tool SHALL list all S3 objects under the prefix `sessions/{ticket_id}/generated/` and return their relative keys.
6. WHEN the CodeGen Agent calls `create_folder`, THE CodeGen tool SHALL return a success message without creating an S3 object, since S3 does not require explicit folder creation.
7. WHEN the CodeGen Agent calls `list_folder`, THE CodeGen tool SHALL list S3 objects under the specified prefix with a single-level delimiter.

### Requirement 4

**User Story:** As a pipeline operator, I want the graph builder and runner to pass the S3 bucket name instead of a local data directory, so that the entire pipeline uses S3 consistently.

#### Acceptance Criteria

1. WHEN `build_main_graph` is called, THE main graph builder SHALL accept an `s3_bucket` parameter instead of `data_dir` and pass it to all node builders.
2. WHEN `build_planning_subgraph` is called, THE planning subgraph builder SHALL accept an `s3_bucket` parameter and pass it to planner and reviewer node builders.
3. WHEN `run_planner.py` is executed, THE runner SHALL read the bucket name from `S3_STATE_BUCKET` environment variable and pass it to `build_main_graph`.
4. WHEN `agentcore_app.py` is executed, THE AgentCore entrypoint SHALL read the bucket name from `S3_STATE_BUCKET` environment variable and pass it to `build_main_graph`.

### Requirement 5

**User Story:** As a pipeline operator, I want the S3 state URIs stored in graph state, so that downstream consumers can locate artifacts by their S3 paths.

#### Acceptance Criteria

1. WHEN the Planner Agent writes plan.json to S3, THE Planner Agent SHALL store the S3 URI (`s3://{bucket}/sessions/{ticket_id}/plan.json`) in the `plan_uri` state field.
2. WHEN the Planner Agent reads input.json from S3, THE Planner Agent SHALL store the S3 URI in the `input_uri` state field.
3. WHEN the CodeGen Agent completes, THE CodeGen Agent SHALL store the S3 prefix (`s3://{bucket}/sessions/{ticket_id}/generated/`) in the `generated_output_dir` state field.

### Requirement 6

**User Story:** As a developer, I want the integration tests to work with mocked S3 using moto, so that tests run without real AWS credentials.

#### Acceptance Criteria

1. WHEN integration tests run, THE test fixtures SHALL create a mocked S3 bucket using moto and seed it with sample input.json and org_knowledge.json.
2. WHEN integration tests complete, THE test assertions SHALL verify that plan.json and planner message artifacts exist as S3 objects in the mocked bucket.
3. WHEN integration tests verify CodeGen output, THE test assertions SHALL verify that generated Terraform files exist as S3 objects under the expected prefix.

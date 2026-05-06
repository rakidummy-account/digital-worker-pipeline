# Implementation Plan

- [x] 1. Add hypothesis to dev dependencies and create S3 test fixtures











  - [x] 1.1 Add `hypothesis` to `pyproject.toml` dev dependencies


    - Add `"hypothesis>=6.0"` to `[project.optional-dependencies] dev` list
    - _Requirements: 6.1_
  - [x] 1.2 Update `tests/conftest.py` with moto S3 fixtures


    - Add `s3_bucket` fixture that creates a moto-mocked S3 bucket, seeds it with `input.json` and `org_knowledge.json`
    - Add `s3_client` fixture that returns the mocked boto3 S3 client
    - Keep existing `local_data_dir` fixture for backward compatibility during migration
    - _Requirements: 6.1_

- [x] 2. Migrate Planner Agent to S3





  - [x] 2.1 Replace local file helpers with S3 helpers in `src/digital_worker/agents/planner/agent.py`


    - Replace `_local_path_input`, `_local_path_plan`, `_local_path_messages` with `_s3_key_input`, `_s3_key_plan`, `_s3_key_messages`
    - Replace `_load_input_local` with `_load_input_s3(s3_client, bucket, ticket_id)`
    - Replace `_save_plan_local` with `_save_plan_s3(s3_client, bucket, plan)` returning S3 URIs
    - Update `build_planner_node` signature: `data_dir` → `s3_bucket`, create `boto3.client("s3")` in builder
    - Update `build_reviewer_node` signature: `data_dir` → `s3_bucket` (API symmetry)
    - _Requirements: 2.1, 2.2, 2.3, 2.4_
  - [x] 2.2 Write property tests for Planner S3 helpers


    - **Property 2: S3 key structure matches local folder layout**
    - **Validates: Requirements 1.3**
    - **Property 3: Planner input round-trip via S3**
    - **Validates: Requirements 2.1**
    - **Property 4: Planner plan persistence round-trip via S3**
    - **Validates: Requirements 2.2, 2.3**
  - [x] 2.3 Write unit tests for Planner S3 helpers


    - Test `_load_input_s3` reads seeded input.json correctly
    - Test `_load_input_s3` raises `FileNotFoundError` on missing key (edge case from 2.4)
    - Test `_save_plan_s3` writes plan.json and messages to correct S3 keys
    - _Requirements: 2.1, 2.2, 2.3, 2.4_

- [x] 3. Migrate CodeGen tools to S3





  - [x] 3.1 Replace filesystem operations with S3 operations in `src/digital_worker/agents/codegen/tools.py`


    - Update `build_codegen_tools` signature: `data_dir` → `s3_bucket`, create `boto3.client("s3")` in builder
    - `retrieve_org_knowledge`: read from `s3.get_object(Key="org_knowledge.json")`
    - `retrieve_plan_json`: read from `s3.get_object(Key="sessions/{ticket}/plan.json")` or state
    - `write_file`: use `s3.put_object(Key="sessions/{ticket}/generated/{path}")`
    - `read_file`: use `s3.get_object(Key="sessions/{ticket}/generated/{path}")`
    - `list_generated_files`: use `s3.list_objects_v2(Prefix="sessions/{ticket}/generated/")`
    - `create_folder`: return success message without S3 call
    - `list_folder`: use `s3.list_objects_v2(Prefix=..., Delimiter="/")`
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7_
  - [x] 3.2 Write property tests for CodeGen S3 tools


    - **Property 5: CodeGen org_knowledge round-trip via S3**
    - **Validates: Requirements 3.1**
    - **Property 6: CodeGen write_file/read_file round-trip via S3**
    - **Validates: Requirements 3.3, 3.4**
    - **Property 7: CodeGen list_generated_files completeness**
    - **Validates: Requirements 3.5**
    - **Property 8: CodeGen list_folder single-level listing**
    - **Validates: Requirements 3.7**
  - [x] 3.3 Write unit tests for CodeGen S3 tools


    - Test `retrieve_org_knowledge` returns full and filtered content from S3
    - Test `retrieve_plan_json` returns plan from state when available
    - Test `create_folder` is a no-op (no new S3 objects)
    - Test `read_file` returns "File not found" for missing keys
    - _Requirements: 3.1, 3.2, 3.6_

- [x] 4. Migrate CodeGen Agent node to S3







  - [ ] 4.1 Update `src/digital_worker/agents/codegen/agent.py` to use `s3_bucket`
    - Update `build_codegen_node` signature: `data_dir` → `s3_bucket`
    - Pass `s3_bucket` to `build_codegen_tools` instead of `data_dir`
    - Replace local `Path(output_base_dir).rglob("*")` file listing with S3 `list_objects_v2` for `files_created`
    - Update `generated_output_dir` to S3 URI format: `s3://{bucket}/sessions/{ticket}/generated/`
    - _Requirements: 3.3, 5.3_

- [x] 5. Checkpoint - Make sure all tests are passing


  - Ensure all tests pass, ask the user if questions arise.

- [x] 6. Update graph builders and subgraphs


  - [x] 6.1 Update `src/digital_worker/graphs/subgraphs/planning_subgraph.py`


    - Change `build_planning_subgraph` signature: `data_dir` → `s3_bucket`
    - Pass `s3_bucket` to `build_planner_node` and `build_reviewer_node`
    - _Requirements: 4.2_


  - [x] 6.2 Update `src/digital_worker/graphs/main_graph.py`

    - Change `build_main_graph` signature: `data_dir` → `s3_bucket`
    - Pass `s3_bucket` to `build_orchestrator_node`, `build_planning_subgraph`, `build_codegen_node`

    - _Requirements: 4.1_

  - [x] 6.3 Update `src/digital_worker/agents/orchestrator/agent.py`

    - Change `build_orchestrator_node` signature: `data_dir` → `s3_bucket` (API symmetry, not used internally)
    - _Requirements: 4.1_

- [x] 7. Update entrypoints




  - [x] 7.1 Update `run_planner.py` to use S3 bucket

    - Replace `DATA_DIR` with `S3_STATE_BUCKET = os.environ.get("S3_STATE_BUCKET", "stt-digital-worker-state")`
    - Pass `s3_bucket=S3_STATE_BUCKET` to `build_main_graph`
    - Update `initial_state` to use S3 URI for `input_uri`
    - Remove local `input_path.exists()` check (S3 handles missing keys via error)

    - _Requirements: 4.3, 1.1_
  - [x] 7.2 Update `agentcore_app.py` to use S3 bucket

    - Replace `DATA_DIR` with `S3_STATE_BUCKET = os.environ.get("S3_STATE_BUCKET", "stt-digital-worker-state")`
    - Pass `s3_bucket=S3_STATE_BUCKET` to `build_main_graph`
    - Update `initial_state` to use S3 URI for `input_uri`
    - _Requirements: 4.4, 1.1_


  - [x] 7.3 Write property test for S3 bucket name resolution

    - **Property 1: S3 bucket name resolution**
    - **Validates: Requirements 1.1**

- [x] 8. Update Validation Agent to S3



  - [x] 8.1 Update `validation/agent.py` to use S3

    - Change `build_validation_tools` signature: `data_dir` → `s3_bucket`
    - Update `list_tf_files` to use `s3.list_objects_v2` with prefix filtering for `.tf` files
    - Update `read_tf_file` to use `s3.get_object`
    - Update `_apply_tf_patches` to read from S3, apply patches in memory, write back to S3
    - Update `run_validation` signature: `data_dir` → `s3_bucket`
    - _Requirements: 3.3, 3.4_



- [-] 9. Update integration tests for S3


  - [ ] 9.1 Update `tests/integration/test_planning_subgraph.py` to use mocked S3
    - Replace `local_data_dir` fixture usage with `s3_bucket` fixture
    - Update `_initial_state` helper to use S3 URI for `input_uri`
    - Update artifact assertions to verify S3 objects instead of local files
    - _Requirements: 6.2, 6.3_


- [x] 10. S3 URI format property test and final cleanup



  - [x] 10.1 Write property test for S3 URI format consistency

    - **Property 9: S3 URI format consistency in graph state**
    - **Validates: Requirements 5.1, 5.2, 5.3**
  - [x] 10.2 Remove unused local file references


    - Remove any remaining references to `data_dir` in source files
    - Verify no `Path(data_dir)` patterns remain in agent code
    - _Requirements: 1.2_

- [x] 11. Final Checkpoint - Make sure all tests are passing



  - Ensure all tests pass, ask the user if questions arise.

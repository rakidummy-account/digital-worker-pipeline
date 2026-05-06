"""
Validation Agent — LangGraph node builder.

Exports
-------
build_validation_node(llm, s3_bucket) -> Callable
    Returns an async LangGraph node: validation_node(state) -> dict

Architecture
------------
The validation node runs an internal retry loop:
  1. Read generated .tf files from the latest version folder (v{N}/)
  2. Run terraform_init to get errors (currently simulated)
  3. LLM analyzes errors and produces structured patch blocks
  4. Copy v{N}/ to v{N+1}/ in S3
  5. Apply patches to v{N+1}/
  6. Re-validate v{N+1}/
  7. Repeat until all checks pass or max retries exhausted

State keys read:
  jira_ticket_id, codegen_version, generated_output_dir

State keys written:
  validation_output, codegen_version, generated_output_dir,
  files_created, todo_list, messages
"""

from __future__ import annotations

import difflib
import json
import logging
import re
from typing import TYPE_CHECKING, Any, Callable, List, Optional

import boto3
from botocore.exceptions import ClientError
from langchain_core.messages import AIMessage, HumanMessage

from digital_worker.agents.validation.middleware import RetryMiddleware, ToDoMiddleware
from digital_worker.agents.validation.prompts import VALIDATION_SYSTEM_PROMPT
from digital_worker.agents.validation.schema import MAX_VALIDATION_RETRIES, ValidationOutput
from digital_worker.agents.validation.tools import build_validation_tools

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel
    from langchain_core.tools import BaseTool

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Patch parser and applier (adapted from validation/agent.py)
# ---------------------------------------------------------------------------

_PATCH_FIELDS = {
    "file_path", "operation",
    "before", "after", "old", "new", "target", "after_last",
}
_MULTILINE_FIELDS = {"new", "old", "before", "after", "after_last", "target"}


def _closest_matches(needle: str, haystack: List[str], n: int = 3) -> List[str]:
    stripped_needle = needle.strip()
    candidates = difflib.get_close_matches(
        stripped_needle, [line.strip() for line in haystack], n=n, cutoff=0.5,
    )
    result = []
    for c in candidates:
        for line in haystack:
            if line.strip() == c:
                result.append(line)
                break
    return result


def _whitespace_diagnosis(needle: str, haystack: List[str]) -> str:
    stripped = needle.strip()
    if any(line.strip() == stripped for line in haystack):
        return "INDENT MISMATCH"
    if any(line.strip().lower() == stripped.lower() for line in haystack):
        return "CASE MISMATCH"
    partials = [line for line in haystack if stripped[:20] in line]
    if partials:
        return f"PARTIAL MATCH in: {partials[0].rstrip()!r}"
    return "NOT FOUND"


def _parse_tf_patches(response: str) -> List[dict]:
    """Parse structured HCL patch blocks from the agent's final message."""
    logger.info("━━━ PATCH PARSE: scanning agent response (%d chars) ━━━", len(response))

    operations: List[dict] = []
    current: dict = {}
    last_key: str | None = None
    block_idx = 0

    def _flush(blk: dict, idx: int) -> None:
        if "operation" in blk and "file_path" in blk:
            operations.append(blk)
            logger.info("  [BLOCK #%d PARSED] op=%-8s file=%s", idx, blk["operation"].upper(), blk["file_path"])
        elif blk:
            logger.warning("  [BLOCK #%d SKIPPED] incomplete: %s", idx, blk)

    for raw_line in response.splitlines():
        if not raw_line.strip():
            if current:
                block_idx += 1
                _flush(current, block_idx)
                current = {}
            last_key = None
            continue

        if ":" in raw_line:
            key, _, value = raw_line.partition(":")
            key_norm = key.strip().lower().replace(" ", "_")
            if key_norm in _PATCH_FIELDS:
                val = value.removeprefix(" ")
                if key_norm in _MULTILINE_FIELDS and key_norm in current:
                    current[key_norm] += "\n" + val
                else:
                    current[key_norm] = val
                last_key = key_norm
                continue

        if last_key and last_key in _MULTILINE_FIELDS:
            current[last_key] += "\n" + raw_line

    if current:
        block_idx += 1
        _flush(current, block_idx)

    logger.info("━━━ PATCH PARSE: %d block(s) parsed ━━━", len(operations))
    return operations


def _apply_tf_patches(
    patches: List[dict],
    s3_bucket: str,
    generated_prefix: str,
) -> dict[str, list[str]]:
    """Apply HCL patches to .tf files in S3. Returns file → outcomes map."""
    logger.info("━━━ PATCH APPLY: %d patch(es) ━━━", len(patches))

    s3_client = boto3.client("s3")
    file_cache: dict[str, list[str]] = {}
    original_len: dict[str, int] = {}
    results: dict[str, list[str]] = {}

    def _expand_new(raw: str) -> list[str]:
        return ["" if ln.strip() == "(blank)" else ln for ln in (raw.splitlines() or [raw])]

    def _load(rel: str) -> list[str] | None:
        if rel not in file_cache:
            key = f"{generated_prefix}{rel}"
            try:
                response = s3_client.get_object(Bucket=s3_bucket, Key=key)
                content = response["Body"].read().decode("utf-8").splitlines()
                file_cache[rel] = content
                original_len[rel] = len(content)
            except ClientError as exc:
                if exc.response["Error"]["Code"] == "NoSuchKey":
                    return None
                raise
        return file_cache[rel]

    for patch in patches:
        rel = patch.get("file_path", "").strip()
        op = patch.get("operation", "").upper().strip()
        if not rel or not op:
            results.setdefault(rel or "(unknown)", []).append("✗ SKIPPED — missing FILE PATH or OPERATION")
            continue

        lines = _load(rel)
        if lines is None:
            results.setdefault(rel, []).append("✗ SKIPPED — file not found")
            continue

        if op == "REPLACE":
            old = patch.get("old", "")
            new = patch.get("new", "")
            before_ctx = patch.get("before", "NONE")
            if not old or not new:
                results.setdefault(rel, []).append("✗ REPLACE skipped — empty OLD or NEW")
                continue
            new_lines = _expand_new(new)
            matched = False
            for i, line in enumerate(lines):
                if line.rstrip() != old.rstrip():
                    continue
                if before_ctx != "NONE":
                    window_start = max(0, i - 20)
                    if not any(lines[j].rstrip() == before_ctx.rstrip() for j in range(window_start, i)):
                        continue
                lines[i: i + 1] = new_lines
                matched = True
                results.setdefault(rel, []).append(f"✓ REPLACE line {i + 1}")
                break
            if not matched:
                results.setdefault(rel, []).append(f"✗ REPLACE failed — OLD not found: {old.strip()!r}")

        elif op == "INSERT":
            before = patch.get("before", "NONE")
            new = patch.get("new", "")
            after_ctx = patch.get("after", "NONE")
            if not new:
                results.setdefault(rel, []).append("✗ INSERT skipped — empty NEW")
                continue
            new_lines = _expand_new(new)
            matched = False
            for i, line in enumerate(lines):
                if line.rstrip() != before.rstrip():
                    continue
                if after_ctx != "NONE" and i + 1 < len(lines):
                    if lines[i + 1].rstrip() != after_ctx.rstrip():
                        continue
                for j, nl in enumerate(new_lines):
                    lines.insert(i + 1 + j, nl)
                matched = True
                results.setdefault(rel, []).append(f"✓ INSERT after line {i + 1}")
                break
            if not matched:
                results.setdefault(rel, []).append(f"✗ INSERT failed — BEFORE not found: {before.strip()!r}")

        elif op == "APPEND":
            after_last = patch.get("after_last", "NONE")
            new = patch.get("new", "")
            if not new:
                results.setdefault(rel, []).append("✗ APPEND skipped — empty NEW")
                continue
            new_lines = _expand_new(new)
            if after_last in ("NONE", "EOF", ""):
                lines.extend(new_lines)
                results.setdefault(rel, []).append(f"✓ APPEND at EOF ({len(new_lines)} lines)")
            else:
                al_split = [l for l in after_last.splitlines() if l.rstrip()]
                al_last = al_split[-1] if al_split else after_last
                matched = False
                for i in range(len(lines) - 1, -1, -1):
                    if lines[i].rstrip() == al_last.rstrip():
                        for j, nl in enumerate(new_lines):
                            lines.insert(i + 1 + j, nl)
                        matched = True
                        results.setdefault(rel, []).append(f"✓ APPEND after line {i + 1}")
                        break
                if not matched:
                    lines.extend(new_lines)
                    results.setdefault(rel, []).append(f"✗ APPEND fallback to EOF — AFTER_LAST not found")

        elif op == "DELETE":
            target = patch.get("target", "")
            before_ctx = patch.get("before", "NONE")
            if not target:
                results.setdefault(rel, []).append("✗ DELETE skipped — empty TARGET")
                continue
            matched = False
            for i, line in enumerate(lines):
                if line.rstrip() != target.rstrip():
                    continue
                if before_ctx != "NONE":
                    prev = lines[i - 1].rstrip() if i > 0 else ""
                    if prev != before_ctx.rstrip():
                        continue
                lines.pop(i)
                matched = True
                results.setdefault(rel, []).append(f"✓ DELETE line {i + 1}")
                break
            if not matched:
                results.setdefault(rel, []).append(f"✗ DELETE failed — TARGET not found: {target.strip()!r}")
        else:
            results.setdefault(rel, []).append(f"✗ Unknown operation: {op!r}")

    # Write modified files back to S3
    for rel, file_lines in file_cache.items():
        key = f"{generated_prefix}{rel}"
        content = "\n".join(file_lines) + "\n"
        s3_client.put_object(Bucket=s3_bucket, Key=key, Body=content, ContentType="text/plain")
        logger.info("  wrote s3://%s/%s", s3_bucket, key)

    return results


# ---------------------------------------------------------------------------
# S3 copy helper
# ---------------------------------------------------------------------------


def _copy_s3_version(
    s3_client: Any,
    bucket: str,
    ticket_id: str,
    from_version: int,
    to_version: int,
) -> int:
    """Copy all objects from v{from_version}/ to v{to_version}/ in S3.

    Returns the number of objects copied.
    """
    src_prefix = f"sessions/{ticket_id}/generated/v{from_version}/"
    dst_prefix = f"sessions/{ticket_id}/generated/v{to_version}/"

    paginator = s3_client.get_paginator("list_objects_v2")
    pages = paginator.paginate(Bucket=bucket, Prefix=src_prefix)

    count = 0
    for page in pages:
        for obj in page.get("Contents", []):
            src_key = obj["Key"]
            relative = src_key[len(src_prefix):]
            if not relative:
                continue
            dst_key = f"{dst_prefix}{relative}"
            s3_client.copy_object(
                Bucket=bucket,
                CopySource={"Bucket": bucket, "Key": src_key},
                Key=dst_key,
            )
            count += 1

    logger.info(
        "Copied %d objects: s3://%s/...v%d/ → v%d/",
        count, bucket, from_version, to_version,
    )
    return count


# ---------------------------------------------------------------------------
# Validation node builder
# ---------------------------------------------------------------------------


def build_validation_node(
    llm: "BaseChatModel",
    s3_bucket: str,
) -> Callable:
    """
    Build and return the `validation_node` async callable for LangGraph.

    Parameters
    ----------
    llm       : BaseChatModel (e.g. ChatBedrockConverse)
    s3_bucket : Name of the S3 bucket containing generated artifacts.
    """
    s3_client = boto3.client("s3")

    @ToDoMiddleware("validation_node", task_name="Validate and fix Terraform code")
    @RetryMiddleware(max_attempts=2, wait_seconds=2.0)
    async def validation_node(state: dict) -> dict:
        """
        Validation node: runs an internal retry loop that validates generated
        Terraform, applies patches to a new version, and re-validates until
        all checks pass or max retries are exhausted.
        """
        from langgraph.prebuilt import create_react_agent  # noqa: PLC0415

        jira_ticket_id: str = state["jira_ticket_id"]
        current_version: int = state.get("codegen_version", 1) - 1  # latest written version

        logger.info(
            "Validation node | ticket=%s | starting validation from v%d",
            jira_ticket_id, current_version,
        )

        validation_iteration = 0
        final_output: ValidationOutput | None = None

        while validation_iteration <= MAX_VALIDATION_RETRIES:
            version_to_validate = current_version + validation_iteration
            generated_prefix = f"sessions/{jira_ticket_id}/generated/v{version_to_validate}/"
            generated_output_dir = f"s3://{s3_bucket}/{generated_prefix}"

            logger.info(
                "Validation node | ticket=%s | iteration=%d | validating v%d",
                jira_ticket_id, validation_iteration, version_to_validate,
            )

            # Build tools scoped to this version
            tools = build_validation_tools(
                s3_bucket=s3_bucket,
                ticket_id=jira_ticket_id,
                version=version_to_validate,
            )

            # Build the ReAct agent
            agent = create_react_agent(
                model=llm,
                tools=tools,
                prompt=VALIDATION_SYSTEM_PROMPT,
            )

            human_msg = (
                f"Validate the Terraform code generated for ticket {jira_ticket_id}.\n"
                f"The generated files are in: {generated_output_dir}\n\n"
                "Follow the workflow:\n"
                "1. Call terraform_init to get the errors\n"
                "2. Call list_tf_files to see all files\n"
                "3. Call read_tf_file for each file mentioned in the errors\n"
                "4. Output all patch blocks in your final response"
            )

            agent_result = await agent.ainvoke(
                {"messages": [HumanMessage(content=human_msg)]}
            )

            # Extract the final AI message
            final_message = ""
            for msg in reversed(agent_result.get("messages", [])):
                if hasattr(msg, "content") and isinstance(msg.content, str) and msg.content.strip():
                    final_message = msg.content
                    break

            # Parse patches
            patches = _parse_tf_patches(final_message)

            if not patches:
                # No patches means no errors found — validation passed
                logger.info(
                    "Validation node | ticket=%s | v%d | NO patches → validation PASSED",
                    jira_ticket_id, version_to_validate,
                )
                final_output = ValidationOutput(
                    passed=True,
                    error_count=0,
                    errors=[],
                    patches_parsed=0,
                    patches_applied={},
                    ok_count=0,
                    fail_count=0,
                    validation_version=version_to_validate,
                    s3_uri=f"s3://{s3_bucket}/sessions/{jira_ticket_id}/validation_v{version_to_validate}.json",
                    summary="All validation checks passed.",
                )
                break

            # Patches found — errors exist
            error_descriptions = [
                f"{p.get('operation', '?')} on {p.get('file_path', '?')}: {p.get('old', p.get('target', ''))[:80]}"
                for p in patches
            ]

            if validation_iteration >= MAX_VALIDATION_RETRIES:
                # Max retries exhausted — report errors without fixing
                logger.warning(
                    "Validation node | ticket=%s | max retries (%d) exhausted",
                    jira_ticket_id, MAX_VALIDATION_RETRIES,
                )
                final_output = ValidationOutput(
                    passed=False,
                    error_count=len(patches),
                    errors=error_descriptions,
                    patches_parsed=len(patches),
                    patches_applied={},
                    ok_count=0,
                    fail_count=len(patches),
                    validation_version=version_to_validate,
                    s3_uri=f"s3://{s3_bucket}/sessions/{jira_ticket_id}/validation_v{version_to_validate}.json",
                    summary=f"Validation failed after {MAX_VALIDATION_RETRIES} retries. {len(patches)} errors remain.",
                )
                break

            # Copy current version to next version, then apply patches there
            next_version = version_to_validate + 1
            logger.info(
                "Validation node | ticket=%s | %d patches found, copying v%d → v%d and applying",
                jira_ticket_id, len(patches), version_to_validate, next_version,
            )

            _copy_s3_version(s3_client, s3_bucket, jira_ticket_id, version_to_validate, next_version)

            next_prefix = f"sessions/{jira_ticket_id}/generated/v{next_version}/"
            applied = _apply_tf_patches(patches, s3_bucket, next_prefix)

            ok_count = sum(1 for items in applied.values() for i in items if i.startswith("✓"))
            fail_count = sum(1 for items in applied.values() for i in items if i.startswith("✗"))

            logger.info(
                "Validation node | ticket=%s | v%d → v%d | patches: ✓%d ✗%d",
                jira_ticket_id, version_to_validate, next_version, ok_count, fail_count,
            )

            validation_iteration += 1

        # Store validation result JSON to S3
        if final_output and final_output.s3_uri:
            validation_key = f"sessions/{jira_ticket_id}/validation_v{final_output.validation_version}.json"
            s3_client.put_object(
                Bucket=s3_bucket,
                Key=validation_key,
                Body=final_output.model_dump_json(indent=2),
                ContentType="application/json",
            )
            logger.info("Stored validation result: s3://%s/%s", s3_bucket, validation_key)

        # Determine the final version number (latest written)
        final_version = current_version + validation_iteration
        final_prefix = f"sessions/{jira_ticket_id}/generated/v{final_version}/"
        final_output_dir = f"s3://{s3_bucket}/{final_prefix}"

        # Collect files from the final version
        files_created: List[str] = []
        paginator = s3_client.get_paginator("list_objects_v2")
        pages = paginator.paginate(Bucket=s3_bucket, Prefix=final_prefix)
        for page in pages:
            for obj in page.get("Contents", []):
                relative_key = obj["Key"][len(final_prefix):]
                if relative_key:
                    files_created.append(relative_key)
        files_created.sort()

        ai_summary = AIMessage(
            content=(
                f"[Validation] {'PASSED' if final_output.passed else 'FAILED'} "
                f"after {validation_iteration} fix iteration(s). "
                f"Final version: v{final_version}. "
                f"Errors remaining: {final_output.error_count}."
            )
        )

        existing_messages = list(state.get("messages", []) or [])

        return {
            "validation_output": final_output.model_dump(mode="json"),
            "codegen_version": final_version + 1,  # next available version slot
            "files_created": files_created,
            "generated_output_dir": final_output_dir,
            "messages": existing_messages + [ai_summary],
        }

    return validation_node

"""
Terraform Validation Agent — standalone demo agent (outside src/).

Workflow
--------
1. terraform_init  → returns static errors (simulated CLI output)
2. list_tf_files   → shows every .tf file in the generated directory
3. read_tf_file    → reads a specific .tf file so the agent can inspect it
4. Agent reasons about each error, locates the offending lines, and outputs
   structured HCL patches in its final message.
5. The runner parses those patches and writes the fixed files back to disk.

Patch format emitted by the agent
----------------------------------
FILE PATH: terraform/modules/vpc/main.tf
OPERATION: REPLACE
BEFORE: resource "aws_eip" "nat_az1" {
OLD:   vpc = true
NEW:   domain = "vpc"

FILE PATH: terraform/modules/vpc/main.tf
OPERATION: APPEND
AFTER_LAST:   traffic_type = "ALL"
NEW:   log_destination      = aws_cloudwatch_log_group.vpc_flow_log.arn
  log_destination_type = "cloud-watch-logs"

FILE PATH: terraform/modules/vpc/versions.tf
OPERATION: REPLACE
OLD:   required_version = ">=1.5"
NEW:   required_version = ">= 1.5.0"

Usage (CLI)
-----------
    # From repo root, venv activated:
    python -m validation.agent                       # default ticket INFRA-9999
    python -m validation.agent --ticket INFRA-1234

Usage (programmatic)
---------------------
    from langchain_aws import ChatBedrockConverse
    from validation.agent import run_validation

    llm = ChatBedrockConverse(model="us.anthropic.claude-opus-4-6-v1", region_name="us-east-1")
    result = await run_validation(llm, s3_bucket="stt-digital-worker-state", ticket_id="INFRA-9999")
"""

from __future__ import annotations

import argparse
import asyncio
import difflib
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any, List

import boto3
from botocore.exceptions import ClientError
from langchain_core.messages import HumanMessage
from langchain_core.tools import tool

# ── Make src/ importable when run from the repo root ─────────────────────────
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
# ─────────────────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s  |  %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Static terraform init errors (simulated — replace with real CLI call later)
# ─────────────────────────────────────────────────────────────────────────────

_TERRAFORM_INIT_OUTPUT = """\
Initializing the backend...
Initializing provider plugins...
- Checking for available provider plugins...

Terraform initialized successfully.

However, 'terraform validate' and org-standards checks identified the following error:

─────────────────────────────────────────────────────
Error 1 of 1 — Missing provider in aws_route.private_nat
  File: terraform/modules/vpc/main.tf  (resource aws_route.private_nat)

  Every L1 resource MUST have "provider = aws.target_region" as its FIRST argument,
  immediately after the opening brace, followed by a blank line before other attributes.
  The resource "aws_route" "private_nat" block is missing this entirely.

  Use INSERT with BEFORE pointing to the resource header line, and NEW containing:
    Line 1:   provider = aws.target_region
    Line 2:   (blank)       ← this literal token produces the required blank separator line
  Set AFTER to the first attribute currently in the block (for_each = var.private_route_tables).
"""

# ─────────────────────────────────────────────────────────────────────────────
# Patch parser and applier (adapted from SQL patch utility for Terraform HCL)
# ─────────────────────────────────────────────────────────────────────────────

_PATCH_FIELDS = {
    "file_path", "operation",
    "before", "after", "old", "new", "target", "after_last",
}
_MULTILINE_FIELDS = {"new", "old", "before", "after", "after_last", "target"}


def _closest_matches(needle: str, haystack: List[str], n: int = 3) -> List[str]:
    """Return up to n closest matching lines from haystack using difflib.

    Helps diagnose why a patch line wasn't found (whitespace drift, quote style,
    indentation mismatch, etc.).
    """
    stripped_needle = needle.strip()
    candidates = difflib.get_close_matches(
        stripped_needle,
        [l.strip() for l in haystack],
        n=n,
        cutoff=0.5,
    )
    # Map stripped matches back to the original lines (with indentation)
    result = []
    for c in candidates:
        for line in haystack:
            if line.strip() == c:
                result.append(line)
                break
    return result


def _whitespace_diagnosis(needle: str, haystack: List[str]) -> str:
    """Return a short diagnostic string explaining why a line wasn't found."""
    stripped = needle.strip()
    # Check: exists if we ignore all whitespace?
    if any(l.strip() == stripped for l in haystack):
        return "INDENT MISMATCH — line exists but indentation differs"
    # Check: exists case-insensitively?
    if any(l.strip().lower() == stripped.lower() for l in haystack):
        return "CASE MISMATCH — line exists with different capitalisation"
    # Check: partial content match?
    partials = [l for l in haystack if stripped[:20] in l]
    if partials:
        return f"PARTIAL MATCH — first 20 chars found in: {partials[0].rstrip()!r}"
    return "NOT FOUND — content does not appear in file"


def _parse_tf_patches(response: str) -> List[dict]:
    """Parse structured HCL patch blocks from the agent's final message.

    Logs every parsed field and every skipped/incomplete block so the caller
    can diagnose parser issues without re-running the agent.

    Supports multi-line NEW/OLD/AFTER_LAST values — continuation lines (lines
    that do not start with a recognised FIELD: key) are appended to the last
    seen multi-line field.  Blank lines delimit patch blocks.
    """
    logger.info("━━━ PATCH PARSE: scanning agent response (%d chars) ━━━", len(response))

    operations: List[dict] = []
    current: dict = {}
    last_key: str | None = None
    block_idx = 0

    def _flush(blk: dict, idx: int) -> None:
        has_op = "operation" in blk
        has_file = "file_path" in blk
        if has_op and has_file:
            operations.append(blk)
            logger.info(
                "  [BLOCK #%d PARSED] op=%-8s  file=%s  fields=%s",
                idx,
                blk["operation"].upper(),
                blk["file_path"],
                sorted(k for k in blk if k not in ("operation", "file_path")),
            )
            # Log field values for traceability
            for fld in ("old", "before", "after", "after_last", "target"):
                if fld in blk:
                    lines = blk[fld].splitlines()
                    val = lines[0] if lines else ""
                    logger.info("           %-12s → %r", fld.upper(), val)
            if "new" in blk:
                new_lines = blk["new"].splitlines()
                first = new_lines[0] if new_lines else ""
                logger.info(
                    "           NEW         → %r  (%d line(s))",
                    first, len(new_lines),
                )
        else:
            missing = []
            if not has_op:
                missing.append("OPERATION")
            if not has_file:
                missing.append("FILE PATH")
            if blk:
                logger.warning(
                    "  [BLOCK #%d SKIPPED] missing required field(s): %s  partial=%s",
                    idx, missing, blk,
                )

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
                    # Duplicate multiline field key in same block — concatenate.
                    # Handles agent emitting "NEW: (blank)" as a second NEW line
                    # instead of a bare continuation line.
                    current[key_norm] += "\n" + val
                else:
                    current[key_norm] = val
                last_key = key_norm
                continue

        # Continuation line — append to the current multi-line field
        if last_key and last_key in _MULTILINE_FIELDS:
            current[last_key] += "\n" + raw_line
            logger.info("           continuation → %r", raw_line)

    # Flush last block (no trailing blank line)
    if current:
        block_idx += 1
        _flush(current, block_idx)

    logger.info("━━━ PATCH PARSE: %d block(s) parsed, %d skipped ━━━",
                len(operations), block_idx - len(operations))
    return operations


def _apply_tf_patches(patches: List[dict], s3_bucket: str, generated_prefix: str) -> dict[str, list[str]]:
    """Apply HCL patches to the generated .tf files in S3 and write them back.

    Reads files from S3, applies patches in memory, writes back to S3.

    Logs a detailed trace for every patch attempt — success, failure reason,
    closest matches, and whitespace diagnostics — so every outcome is visible
    without re-running.

    Returns
    -------
    dict mapping relative file path → list of outcome descriptions.
    Each description is prefixed with ✓ (applied) or ✗ (failed).
    """
    logger.info("━━━ PATCH APPLY: %d patch(es) to apply ━━━", len(patches))

    s3_client = boto3.client("s3")
    file_cache: dict[str, list[str]] = {}   # rel_path → mutable list of lines
    original_len: dict[str, int] = {}       # lines before any patch
    results: dict[str, list[str]] = {}

    def _expand_new(raw: str) -> list[str]:
        """Split NEW into lines; '(blank)' sentinel becomes an empty string."""
        return ["" if ln.strip() == "(blank)" else ln for ln in (raw.splitlines() or [raw])]

    # ── file loader (from S3) ────────────────────────────────────────────────
    def _load(rel: str) -> list[str] | None:
        key = f"{generated_prefix}{rel}"
        if rel not in file_cache:
            try:
                response = s3_client.get_object(Bucket=s3_bucket, Key=key)
                content = response["Body"].read().decode("utf-8").splitlines()
                file_cache[rel] = content
                original_len[rel] = len(content)
                logger.info("  LOADED %s from S3 (%d lines)", rel, len(content))
            except ClientError as exc:
                if exc.response["Error"]["Code"] == "NoSuchKey":
                    logger.warning("  FILE NOT FOUND in S3: s3://%s/%s", s3_bucket, key)
                    return None
                raise
        return file_cache[rel]

    # ── apply each patch ─────────────────────────────────────────────────────
    for patch_num, patch in enumerate(patches, start=1):
        rel = patch.get("file_path", "").strip()
        op  = patch.get("operation", "").upper().strip()

        logger.info("")
        logger.info("── Patch #%d ──────────────────────────────────────", patch_num)
        logger.info("  FILE : %s", rel or "(missing)")
        logger.info("  OP   : %s", op or "(missing)")

        if not rel or not op:
            logger.warning("  SKIPPED — missing FILE PATH or OPERATION in block")
            results.setdefault(rel or "(unknown)", []).append(
                "✗ SKIPPED — missing FILE PATH or OPERATION"
            )
            continue

        lines = _load(rel)
        if lines is None:
            results.setdefault(rel, []).append("✗ SKIPPED — file not found")
            continue

        # ── REPLACE ──────────────────────────────────────────────────────────
        if op == "REPLACE":
            old        = patch.get("old", "")
            new        = patch.get("new", "")
            before_ctx = patch.get("before", "NONE")

            logger.info("  OLD  : %r", old)
            logger.info("  NEW  : %r", new.splitlines()[0] if new else "")
            if before_ctx != "NONE":
                logger.info("  BEFORE (context): %r", before_ctx)

            if not old or not new:
                logger.warning("  SKIPPED — OLD or NEW is empty")
                results.setdefault(rel, []).append("✗ REPLACE skipped — empty OLD or NEW")
                continue

            new_lines = _expand_new(new)
            matched   = False
            content_hits = 0  # lines where content matched before BEFORE check

            for i, line in enumerate(lines):
                if line.rstrip() != old.rstrip():
                    continue
                content_hits += 1
                logger.info("  content match at line %d: %r", i + 1, line.rstrip())

                if before_ctx != "NONE":
                    bctx = before_ctx.rstrip()
                    window_start = max(0, i - 20)
                    ctx_found = any(lines[j].rstrip() == bctx for j in range(window_start, i))
                    if not ctx_found:
                        logger.info(
                            "    BEFORE context mismatch — %r not found in %d lines above line %d",
                            bctx, i - window_start, i + 1,
                        )
                        continue
                    logger.info("    BEFORE context matched (within %d lines): %r", i - window_start, bctx)

                lines[i : i + 1] = new_lines
                matched = True
                logger.info(
                    "  ✓ REPLACE applied at line %d → %r",
                    i + 1, new_lines[0].rstrip(),
                )
                results.setdefault(rel, []).append(
                    f"✓ REPLACE line {i + 1}: {old.strip()!r} → {new_lines[0].strip()!r}"
                )
                break

            if not matched:
                diag = _whitespace_diagnosis(old, lines)
                close = _closest_matches(old, lines)
                logger.warning(
                    "  ✗ REPLACE FAILED — OLD line not found in %s\n"
                    "    searched  : %r\n"
                    "    diagnosis : %s\n"
                    "    content hits (before BEFORE check): %d\n"
                    "    closest matches in file:",
                    rel, old.rstrip(), diag, content_hits,
                )
                for cm in close:
                    logger.warning("      %r", cm.rstrip())
                if not close:
                    logger.warning("      (no similar lines found)")
                results.setdefault(rel, []).append(
                    f"✗ REPLACE failed — OLD not found: {old.strip()!r}  [{diag}]"
                )

        # ── INSERT ───────────────────────────────────────────────────────────
        elif op == "INSERT":
            before    = patch.get("before", "NONE")
            new       = patch.get("new", "")
            after_ctx = patch.get("after", "NONE")

            logger.info("  BEFORE : %r", before)
            logger.info("  NEW    : %r", new.splitlines()[0] if new else "")
            if after_ctx != "NONE":
                logger.info("  AFTER (context): %r", after_ctx)

            if not new:
                logger.warning("  SKIPPED — NEW is empty")
                results.setdefault(rel, []).append("✗ INSERT skipped — empty NEW")
                continue

            new_lines    = _expand_new(new)
            matched      = False
            content_hits = 0

            for i, line in enumerate(lines):
                if line.rstrip() != before.rstrip():
                    continue
                content_hits += 1
                logger.info("  BEFORE match at line %d: %r", i + 1, line.rstrip())

                if after_ctx != "NONE" and i + 1 < len(lines):
                    nxt = lines[i + 1].rstrip()
                    if nxt != after_ctx.rstrip():
                        logger.info(
                            "    AFTER context mismatch — skipping\n"
                            "      expected : %r\n"
                            "      found    : %r",
                            after_ctx.rstrip(), nxt,
                        )
                        continue
                    logger.info("    AFTER context matched: %r", nxt)

                for j, nl in enumerate(new_lines):
                    lines.insert(i + 1 + j, nl)
                matched = True
                logger.info("  ✓ INSERT applied after line %d", i + 1)
                results.setdefault(rel, []).append(
                    f"✓ INSERT after line {i + 1}: {before.strip()!r}"
                )
                break

            if not matched:
                diag  = _whitespace_diagnosis(before, lines)
                close = _closest_matches(before, lines)
                logger.warning(
                    "  ✗ INSERT FAILED — BEFORE line not found\n"
                    "    searched  : %r\n"
                    "    diagnosis : %s\n"
                    "    content hits: %d",
                    before.rstrip(), diag, content_hits,
                )
                for cm in close:
                    logger.warning("      closest: %r", cm.rstrip())
                results.setdefault(rel, []).append(
                    f"✗ INSERT failed — BEFORE not found: {before.strip()!r}  [{diag}]"
                )

        # ── APPEND ───────────────────────────────────────────────────────────
        elif op == "APPEND":
            after_last = patch.get("after_last", "NONE")
            new        = patch.get("new", "")

            logger.info("  AFTER_LAST : %r", after_last.splitlines()[0] if after_last else "NONE")
            logger.info("  NEW        : %d line(s)", len(new.splitlines()))

            if not new:
                logger.warning("  SKIPPED — NEW is empty")
                results.setdefault(rel, []).append("✗ APPEND skipped — empty NEW")
                continue

            new_lines = _expand_new(new)

            if after_last in ("NONE", "EOF", ""):
                lines.extend(new_lines)
                logger.info("  ✓ APPEND at EOF (%d line(s) added)", len(new_lines))
                results.setdefault(rel, []).append(
                    f"✓ APPEND at EOF ({len(new_lines)} line(s))"
                )
            else:
                # Three-pass matching with detailed per-pass logging
                al_split  = [l for l in after_last.splitlines() if l.rstrip()]
                al_last   = al_split[-1] if al_split else after_last
                alias_m   = re.search(r'=\s*(\w+)\s*$', al_last.rstrip())
                al_suffix = alias_m.group(0).rstrip() if alias_m else None

                logger.info("  Pass 1 — exact match on full AFTER_LAST")
                logger.info("  Pass 2 — last line of anchor: %r", al_last.rstrip())
                logger.info("  Pass 3 — value-suffix match:  %r", al_suffix)

                matched   = False
                pass_used = None

                for i in range(len(lines) - 1, -1, -1):
                    lr = lines[i].rstrip()
                    if lr == after_last.rstrip():
                        pass_used = 1
                    elif lr == al_last.rstrip():
                        pass_used = 2
                    elif al_suffix and lr.endswith(al_suffix):
                        pass_used = 3
                    else:
                        continue

                    for j, nl in enumerate(new_lines):
                        lines.insert(i + 1 + j, nl)
                    matched = True
                    logger.info(
                        "  ✓ APPEND applied after line %d (pass %d matched): %r",
                        i + 1, pass_used, lr,
                    )
                    results.setdefault(rel, []).append(
                        f"✓ APPEND after line {i + 1} (pass {pass_used}): "
                        f"{al_last.strip()!r}  ({len(new_lines)} line(s))"
                    )
                    break

                if not matched:
                    diag  = _whitespace_diagnosis(al_last, lines)
                    close = _closest_matches(al_last, lines)
                    logger.warning(
                        "  ✗ APPEND FAILED — all 3 passes missed AFTER_LAST\n"
                        "    after_last : %r\n"
                        "    al_last    : %r\n"
                        "    al_suffix  : %r\n"
                        "    diagnosis  : %s",
                        after_last.rstrip(), al_last.rstrip(), al_suffix, diag,
                    )
                    for cm in close:
                        logger.warning("      closest: %r", cm.rstrip())
                    # Fallback: append at EOF so content is never silently lost
                    lines.extend(new_lines)
                    logger.warning(
                        "  ↳ FALLBACK: appended %d line(s) at EOF", len(new_lines)
                    )
                    results.setdefault(rel, []).append(
                        f"✗ APPEND fallback to EOF — AFTER_LAST not found: "
                        f"{al_last.strip()!r}  [{diag}]  ({len(new_lines)} line(s) still added)"
                    )

        # ── DELETE ───────────────────────────────────────────────────────────
        elif op == "DELETE":
            target     = patch.get("target", "")
            before_ctx = patch.get("before", "NONE")

            logger.info("  TARGET : %r", target)
            if before_ctx != "NONE":
                logger.info("  BEFORE (context): %r", before_ctx)

            if not target:
                logger.warning("  SKIPPED — TARGET is empty")
                results.setdefault(rel, []).append("✗ DELETE skipped — empty TARGET")
                continue

            matched      = False
            content_hits = 0

            for i, line in enumerate(lines):
                if line.rstrip() != target.rstrip():
                    continue
                content_hits += 1
                logger.info("  content match at line %d: %r", i + 1, line.rstrip())

                if before_ctx != "NONE":
                    prev = lines[i - 1].rstrip() if i > 0 else ""
                    if prev != before_ctx.rstrip():
                        logger.info(
                            "    BEFORE context mismatch — skipping\n"
                            "      expected : %r\n"
                            "      found    : %r",
                            before_ctx.rstrip(), prev,
                        )
                        continue
                    logger.info("    BEFORE context matched: %r", prev)

                lines.pop(i)
                matched = True
                logger.info("  ✓ DELETE applied at line %d: %r", i + 1, target.rstrip())
                results.setdefault(rel, []).append(
                    f"✓ DELETE line {i + 1}: {target.strip()!r}"
                )
                break

            if not matched:
                diag  = _whitespace_diagnosis(target, lines)
                close = _closest_matches(target, lines)
                logger.warning(
                    "  ✗ DELETE FAILED — TARGET line not found\n"
                    "    searched  : %r\n"
                    "    diagnosis : %s\n"
                    "    content hits: %d",
                    target.rstrip(), diag, content_hits,
                )
                for cm in close:
                    logger.warning("      closest: %r", cm.rstrip())
                results.setdefault(rel, []).append(
                    f"✗ DELETE failed — TARGET not found: {target.strip()!r}  [{diag}]"
                )

        else:
            logger.warning("  UNKNOWN OPERATION: %r — skipped", op)
            results.setdefault(rel, []).append(f"✗ Unknown operation: {op!r}")

    # ── Write modified files back to S3 ─────────────────────────────────────
    logger.info("")
    logger.info("━━━ PATCH APPLY: writing modified files to S3 ━━━")
    for rel, lines in file_cache.items():
        key = f"{generated_prefix}{rel}"
        content = "\n".join(lines) + "\n"
        s3_client.put_object(
            Bucket=s3_bucket,
            Key=key,
            Body=content,
            ContentType="text/plain",
        )
        delta = len(lines) - original_len.get(rel, len(lines))
        sign  = f"+{delta}" if delta >= 0 else str(delta)
        logger.info("  wrote s3://%s/%s  (%d lines, %s vs original)", s3_bucket, key, len(lines), sign)

    # ── Summary table ────────────────────────────────────────────────────────
    logger.info("")
    logger.info("━━━ PATCH SUMMARY ━━━")
    total_ok   = sum(1 for items in results.values() for i in items if i.startswith("✓"))
    total_fail = sum(1 for items in results.values() for i in items if i.startswith("✗"))
    logger.info("  Total patches : %d  (✓ applied=%d  ✗ failed=%d)",
                len(patches), total_ok, total_fail)
    for rel, outcomes in results.items():
        logger.info("  %s", rel)
        for o in outcomes:
            status = "OK  " if o.startswith("✓") else "FAIL"
            logger.info("    [%s] %s", status, o)

    return results


# ─────────────────────────────────────────────────────────────────────────────
# System prompt
# ─────────────────────────────────────────────────────────────────────────────

_SYSTEM_PROMPT = """\
You are a Terraform Validation Agent. Your sole responsibility is to diagnose
errors reported by terraform init / terraform validate and produce structured
HCL patch operations that fix every reported error.

═══════════════════════════════════════════════════════════
WORKFLOW  (follow this order exactly)
═══════════════════════════════════════════════════════════

Step 1 — Call terraform_init to get the error report.
Step 2 — Call list_tf_files to see all generated .tf files.
Step 3 — Call read_tf_file for EVERY file mentioned in the errors.
Step 4 — For each error, identify:
          • The file and resource/block that contains the bad code
          • The exact line(s) (copy them verbatim from the file content)
          • Why it is wrong and what the correct HCL should be
Step 5 — Write your final response containing ALL patch blocks.

═══════════════════════════════════════════════════════════
PATCH FORMAT
═══════════════════════════════════════════════════════════

Each patch block fixes one logical change. Separate blocks with a blank line.
A block starts with FILE PATH and ends at the blank line before the next block.

Supported operations:

  REPLACE — swap one line for another
  ─────────────────────────────────────
  FILE PATH: terraform/modules/vpc/main.tf
  OPERATION: REPLACE
  BEFORE: resource "aws_eip" "nat_az1" {     ← optional context for disambiguation
  OLD:   vpc = true                           ← EXACT line from the file (incl. indent)
  NEW:   domain = "vpc"                       ← replacement line (same indentation)

  INSERT — add a new line between two existing lines
  ─────────────────────────────────────────────────
  FILE PATH: terraform/modules/vpc/main.tf
  OPERATION: INSERT
  BEFORE: <exact line before insertion point>
  NEW: <line to insert>
  AFTER: <exact line after insertion point>

  APPEND — add lines after a specific anchor line within a block
  ──────────────────────────────────────────────────────────────
  FILE PATH: terraform/modules/vpc/main.tf
  OPERATION: APPEND
  AFTER_LAST:   traffic_type = "ALL"
  NEW:   log_destination      = aws_cloudwatch_log_group.vpc_flow_log.arn
    log_destination_type = "cloud-watch-logs"

  DELETE — remove one line
  ────────────────────────
  FILE PATH: terraform/modules/vpc/main.tf
  OPERATION: DELETE
  BEFORE: <exact line before the line to delete>
  TARGET: <exact line to delete>

═══════════════════════════════════════════════════════════
ORG-SPECIFIC STANDARDS  (CodeGen always generates to these; validate against them)
═══════════════════════════════════════════════════════════

PROVIDER SOURCE (versions.tf / provider.tf)
  ✗ WRONG : source = "hashicorp/aws"
  ✓ CORRECT: source = "localterraform.com/SSC/aws"

PROVIDER IN EVERY L1 RESOURCE AND DATA SOURCE (main.tf / data.tf)
  Every resource block in L1 MUST start with `provider = aws.target_region`
  as its very first argument, immediately after the opening brace.
  Every data source in L1 MUST also have `provider = aws.target_region`.
  ✗ WRONG : resource block missing `provider = aws.target_region`
  ✓ CORRECT: provider = aws.target_region  ← first line inside every resource/data block

L2 PROVIDER IN RESOURCES AND DATA SOURCES (example/)
  Every L2 resource and data source MUST have `provider = aws.region1`.

TAGS IN L1 MAIN.TF
  Tags local name is `local.tags` — never `local.merged_tags`, `local.core_tags`, or anything else.
  ✗ WRONG : tags = merge(local.merged_tags, { ... })
  ✓ CORRECT: tags = merge(local.tags, { ... })

TAGS IN L2 MAIN.TF
  Module calls and standalone L2 resources use `tags = local.core_tags` — never inline tags.
  ✗ WRONG : tags = { Env = "prod" }
  ✓ CORRECT: tags = local.core_tags

SSM PARAMETER ATTRIBUTE (data.tf)
  ✗ WRONG : data.aws_ssm_parameter.core_tags.value
  ✓ CORRECT: data.aws_ssm_parameter.core_tags.insecure_value

KMS ALIAS ATTRIBUTE (data.tf)
  ✗ WRONG : data.aws_kms_alias.account_kms_key.arn
  ✓ CORRECT: data.aws_kms_alias.account_kms_key.target_key_arn

DATA.TF LOCALS BLOCK (L1) — mandatory, all three entries required:
  locals {
    core_tags   = jsondecode(data.aws_ssm_parameter.core_tags.insecure_value)
    tags        = merge(local.core_tags, var.tags)
    kms_key_arn = var.kms_key_arn == null ? data.aws_kms_alias.account_kms_key.target_key_arn : var.kms_key_arn
  }
  If `kms_key_arn` is missing from the locals block, add it with APPEND.

L1 OUTPUTS (outputs.tf)
  Output values MUST be the full resource object — never an individual attribute.
  ✗ WRONG : value = aws_vpc.this.id
  ✓ CORRECT: value = aws_vpc.this

L2 PROVIDER ROLE ARN (example/provider.tf)
  The AWS account ID MUST use ${var.account} interpolation — never a hardcoded number.
  ✗ WRONG : role_arn = "arn:aws:iam::123456789012:role/tfe-role"
  ✓ CORRECT: role_arn = "arn:aws:iam::${var.account}:role/tfe-role"
  When there are two provider blocks (default + aliased), fix EACH occurrence separately
  and use BEFORE: context to disambiguate them (e.g. BEFORE: provider "aws" { for the first,
  BEFORE:   alias  = "region1" for the second).

═══════════════════════════════════════════════════════════
TERRAFORM-SPECIFIC RULES
═══════════════════════════════════════════════════════════

1. OLD / NEW / BEFORE / AFTER / TARGET / AFTER_LAST must be EXACT copies
   of lines from the file — including every leading space (Terraform uses
   2-space indentation; nested attributes inside a block are at 2 extra spaces).

2. When the same attribute pattern appears in MULTIPLE resource blocks
   (e.g. "vpc = true" in two aws_eip resources), generate ONE patch per
   occurrence and use BEFORE: <resource header line> to disambiguate.

3. NEW content must be valid Terraform HCL. Do not change anything except
   what is required to fix the reported error.

4. If an error says a required argument is missing, use APPEND with
   AFTER_LAST pointing to the last existing attribute inside that resource
   block, then add the missing attribute(s) in NEW.

5. If a resource block is missing `provider = aws.target_region` as its
   first argument, use INSERT. Write the complete patch block EXACTLY as
   shown — `(blank)` is a bare continuation line of NEW (no field prefix)
   that the parser turns into the blank separator CodeGen always emits:

     FILE PATH: terraform/modules/vpc/main.tf
     OPERATION: INSERT
     BEFORE: resource "aws_route" "private_nat" {
     NEW:   provider = aws.target_region
     (blank)
     AFTER:   for_each = var.private_route_tables

   CRITICAL: `(blank)` has NO field prefix — do NOT write `NEW: (blank)`.
   Writing `NEW: (blank)` would replace the provider line, not append to it.
   AFTER should point to the first attribute line currently in the block.

6. After generating all patches, add a short SUMMARY section (plain text,
   not a patch block) listing what each patch fixes and why.

═══════════════════════════════════════════════════════════
SELF-CHECK before finalising output
═══════════════════════════════════════════════════════════

□ Did you call read_tf_file for every file mentioned in the errors?
□ Does each OLD / TARGET line match exactly what is in the file?
□ Have you used BEFORE: context for any line that appears more than once?
□ Is every NEW value valid HCL (correct quotes, = assignments, indentation)?
□ Have you addressed every error from the terraform_init output?
□ Are all patch blocks separated by a blank line?
□ Did you fix org-standard violations (provider source, tags local, SSM attr, KMS attr, outputs)?
"""

# ─────────────────────────────────────────────────────────────────────────────
# Tool factory — closures capture s3_bucket and ticket_id (same pattern as
# build_codegen_tools in src/digital_worker/agents/codegen/tools.py)
# ─────────────────────────────────────────────────────────────────────────────

def build_validation_tools(s3_bucket: str, ticket_id: str) -> List[Any]:
    """Return the three validation tools scoped to this session."""

    s3_client = boto3.client("s3")
    generated_prefix = f"sessions/{ticket_id}/generated/"

    @tool
    def terraform_init(ticket_id_arg: str = ticket_id) -> str:
        """
        Run terraform init on the generated Terraform module.

        Returns the CLI output including any initialisation errors,
        provider installation status, and validation failures.

        Parameters
        ----------
        ticket_id_arg : Jira ticket ID whose generated/ folder to check.
                        Defaults to the current session ticket.
        """
        logger.info("terraform_init | ticket=%s (static errors — real CLI not available)", ticket_id_arg)
        return _TERRAFORM_INIT_OUTPUT

    @tool
    def list_tf_files(subdir: str = "") -> str:
        """
        List all Terraform (.tf) files inside the generated directory.

        Parameters
        ----------
        subdir : Optional subdirectory relative to the generated root to scope
                 the listing (e.g. "terraform/modules/vpc"). Leave empty to list
                 all .tf files recursively.
        """
        prefix = generated_prefix
        if subdir:
            prefix = f"{generated_prefix}{subdir}"
            if not prefix.endswith("/"):
                prefix += "/"

        paginator = s3_client.get_paginator("list_objects_v2")
        pages = paginator.paginate(Bucket=s3_bucket, Prefix=prefix)

        tf_files = []
        for page in pages:
            for obj in page.get("Contents", []):
                relative_key = obj["Key"][len(generated_prefix):]
                if relative_key and relative_key.endswith(".tf"):
                    tf_files.append(relative_key)

        if not tf_files:
            label = subdir or "(all)"
            return f"No .tf files found under {label}"

        tf_files.sort()
        logger.info("list_tf_files | found %d file(s)", len(tf_files))
        return "\n".join(tf_files)

    @tool
    def read_tf_file(relative_path: str) -> str:
        """
        Read the content of a Terraform file from the generated directory.

        Use this to inspect the code before writing patches — you MUST read
        a file before referencing any of its lines in a patch block.

        Parameters
        ----------
        relative_path : Path relative to the generated directory,
                        e.g. "terraform/modules/vpc/main.tf"
        """
        key = f"{generated_prefix}{relative_path}"
        try:
            response = s3_client.get_object(Bucket=s3_bucket, Key=key)
            content = response["Body"].read().decode("utf-8")
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "NoSuchKey":
                return f"File not found: {relative_path}"
            raise

        logger.info("read_tf_file | %s (%d chars)", relative_path, len(content))
        # Return with line numbers so the agent can reference exact lines
        numbered = "\n".join(
            f"{i + 1:4d} | {line}"
            for i, line in enumerate(content.splitlines())
        )
        return f"File: {relative_path}\n{numbered}"

    return [terraform_init, list_tf_files, read_tf_file]


# ─────────────────────────────────────────────────────────────────────────────
# Agent runner
# ─────────────────────────────────────────────────────────────────────────────

async def run_validation(
    llm: Any,
    s3_bucket: str,
    ticket_id: str,
) -> dict:
    """
    Run the Terraform Validation Agent for one ticket.

    Returns
    -------
    {
        "ticket_id":       str,
        "patches_parsed":  int,
        "patches_applied": dict[str, list[str]],   # file → changes
        "agent_summary":   str,                    # final agent message
    }
    """
    from langgraph.prebuilt import create_react_agent  # noqa: PLC0415

    generated_prefix = f"sessions/{ticket_id}/generated/"
    generated_output_dir = f"s3://{s3_bucket}/{generated_prefix}"
    tools = build_validation_tools(s3_bucket=s3_bucket, ticket_id=ticket_id)

    logger.info("Validation agent | ticket=%s | generated_dir=%s", ticket_id, generated_output_dir)

    agent = create_react_agent(
        model=llm,
        tools=tools,
        prompt=_SYSTEM_PROMPT,
    )

    human_msg = (
        f"Validate the Terraform code generated for ticket {ticket_id}.\n"
        f"The generated files are in: {generated_output_dir}\n\n"
        "Follow the workflow:\n"
        "1. Call terraform_init to get the errors\n"
        "2. Call list_tf_files to see all files\n"
        "3. Call read_tf_file for each file mentioned in the errors\n"
        "4. Output all patch blocks in your final response"
    )

    result = await agent.ainvoke({"messages": [HumanMessage(content=human_msg)]})

    # Extract the final AI message (the one containing the patches)
    final_message = ""
    for msg in reversed(result.get("messages", [])):
        if hasattr(msg, "content") and isinstance(msg.content, str) and msg.content.strip():
            final_message = msg.content
            break

    # Parse patches from the agent's response
    patches = _parse_tf_patches(final_message)

    # Apply patches to the files in S3
    applied: dict = {}
    if patches:
        applied = _apply_tf_patches(patches, s3_bucket, generated_prefix)
    else:
        logger.warning(
            "Validation agent | ticket=%s | no patch blocks found in agent response "
            "(check that the agent emitted FILE PATH: / OPERATION: blocks)",
            ticket_id,
        )

    # ── Top-level result log ──────────────────────────────────────────────────
    ok_count   = sum(1 for items in applied.values() for i in items if i.startswith("✓"))
    fail_count = sum(1 for items in applied.values() for i in items if i.startswith("✗"))
    logger.info("")
    logger.info("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
    logger.info("  VALIDATION COMPLETE  ticket=%s", ticket_id)
    logger.info("  Patches parsed  : %d", len(patches))
    logger.info("  Patches applied : ✓ %d  ✗ %d", ok_count, fail_count)
    logger.info("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")

    return {
        "ticket_id":       ticket_id,
        "patches_parsed":  len(patches),
        "patches_applied": applied,
        "ok_count":        ok_count,
        "fail_count":      fail_count,
        "agent_summary":   final_message,
    }


# ─────────────────────────────────────────────────────────────────────────────
# CLI entry point
# ─────────────────────────────────────────────────────────────────────────────

def _separator(char: str = "-", width: int = 70) -> str:
    return char * width


async def _main() -> None:
    parser = argparse.ArgumentParser(description="Terraform Validation Agent")
    parser.add_argument("--ticket", default="INFRA-9999")
    parser.add_argument("--s3-bucket", default=os.environ.get(
        "S3_STATE_BUCKET", "stt-digital-worker-state"
    ))
    parser.add_argument("--model", default=os.environ.get(
        "BEDROCK_INFERENCE_PROFILE_ID", "us.anthropic.claude-opus-4-6-v1"
    ))
    parser.add_argument("--region", default="us-east-1")
    args = parser.parse_args()

    from langchain_aws import ChatBedrockConverse  # noqa: PLC0415

    llm = ChatBedrockConverse(model=args.model, region_name=args.region)

    print(_separator("="))
    print("  Terraform Validation Agent")
    print(f"  Ticket  : {args.ticket}")
    print(f"  Bucket  : {args.s3_bucket}")
    print(f"  Model   : {args.model}")
    print(_separator("="))

    result = await run_validation(llm=llm, s3_bucket=args.s3_bucket, ticket_id=args.ticket)

    print(_separator())
    print(f"\n  Patches parsed  : {result['patches_parsed']}")
    print(f"  Applied OK      : {result['ok_count']}")
    print(f"  Failed          : {result['fail_count']}")
    print(f"\n  Per-file outcomes:")
    if result["patches_applied"]:
        for f, changes in result["patches_applied"].items():
            print(f"\n    {f}")
            for c in changes:
                icon = "  OK" if c.startswith("✓") else "  FAIL"
                print(f"{icon} {c}")
    else:
        print("    (none — no patch blocks found in agent response)")

    print(_separator())
    print("\n  Agent final message:\n")
    print(result["agent_summary"])
    print(_separator("="))


if __name__ == "__main__":
    import sys as _sys
    if hasattr(_sys.stdout, "reconfigure"):
        _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    asyncio.run(_main())

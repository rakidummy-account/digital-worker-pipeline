"""
CodeGen Agent tools — S3-backed tools for Terraform file generation.

Tools
-----
retrieve_org_knowledge  : read org_knowledge.json from S3 bucket root
retrieve_plan_json      : read plan.json from the session prefix in S3
create_folder           : no-op (S3 does not require explicit folder creation)
write_file              : write a file to S3 under the generated output prefix
list_generated_files    : list all S3 objects under the generated output prefix
read_file               : read a file from S3 under the generated output prefix
list_folder             : list immediate children under an S3 prefix

Usage
-----
    from digital_worker.agents.codegen.tools import build_codegen_tools

    tools = build_codegen_tools(s3_bucket="my-bucket", ticket_id="INFRA-9999")

S3 Keys
-------
All tool operations are scoped to:
  org_knowledge.json                                        ← bucket root (read-only)
  sessions/{ticket_id}/plan.json                            ← input plan (read-only)
  sessions/{ticket_id}/generated/v{version}/{file_path}     ← Terraform output (versioned)
"""

from __future__ import annotations

import json
import logging
from typing import List, Optional

import boto3
from botocore.exceptions import ClientError
from langchain_core.tools import tool

logger = logging.getLogger(__name__)


def build_codegen_tools(s3_bucket: str, ticket_id: str, version: int = 0, plan: Optional[dict] = None) -> List:
    """
    Build and return the list of LangChain tool instances for the CodeGen agent.

    Parameters
    ----------
    s3_bucket : Name of the S3 bucket containing all artifacts.
    ticket_id : Jira ticket ID (e.g. "INFRA-9999")
    version   : CodeGen version number. Each version writes to a separate
                S3 prefix: sessions/{ticket_id}/generated/v{version}/
    plan      : Plan dict from graph state. When provided, retrieve_plan_json
                returns it directly instead of reading from S3.

    Returns
    -------
    List of LangChain BaseTool instances scoped to the session S3 keys.
    """
    s3_client = boto3.client("s3")
    generated_prefix = f"sessions/{ticket_id}/generated/v{version}/"

    # ----------------------------------------------------------------
    # 1. Org knowledge retrieval (from S3 bucket root)
    # ----------------------------------------------------------------

    @tool
    def retrieve_org_knowledge(keys: Optional[str] = None) -> str:
        """Retrieve organization-level infrastructure info from the knowledge base.
        If keys are provided (comma-separated), return only those sections.
        If no keys, return everything.

        Args:
            keys: Optional comma-separated list of keys like "organization,naming_convention"
        """
        try:
            response = s3_client.get_object(Bucket=s3_bucket, Key="org_knowledge.json")
            data = json.loads(response["Body"].read())
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "NoSuchKey":
                logger.warning("retrieve_org_knowledge | file not found in s3://%s/org_knowledge.json", s3_bucket)
                return "Org knowledge file not found."
            raise

        if keys is None:
            logger.info("retrieve_org_knowledge | returning full org knowledge")
            return json.dumps(data, indent=2)

        key_list = [k.strip() for k in keys.split(",")]
        result = {}
        for key in key_list:
            if key in data:
                result[key] = data[key]
            else:
                for top_key, top_val in data.items():
                    if isinstance(top_val, dict) and key in top_val:
                        result[key] = top_val[key]

        if result:
            logger.info("retrieve_org_knowledge | keys=%s | found=%d", keys, len(result))
            return json.dumps(result, indent=2)

        logger.warning("retrieve_org_knowledge | keys=%s | no matching data found", keys)
        return f"No data found for keys: {keys}"

    # ----------------------------------------------------------------
    # 2. Plan retrieval
    # ----------------------------------------------------------------

    @tool
    def retrieve_plan_json() -> str:
        """Retrieve the full infrastructure plan.
        The plan contains: title, jira_ticket_id, planner_notes, and a list of steps.
        Each step has: id, name, resource_type, description, dependencies, terraform_hint.
        Call this first to understand what resources to create and how they depend on each other.
        """
        if plan is not None:
            logger.info("retrieve_plan_json | serving plan from state | steps=%d", len(plan.get("steps", [])))
            return json.dumps(plan, indent=2)

        plan_key = f"sessions/{ticket_id}/plan.json"
        try:
            response = s3_client.get_object(Bucket=s3_bucket, Key=plan_key)
            data = json.loads(response["Body"].read())
            logger.info("retrieve_plan_json | serving plan from S3: s3://%s/%s", s3_bucket, plan_key)
            return json.dumps(data, indent=2)
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "NoSuchKey":
                logger.warning("retrieve_plan_json | plan.json not found: s3://%s/%s", s3_bucket, plan_key)
                return "plan.json not found."
            raise

    # ----------------------------------------------------------------
    # 3. Folder creation (no-op for S3)
    # ----------------------------------------------------------------

    @tool
    def create_folder(folder_path: str) -> str:
        """Create a folder inside the generated output directory.
        The folder_path is relative to the output base (e.g. "terraform/modules/vpc").
        S3 does not require explicit folder creation, so this is a no-op.

        Args:
            folder_path: Relative path of the folder to create
        """
        logger.info("create_folder | no-op for S3: %s", folder_path)
        return f"Folder created: {folder_path}"

    # ----------------------------------------------------------------
    # 4. File writing
    # ----------------------------------------------------------------

    @tool
    def write_file(file_path: str, content: str) -> str:
        """Write content to a file inside the generated output directory.
        The file_path is relative to the output base (e.g. "terraform/modules/vpc/main.tf").

        Args:
            file_path: Relative path of the file to write
            content:   Full content to write to the file
        """
        key = f"{generated_prefix}{file_path}"
        s3_client.put_object(
            Bucket=s3_bucket,
            Key=key,
            Body=content,
            ContentType="text/plain",
        )
        logger.info("Wrote file to S3: s3://%s/%s (%d chars)", s3_bucket, key, len(content))
        return f"File written: {file_path} ({len(content)} characters)"

    # ----------------------------------------------------------------
    # 5. List all generated files
    # ----------------------------------------------------------------

    @tool
    def list_generated_files() -> str:
        """List all files that have been generated in the output directory.
        Returns a sorted list of relative file paths.
        Call this at the end to verify all expected files were created.
        """
        paginator = s3_client.get_paginator("list_objects_v2")
        pages = paginator.paginate(Bucket=s3_bucket, Prefix=generated_prefix)

        files = []
        for page in pages:
            for obj in page.get("Contents", []):
                relative_key = obj["Key"][len(generated_prefix):]
                if relative_key:
                    files.append(relative_key)

        if not files:
            logger.info("list_generated_files | no files found under %s", generated_prefix)
            return "No files generated yet."

        files.sort()
        logger.info("list_generated_files | found %d file(s)", len(files))
        return "\n".join(files)

    # ----------------------------------------------------------------
    # 6. Read a specific generated file
    # ----------------------------------------------------------------

    @tool
    def read_file(file_path: str) -> str:
        """Read the content of a file in the generated output directory.
        Use this to verify file contents after writing, or to read L1 outputs.tf
        before writing L2 main.tf.

        Args:
            file_path: Relative path of the file to read
        """
        key = f"{generated_prefix}{file_path}"
        try:
            response = s3_client.get_object(Bucket=s3_bucket, Key=key)
            content = response["Body"].read().decode("utf-8")
            logger.info("Read file from S3: s3://%s/%s (%d chars)", s3_bucket, key, len(content))
            return content
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "NoSuchKey":
                return f"File not found: {file_path}"
            raise

    # ----------------------------------------------------------------
    # 7. List a specific folder
    # ----------------------------------------------------------------

    @tool
    def list_folder(folder_path: str = "") -> str:
        """List the immediate contents of a folder in the generated output directory.
        The folder_path is relative to the output base; use "" for the root.

        Args:
            folder_path: Relative path of the folder to list (default: root)
        """
        if folder_path:
            prefix = f"{generated_prefix}{folder_path}"
            if not prefix.endswith("/"):
                prefix += "/"
        else:
            prefix = generated_prefix

        response = s3_client.list_objects_v2(
            Bucket=s3_bucket,
            Prefix=prefix,
            Delimiter="/",
        )

        entries = []

        # Common prefixes are "sub-folders"
        for cp in response.get("CommonPrefixes", []):
            # Extract the immediate child name from the prefix
            child = cp["Prefix"][len(prefix):].rstrip("/")
            if child:
                entries.append(child)

        # Contents are files at this level
        for obj in response.get("Contents", []):
            child = obj["Key"][len(prefix):]
            if child and "/" not in child:
                entries.append(child)

        if not entries:
            label = folder_path or "(root)"
            logger.info("list_folder | folder is empty: %s", label)
            return f"Folder is empty: {label}"

        entries.sort()
        label = folder_path or "(root)"
        logger.info("list_folder | folder=%s | entries=%d", label, len(entries))
        return "\n".join(entries)

    return [
        retrieve_org_knowledge,
        retrieve_plan_json,
        create_folder,
        write_file,
        list_generated_files,
        read_file,
        list_folder,
    ]

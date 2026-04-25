"""
CodeGen Agent tools — filesystem tools for Terraform file generation.

Tools
-----
retrieve_org_knowledge  : read org_knowledge.json from data directory
retrieve_plan_json      : read plan.json from the session directory
create_folder           : create a folder under the generated output directory
write_file              : write a file under the generated output directory
list_generated_files    : list all files in the generated output directory
read_file               : read a file from the generated output directory
list_folder             : list contents of a specific folder

Usage
-----
    from digital_worker.agents.codegen.tools import build_codegen_tools

    tools = build_codegen_tools(data_dir="data", ticket_id="INFRA-9999")

Paths
-----
All tool operations are scoped to:
  data_dir/sessions/{ticket_id}/generated/    ← Terraform output root
  data_dir/sessions/{ticket_id}/plan.json     ← input plan (read-only)
  data_dir/org_knowledge.json                 ← org knowledge (read-only)
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import List, Optional

from langchain_core.tools import tool

logger = logging.getLogger(__name__)


def build_codegen_tools(data_dir: str, ticket_id: str, plan: Optional[dict] = None) -> List:
    """
    Build and return the list of LangChain tool instances for the CodeGen agent.

    Parameters
    ----------
    data_dir  : Root data directory (e.g. "data")
    ticket_id : Jira ticket ID (e.g. "INFRA-9999")
    plan      : Plan dict from graph state. When provided, retrieve_plan_json
                returns it directly instead of reading from disk.

    Returns
    -------
    List of LangChain BaseTool instances scoped to the session paths.
    """
    org_knowledge_path = str(Path(data_dir) / "org_knowledge.json")
    plan_json_path = str(Path(data_dir) / "sessions" / ticket_id / "plan.json")
    output_base_dir = str(Path(data_dir) / "sessions" / ticket_id / "generated")

    # ----------------------------------------------------------------
    # 1. Org knowledge retrieval
    # ----------------------------------------------------------------

    @tool
    def retrieve_org_knowledge(keys: Optional[str] = None) -> str:
        """Retrieve organization-level infrastructure info from the knowledge base.
        If keys are provided (comma-separated), return only those sections.
        If no keys, return everything.

        Args:
            keys: Optional comma-separated list of keys like "organization,naming_convention"
        """
        if not os.path.exists(org_knowledge_path):
            logger.warning("retrieve_org_knowledge | file not found: %s", org_knowledge_path)
            return "Org knowledge file not found."

        with open(org_knowledge_path, "r", encoding="utf-8") as f:
            data = json.load(f)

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

        if not os.path.exists(plan_json_path):
            logger.warning("retrieve_plan_json | plan.json not found: %s", plan_json_path)
            return "plan.json not found."

        with open(plan_json_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        logger.info("retrieve_plan_json | serving plan from disk: %s", plan_json_path)
        return json.dumps(data, indent=2)

    # ----------------------------------------------------------------
    # 3. Folder creation
    # ----------------------------------------------------------------

    @tool
    def create_folder(folder_path: str) -> str:
        """Create a folder inside the generated output directory.
        The folder_path is relative to the output base (e.g. "terraform/modules/vpc").

        Args:
            folder_path: Relative path of the folder to create
        """
        full_path = Path(output_base_dir) / folder_path
        full_path.mkdir(parents=True, exist_ok=True)
        logger.info("Created folder: %s", full_path)
        return f"Folder created: {folder_path}"

    # ----------------------------------------------------------------
    # 4. File writing
    # ----------------------------------------------------------------

    @tool
    def write_file(file_path: str, content: str) -> str:
        """Write content to a file inside the generated output directory.
        The file_path is relative to the output base (e.g. "terraform/modules/vpc/main.tf").
        Creates parent directories automatically.

        Args:
            file_path: Relative path of the file to write
            content:   Full content to write to the file
        """
        full_path = Path(output_base_dir) / file_path
        full_path.parent.mkdir(parents=True, exist_ok=True)
        full_path.write_text(content, encoding="utf-8")
        logger.info("Wrote file: %s (%d chars)", full_path, len(content))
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
        base = Path(output_base_dir)
        if not base.exists():
            return "Output directory does not exist yet. No files generated."

        files = sorted(
            str(p.relative_to(base)) for p in base.rglob("*") if p.is_file()
        )
        if not files:
            logger.info("list_generated_files | output directory is empty")
            return "No files generated yet."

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
        full_path = Path(output_base_dir) / file_path
        if not full_path.exists():
            return f"File not found: {file_path}"

        content = full_path.read_text(encoding="utf-8")
        logger.info("Read file: %s (%d chars)", full_path, len(content))
        return content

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
        full_path = Path(output_base_dir) / folder_path if folder_path else Path(output_base_dir)
        if not full_path.exists():
            return f"Folder not found: {folder_path or '(root)'}"

        entries = sorted(p.name for p in full_path.iterdir())
        if not entries:
            logger.info("list_folder | folder is empty: %s", folder_path or "(root)")
            return f"Folder is empty: {folder_path or '(root)'}"

        logger.info("list_folder | folder=%s | entries=%d", folder_path or "(root)", len(entries))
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

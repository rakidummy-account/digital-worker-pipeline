"""
Unit tests for CodeGen tools.

Tests cover:
- retrieve_org_knowledge returns full and filtered content from local file
- retrieve_plan_json returns plan from state when available
- create_folder is a no-op (no new S3 objects)
- read_file returns "File not found" for missing keys

Requirements: 3.1, 3.2, 3.6
"""

from __future__ import annotations

import json

import pytest

from digital_worker.agents.codegen.tools import build_codegen_tools
from tests.conftest import SAMPLE_ORG_KNOWLEDGE, TEST_S3_BUCKET, TEST_TICKET_ID


class TestRetrieveOrgKnowledge:
    """Tests for retrieve_org_knowledge tool (reads from local)."""

    def test_returns_full_content(self, s3_client, s3_bucket, local_data_dir):
        tools = build_codegen_tools(s3_bucket=s3_bucket, ticket_id=TEST_TICKET_ID, data_dir=local_data_dir)
        result = json.loads(tools[0].invoke({"keys": None}))
        assert result == SAMPLE_ORG_KNOWLEDGE

    def test_returns_filtered_content(self, s3_client, s3_bucket, local_data_dir):
        tools = build_codegen_tools(s3_bucket=s3_bucket, ticket_id=TEST_TICKET_ID, data_dir=local_data_dir)
        result = json.loads(tools[0].invoke({"keys": "organization"}))
        assert "organization" in result
        assert "naming_convention" not in result

    def test_returns_nested_key(self, s3_client, s3_bucket, local_data_dir):
        tools = build_codegen_tools(s3_bucket=s3_bucket, ticket_id=TEST_TICKET_ID, data_dir=local_data_dir)
        result = json.loads(tools[0].invoke({"keys": "name"}))
        assert "name" in result
        assert result["name"] == "acme-corp"


class TestRetrievePlanJson:
    """Tests for retrieve_plan_json tool."""

    def test_returns_plan_from_state(self, s3_client, s3_bucket):
        sample_plan = {"jira_ticket_id": TEST_TICKET_ID, "title": "Test Plan", "steps": [{"id": "step_01", "name": "Create VPC"}]}
        tools = build_codegen_tools(s3_bucket=s3_bucket, ticket_id=TEST_TICKET_ID, plan=sample_plan)
        result = json.loads(tools[1].invoke({}))
        assert result == sample_plan

    def test_returns_not_found_when_missing(self, s3_client, s3_bucket):
        tools = build_codegen_tools(s3_bucket=s3_bucket, ticket_id=TEST_TICKET_ID)
        assert tools[1].invoke({}) == "plan.json not found."


class TestCreateFolder:
    def test_is_noop(self, s3_client, s3_bucket):
        tools = build_codegen_tools(s3_bucket=s3_bucket, ticket_id=TEST_TICKET_ID)
        before_count = s3_client.list_objects_v2(Bucket=s3_bucket).get("KeyCount", 0)
        result = tools[2].invoke({"folder_path": "terraform/modules/vpc"})
        after_count = s3_client.list_objects_v2(Bucket=s3_bucket).get("KeyCount", 0)
        assert "Folder created" in result
        assert after_count == before_count


class TestReadFile:
    def test_returns_not_found_for_missing_key(self, s3_client, s3_bucket):
        tools = build_codegen_tools(s3_bucket=s3_bucket, ticket_id=TEST_TICKET_ID)
        assert tools[5].invoke({"file_path": "nonexistent/file.tf"}) == "File not found: nonexistent/file.tf"

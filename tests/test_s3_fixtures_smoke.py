"""Smoke tests to verify moto S3 fixtures are wired correctly."""

import json

import pytest

from tests.conftest import SAMPLE_INPUT, SAMPLE_ORG_KNOWLEDGE, TEST_S3_BUCKET, TEST_TICKET_ID


def test_s3_bucket_exists(s3_client, s3_bucket):
    """The s3_bucket fixture creates the bucket."""
    resp = s3_client.list_buckets()
    names = [b["Name"] for b in resp["Buckets"]]
    assert TEST_S3_BUCKET in names


def test_s3_bucket_seeded_org_knowledge(s3_client, s3_bucket):
    """org_knowledge.json is seeded at the bucket root."""
    obj = s3_client.get_object(Bucket=s3_bucket, Key="org_knowledge.json")
    body = json.loads(obj["Body"].read())
    assert body == SAMPLE_ORG_KNOWLEDGE


def test_s3_bucket_seeded_input(s3_client, s3_bucket):
    """Session input.json is seeded under sessions/{ticket_id}/."""
    key = f"sessions/{TEST_TICKET_ID}/input.json"
    obj = s3_client.get_object(Bucket=s3_bucket, Key=key)
    body = json.loads(obj["Body"].read())
    assert body == SAMPLE_INPUT


def test_local_data_dir_still_works(local_data_dir):
    """Backward-compat: local_data_dir fixture still creates local files."""
    from pathlib import Path

    p = Path(local_data_dir) / "sessions" / TEST_TICKET_ID / "input.json"
    assert p.exists()
    body = json.loads(p.read_text())
    assert body["jira_ticket_id"] == TEST_TICKET_ID

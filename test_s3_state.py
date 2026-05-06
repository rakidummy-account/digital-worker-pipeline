"""
Comprehensive S3 state management test.

Validates every capability needed before wiring S3 into the real agents:

  Step 1  — Create bucket + block public access
  Step 2  — Enable versioning
  Step 3  — Enable KMS encryption (falls back to SSE-S3 if key not found)
  Step 4  — Apply lifecycle rule (archive old sessions)
  Step 5  — Write all objects (org_knowledge.json + full session tree)
  Step 6  — Read objects back and verify content
  Step 7  — List objects by ticket prefix (paginated)
  Step 8  — Overwrite an object and verify versioning keeps both copies
  Step 9  — NoSuchKey error handling (agents must detect missing files)
  Step 10 — Cleanup (delete all object versions + delete bucket)

Object coverage matches every path each agent reads/writes:

  Planner  reads : sessions/{ticket}/input.json
  Planner  writes: sessions/{ticket}/plan.json
                   sessions/{ticket}/messages/planner_v{n}.json
  CodeGen  reads : org_knowledge.json                    ← ROOT level (not under sessions/)
                   sessions/{ticket}/plan.json
  CodeGen  writes: sessions/{ticket}/generated/terraform/modules/vpc/*.tf  (5 L1 files)
                   sessions/{ticket}/generated/terraform/modules/vpc/example/*  (6 L2 files)
  Validation r/w : same generated/ tree (reads then patches)

Usage
-----
    python test_s3_state.py
    python test_s3_state.py --region us-west-2
    python test_s3_state.py --kms-key alias/aft/account_kms_cmk
    python test_s3_state.py --keep       # skip cleanup
    python test_s3_state.py --bucket my-state-bucket-123
"""

import argparse
import json
import sys
import uuid
from datetime import datetime, timezone

# Windows cp1252 console cannot encode non-ASCII symbols — force UTF-8
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import boto3
from botocore.exceptions import ClientError

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

PASS = "[OK  ]"
FAIL = "[FAIL]"
SKIP = "[SKIP]"
INFO = "[INFO]"


def _sep(char="-", width=60):
    print(char * width)


def _header(title):
    _sep("=")
    print(f"  {title}")
    _sep("=")


def _step(n, title):
    print(f"\n[Step {n}] {title}")
    _sep()


def _ok(msg):
    print(f"  {PASS} {msg}")


def _fail(msg):
    print(f"  {FAIL} {msg}")


def _info(msg):
    print(f"  {INFO} {msg}")


def _skip(msg):
    print(f"  {SKIP} {msg}")


# ---------------------------------------------------------------------------
# Object definitions — mirrors every real agent path
# ---------------------------------------------------------------------------

TICKET_ID = "INFRA-TEST-001"
_TF_BASE = f"sessions/{TICKET_ID}/generated/terraform/modules/vpc"

# org_knowledge.json sits at the ROOT of the bucket (not under sessions/).
# CodeGen reads this via: s3.get_object(Key="org_knowledge.json")
ORG_KNOWLEDGE_KEY = "org_knowledge.json"
ORG_KNOWLEDGE_BODY = {
    "organization": "test-org",
    "aws_account_id": "123456789012",
    "default_region": "us-east-1",
    "naming_convention": {"prefix": "stt", "separator": "-"},
    "tags": {"Environment": "test", "ManagedBy": "planner-stt"},
}

# All objects that live under sessions/{ticket}/ — written by Planner + CodeGen,
# read/patched by Validation.
SESSION_OBJECTS: dict[str, object] = {
    # ── Planner outputs ──────────────────────────────────────────────────────
    f"sessions/{TICKET_ID}/input.json": {
        "jira_ticket_id": TICKET_ID,
        "title": "Provision VPC with Public and Private Subnets",
        "requested_by": "test-user",
        "created_at": datetime.now(timezone.utc).isoformat(),
    },
    f"sessions/{TICKET_ID}/plan.json": {
        "jira_ticket_id": TICKET_ID,
        "title": "Provision VPC with Public and Private Subnets",
        "planner_notes": "Standard VPC with NAT gateway",
        "steps": [
            {"id": 1, "name": "VPC", "resource_type": "aws_vpc"},
            {"id": 2, "name": "Public Subnets", "resource_type": "aws_subnet"},
        ],
    },
    f"sessions/{TICKET_ID}/messages/planner_v0.json": {
        "role": "assistant",
        "content": "Plan generated successfully.",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    },
    # ── CodeGen outputs — L1 module files (5) ────────────────────────────────
    f"{_TF_BASE}/versions.tf": (
        'terraform {\n'
        '  required_version = ">= 1.3"\n'
        '  required_providers {\n'
        '    aws = { source = "hashicorp/aws", version = ">= 5.0" }\n'
        '  }\n'
        '}\n'
    ),
    f"{_TF_BASE}/variables.tf": (
        'variable "vpc_cidr_block" {\n'
        '  type        = string\n'
        '  description = "CIDR block for the VPC"\n'
        '}\n'
        'variable "name_prefix" {\n'
        '  type = string\n'
        '}\n'
    ),
    f"{_TF_BASE}/data.tf": (
        '# Fetch available AZs in the target region\n'
        'data "aws_availability_zones" "available" {\n'
        '  state = "available"\n'
        '}\n'
    ),
    f"{_TF_BASE}/main.tf": (
        'resource "aws_vpc" "this" {\n'
        '  provider   = aws.target_region\n'
        '  cidr_block = var.vpc_cidr_block\n'
        '  tags = { Name = var.name_prefix }\n'
        '}\n'
    ),
    f"{_TF_BASE}/outputs.tf": (
        'output "vpc_id" {\n'
        '  description = "ID of the VPC"\n'
        '  value       = aws_vpc.this.id\n'
        '}\n'
    ),
    # ── CodeGen outputs — L2 example files (6) ───────────────────────────────
    f"{_TF_BASE}/example/provider.tf": (
        'provider "aws" {\n'
        '  alias  = "target_region"\n'
        '  region = var.aws_region\n'
        '}\n'
    ),
    f"{_TF_BASE}/example/variables.tf": (
        'variable "aws_region" {\n'
        '  type    = string\n'
        '  default = "us-east-1"\n'
        '}\n'
        'variable "vpc_cidr_block" {\n'
        '  type    = string\n'
        '}\n'
    ),
    f"{_TF_BASE}/example/data.tf": (
        '# Example-level data sources (none required for basic VPC)\n'
    ),
    f"{_TF_BASE}/example/main.tf": (
        'module "vpc" {\n'
        '  source         = "../"\n'
        '  vpc_cidr_block = var.vpc_cidr_block\n'
        '  name_prefix    = "stt-example"\n'
        '  providers      = { aws.target_region = aws.target_region }\n'
        '}\n'
    ),
    f"{_TF_BASE}/example/terraform.tfvars": (
        'aws_region    = "us-east-1"\n'
        'vpc_cidr_block = "10.0.0.0/16"\n'
    ),
    f"{_TF_BASE}/example/outputs.tf": (
        'output "vpc_id" {\n'
        '  value = module.vpc.vpc_id\n'
        '}\n'
    ),
}

# Combined for steps that write/read everything
ALL_OBJECTS: dict[str, object] = {ORG_KNOWLEDGE_KEY: ORG_KNOWLEDGE_BODY, **SESSION_OBJECTS}


# ---------------------------------------------------------------------------
# Step 1 — Create bucket
# ---------------------------------------------------------------------------

def step_create_bucket(s3, bucket_name, region):
    try:
        if region == "us-east-1":
            s3.create_bucket(Bucket=bucket_name)
        else:
            s3.create_bucket(
                Bucket=bucket_name,
                CreateBucketConfiguration={"LocationConstraint": region},
            )
        s3.put_public_access_block(
            Bucket=bucket_name,
            PublicAccessBlockConfiguration={
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": True,
                "RestrictPublicBuckets": True,
            },
        )
        _ok(f"Bucket created: {bucket_name}  (region={region})")
        _ok("Public access blocked")
        return True
    except ClientError as e:
        _fail(f"create_bucket: {e.response['Error']['Code']} - {e.response['Error']['Message']}")
        return False


# ---------------------------------------------------------------------------
# Step 2 — Enable versioning
# ---------------------------------------------------------------------------

def step_enable_versioning(s3, bucket_name):
    try:
        s3.put_bucket_versioning(
            Bucket=bucket_name,
            VersioningConfiguration={"Status": "Enabled"},
        )
        resp = s3.get_bucket_versioning(Bucket=bucket_name)
        status = resp.get("Status", "Not set")
        _ok(f"Versioning status: {status}")
        return True
    except ClientError as e:
        _fail(f"put_bucket_versioning: {e.response['Error']['Code']} - {e.response['Error']['Message']}")
        return False


# ---------------------------------------------------------------------------
# Step 3 — Enable KMS encryption (fall back to SSE-S3 if key not found)
# ---------------------------------------------------------------------------

def step_enable_encryption(s3, bucket_name, kms_key_alias, region):
    kms_key_id = None

    if kms_key_alias:
        try:
            kms = boto3.client("kms", region_name=region)
            resp = kms.describe_key(KeyId=kms_key_alias)
            kms_key_id = resp["KeyMetadata"]["Arn"]
            _info(f"KMS key resolved: {kms_key_id[:50]}...")
        except ClientError as e:
            _skip(f"KMS key '{kms_key_alias}' not found ({e.response['Error']['Code']}) - falling back to SSE-S3")

    try:
        if kms_key_id:
            rule = {
                "ApplyServerSideEncryptionByDefault": {
                    "SSEAlgorithm": "aws:kms",
                    "KMSMasterKeyID": kms_key_id,
                },
                "BucketKeyEnabled": True,
            }
            s3.put_bucket_encryption(
                Bucket=bucket_name,
                ServerSideEncryptionConfiguration={"Rules": [rule]},
            )
            _ok("Encryption: SSE-KMS with org KMS key")
        else:
            rule = {
                "ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"},
            }
            s3.put_bucket_encryption(
                Bucket=bucket_name,
                ServerSideEncryptionConfiguration={"Rules": [rule]},
            )
            _ok("Encryption: SSE-S3 (AES256)")
        return True
    except ClientError as e:
        _fail(f"put_bucket_encryption: {e.response['Error']['Code']} - {e.response['Error']['Message']}")
        return False


# ---------------------------------------------------------------------------
# Step 4 — Lifecycle rule
# ---------------------------------------------------------------------------

def step_lifecycle_rule(s3, bucket_name):
    try:
        s3.put_bucket_lifecycle_configuration(
            Bucket=bucket_name,
            LifecycleConfiguration={
                "Rules": [
                    {
                        "ID": "archive-old-sessions",
                        "Status": "Enabled",
                        "Filter": {"Prefix": "sessions/"},
                        "Transitions": [
                            {"Days": 90, "StorageClass": "STANDARD_IA"},
                            {"Days": 365, "StorageClass": "GLACIER"},
                        ],
                        "NoncurrentVersionTransitions": [
                            {"NoncurrentDays": 30, "StorageClass": "STANDARD_IA"},
                        ],
                        "NoncurrentVersionExpiration": {"NoncurrentDays": 180},
                    }
                ]
            },
        )
        _ok("Lifecycle rule: sessions/ -> STANDARD_IA (90d) -> GLACIER (365d)")
        _ok("Non-current versions expire after 180 days")
        return True
    except ClientError as e:
        _fail(f"put_bucket_lifecycle_configuration: {e.response['Error']['Code']} - {e.response['Error']['Message']}")
        return False


# ---------------------------------------------------------------------------
# Step 5 — Write all objects
# ---------------------------------------------------------------------------

def step_write_objects(s3, bucket_name):
    all_ok = True

    # Write org_knowledge.json first — root-level object (not under sessions/)
    try:
        content = json.dumps(ORG_KNOWLEDGE_BODY, indent=2)
        s3.put_object(
            Bucket=bucket_name,
            Key=ORG_KNOWLEDGE_KEY,
            Body=content.encode("utf-8"),
            ContentType="application/json",
        )
        _ok(f"Written (root): {ORG_KNOWLEDGE_KEY}")
    except ClientError as e:
        _fail(f"put_object {ORG_KNOWLEDGE_KEY}: {e.response['Error']['Code']}")
        all_ok = False

    # Write all session objects
    for key, body in SESSION_OBJECTS.items():
        try:
            content = json.dumps(body, indent=2) if isinstance(body, dict) else body
            s3.put_object(
                Bucket=bucket_name,
                Key=key,
                Body=content.encode("utf-8"),
                ContentType="application/json" if key.endswith(".json") else "text/plain",
            )
            _ok(f"Written: {key}")
        except ClientError as e:
            _fail(f"put_object {key}: {e.response['Error']['Code']}")
            all_ok = False

    _info(f"Total objects written: {1 + len(SESSION_OBJECTS)} "
          f"(1 root + {len(SESSION_OBJECTS)} session)")
    return all_ok


# ---------------------------------------------------------------------------
# Step 6 — Read all objects back and verify content
# ---------------------------------------------------------------------------

def step_read_objects(s3, bucket_name):
    all_ok = True

    for key, expected in ALL_OBJECTS.items():
        try:
            resp = s3.get_object(Bucket=bucket_name, Key=key)
            body = resp["Body"].read().decode("utf-8")
            actual = json.loads(body) if key.endswith(".json") else body

            if isinstance(expected, dict):
                # Skip time-dependent fields
                match = all(
                    actual.get(k) == v
                    for k, v in expected.items()
                    if k not in ("created_at", "timestamp")
                )
            else:
                match = actual.strip() == expected.strip()

            if match:
                _ok(f"Verified: {key}  ({len(body)} bytes)")
            else:
                _fail(f"Content mismatch: {key}")
                all_ok = False
        except ClientError as e:
            _fail(f"get_object {key}: {e.response['Error']['Code']}")
            all_ok = False
    return all_ok


# ---------------------------------------------------------------------------
# Step 7 — List objects by ticket prefix (paginated)
# ---------------------------------------------------------------------------

def step_list_by_prefix(s3, bucket_name):
    prefix = f"sessions/{TICKET_ID}/"
    try:
        paginator = s3.get_paginator("list_objects_v2")
        objects = []
        for page in paginator.paginate(Bucket=bucket_name, Prefix=prefix):
            objects.extend(page.get("Contents", []))

        expected_count = len(SESSION_OBJECTS)
        _ok(f"Listed {len(objects)} object(s) under prefix: {prefix}  "
            f"(expected {expected_count})")
        for obj in sorted(objects, key=lambda o: o["Key"]):
            _info(f"  {obj['Key']}  ({obj['Size']} bytes)")

        # Verify org_knowledge.json is NOT returned (it's at root, not under sessions/)
        root_leaked = any(obj["Key"] == ORG_KNOWLEDGE_KEY for obj in objects)
        if root_leaked:
            _fail(f"org_knowledge.json should NOT appear under prefix {prefix}")
            return False
        else:
            _ok(f"Confirmed: org_knowledge.json is NOT under sessions/ prefix")

        return len(objects) == expected_count
    except ClientError as e:
        _fail(f"list_objects_v2: {e.response['Error']['Code']}")
        return False


# ---------------------------------------------------------------------------
# Step 8 — Overwrite an object and verify versioning keeps both copies
# ---------------------------------------------------------------------------

def step_test_versioning(s3, bucket_name):
    key = f"sessions/{TICKET_ID}/plan.json"
    updated_plan = {"jira_ticket_id": TICKET_ID, "version": "v2", "status": "reviewed"}
    try:
        s3.put_object(
            Bucket=bucket_name,
            Key=key,
            Body=json.dumps(updated_plan, indent=2).encode("utf-8"),
            ContentType="application/json",
        )
        _ok(f"Overwrote: {key}  (v2 content)")

        resp = s3.list_object_versions(Bucket=bucket_name, Prefix=key)
        versions = resp.get("Versions", [])
        _ok(f"Versions found: {len(versions)}  (expected 2 - original + overwrite)")

        for v in versions:
            latest_marker = "<-- latest" if v["IsLatest"] else ""
            _info(f"  VersionId={v['VersionId'][:12]}...  IsLatest={v['IsLatest']}  {latest_marker}")

        latest_resp = s3.get_object(Bucket=bucket_name, Key=key)
        latest_body = json.loads(latest_resp["Body"].read().decode("utf-8"))
        if latest_body.get("version") == "v2":
            _ok("Latest version content confirmed: v2")
        else:
            _fail("Latest version content unexpected")

        return len(versions) >= 2
    except ClientError as e:
        _fail(f"versioning test: {e.response['Error']['Code']}")
        return False


# ---------------------------------------------------------------------------
# Step 9 — NoSuchKey error handling
#
# Agents must handle the case where a session doesn't exist yet (e.g. Planner
# checking if input.json is present before starting, or CodeGen checking if
# plan.json exists). This step verifies that S3 returns a catchable error
# and that the error code is exactly "NoSuchKey".
# ---------------------------------------------------------------------------

def step_test_missing_key(s3, bucket_name):
    nonexistent_key = f"sessions/{TICKET_ID}/this-file-does-not-exist.json"
    try:
        s3.get_object(Bucket=bucket_name, Key=nonexistent_key)
        _fail("Expected NoSuchKey error but get_object succeeded — something is wrong")
        return False
    except ClientError as e:
        error_code = e.response["Error"]["Code"]
        if error_code == "NoSuchKey":
            _ok(f"NoSuchKey raised correctly for: {nonexistent_key}")
            _ok("Agents can catch ClientError and check e.response['Error']['Code'] == 'NoSuchKey'")
            return True
        else:
            _fail(f"Unexpected error code '{error_code}' — expected 'NoSuchKey'")
            return False


# ---------------------------------------------------------------------------
# Step 10 — Cleanup: delete all object versions then delete bucket
# ---------------------------------------------------------------------------

def step_cleanup(s3, bucket_name):
    try:
        paginator = s3.get_paginator("list_object_versions")
        delete_count = 0
        for page in paginator.paginate(Bucket=bucket_name):
            objects_to_delete = []
            for v in page.get("Versions", []):
                objects_to_delete.append({"Key": v["Key"], "VersionId": v["VersionId"]})
            for dm in page.get("DeleteMarkers", []):
                objects_to_delete.append({"Key": dm["Key"], "VersionId": dm["VersionId"]})
            if objects_to_delete:
                s3.delete_objects(Bucket=bucket_name, Delete={"Objects": objects_to_delete})
                delete_count += len(objects_to_delete)

        _ok(f"Deleted {delete_count} object version(s)")
        s3.delete_bucket(Bucket=bucket_name)
        _ok(f"Bucket deleted: {bucket_name}")
        return True
    except ClientError as e:
        _fail(f"cleanup: {e.response['Error']['Code']} - {e.response['Error']['Message']}")
        return False


# ---------------------------------------------------------------------------
# Main runner
# ---------------------------------------------------------------------------

def run_all(bucket_name, region, kms_key_alias, keep):
    _header("S3 State Management Test")
    print(f"  Bucket       : {bucket_name}")
    print(f"  Region       : {region}")
    print(f"  KMS Key      : {kms_key_alias or '(not set - will use SSE-S3)'}")
    print(f"  Ticket       : {TICKET_ID}")
    print(f"  Total objects: {1 + len(SESSION_OBJECTS)} "
          f"(1 root org_knowledge + {len(SESSION_OBJECTS)} session)")
    _sep("=")

    s3 = boto3.client("s3", region_name=region)
    results = {}

    _step(1, "Create bucket + block public access")
    results[1] = step_create_bucket(s3, bucket_name, region)
    if not results[1]:
        print("\n  Cannot continue - bucket creation failed.")
        sys.exit(1)

    _step(2, "Enable versioning")
    results[2] = step_enable_versioning(s3, bucket_name)

    _step(3, "Enable encryption (KMS preferred, SSE-S3 fallback)")
    results[3] = step_enable_encryption(s3, bucket_name, kms_key_alias, region)

    _step(4, "Apply lifecycle rule (archive old sessions)")
    results[4] = step_lifecycle_rule(s3, bucket_name)

    _step(5, "Write all objects (org_knowledge.json + 3 JSON + 11 Terraform files)")
    results[5] = step_write_objects(s3, bucket_name)

    _step(6, "Read all objects back and verify content")
    results[6] = step_read_objects(s3, bucket_name)

    _step(7, "List objects by ticket prefix (paginated, verify root objects excluded)")
    results[7] = step_list_by_prefix(s3, bucket_name)

    _step(8, "Overwrite plan.json and verify versioning keeps both copies")
    results[8] = step_test_versioning(s3, bucket_name)

    _step(9, "NoSuchKey error handling (missing session files)")
    results[9] = step_test_missing_key(s3, bucket_name)

    if keep:
        _step(10, "Cleanup - SKIPPED (--keep flag set)")
        _skip(f"Bucket '{bucket_name}' left in place - delete manually when done")
    else:
        _step(10, "Cleanup - delete all versions + delete bucket")
        results[10] = step_cleanup(s3, bucket_name)

    # Summary
    print()
    _sep("=")
    print("  RESULTS SUMMARY")
    _sep("=")
    labels = {
        1: "Create bucket + public access block",
        2: "Versioning",
        3: "Encryption",
        4: "Lifecycle rule",
        5: "Write all objects (14 total)",
        6: "Read + verify all objects",
        7: "List by prefix (paginated)",
        8: "Versioning test (overwrite)",
        9: "NoSuchKey error handling",
        10: "Cleanup",
    }
    all_passed = True
    for n, label in labels.items():
        if n not in results:
            print(f"  {SKIP} Step {n:02d}: {label}")
        elif results[n]:
            print(f"  {PASS} Step {n:02d}: {label}")
        else:
            print(f"  {FAIL} Step {n:02d}: {label}")
            all_passed = False

    _sep("=")
    if all_passed:
        print("  ALL STEPS PASSED - ready to implement in production code")
    else:
        print("  SOME STEPS FAILED - review output above before implementing")
    _sep("=")
    return all_passed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="S3 state management test")
    parser.add_argument(
        "--bucket",
        default=f"stt-state-test-{uuid.uuid4().hex[:8]}",
        help="Bucket name (default: auto-generated)",
    )
    parser.add_argument("--region", default="us-east-1", help="AWS region (default: us-east-1)")
    parser.add_argument(
        "--kms-key",
        default="alias/aft/account_kms_cmk",
        help="KMS key alias or ARN (default: alias/aft/account_kms_cmk)",
    )
    parser.add_argument("--keep", action="store_true", help="Skip cleanup after test")
    args = parser.parse_args()

    ok = run_all(
        bucket_name=args.bucket,
        region=args.region,
        kms_key_alias=args.kms_key,
        keep=args.keep,
    )
    sys.exit(0 if ok else 1)

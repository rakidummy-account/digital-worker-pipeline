"""
Test script for GitHub push tool with releases.

Usage:
    set GITHUB_TOKEN=ghp_your_token_here
    python test_github_push.py
"""

import logging
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s | %(message)s",
    datefmt="%H:%M:%S",
)

from digital_worker.tools.github_push import push_to_github

S3_BUCKET = os.environ.get("S3_STATE_BUCKET", "digital-worker-data-365202715966")

if not os.environ.get("GITHUB_TOKEN"):
    print("ERROR: Set GITHUB_TOKEN environment variable first:")
    print("  set GITHUB_TOKEN=ghp_your_token_here")
    sys.exit(1)

print("=" * 70)
print("  GitHub Push Test — Releases per Version")
print("  S3 Bucket : " + S3_BUCKET)
print("  Ticket    : INFRA-9999")
print("=" * 70)

result = push_to_github(
    s3_bucket=S3_BUCKET,
    ticket_id="INFRA-9999",
    data_dir="data",
    github_owner="rakidummy-account",
    github_repo="digital-worker-state",
)

print()
print("=" * 70)
print("  Branch       : " + result["branch"])
print("  Total files  : " + str(result["total_files"]))
print("  Releases     : " + str(len(result["releases"])))
for r in result["releases"]:
    print("    " + r["tag"] + " -> " + r["url"])
print("  Repo URL     : " + result["repo_url"])
print("=" * 70)

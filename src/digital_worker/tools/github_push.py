"""
GitHub Push Tool — pushes generated Terraform artifacts from S3 to GitHub.

Each version (v0, v1, v2...) becomes a separate GitHub Release with its own tag.
Every release includes input.json and plan.json alongside the Terraform files.

Usage
-----
    from digital_worker.tools.github_push import push_to_github

    result = push_to_github(
        s3_bucket="digital-worker-data-365202715966",
        ticket_id="INFRA-9999",
    )

Environment
-----------
    GITHUB_TOKEN : GitHub Personal Access Token with repo scope.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
from typing import Any

import boto3
import requests

logger = logging.getLogger(__name__)

GITHUB_API = "https://api.github.com"


def _get_token() -> str:
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise ValueError("GITHUB_TOKEN environment variable is not set")
    return token


def _headers(token: str) -> dict:
    return {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github.v3+json",
    }


def _ensure_repo_exists(owner: str, repo: str, token: str) -> bool:
    """Create the repo if it doesn't exist. Returns True if created."""
    url = f"{GITHUB_API}/repos/{owner}/{repo}"
    resp = requests.get(url, headers=_headers(token), timeout=30)
    if resp.status_code == 200:
        logger.info("GitHub repo %s/%s already exists", owner, repo)
        return False

    create_url = f"{GITHUB_API}/user/repos"
    payload = {
        "name": repo,
        "description": "Digital Worker generated Terraform artifacts",
        "private": False,
        "auto_init": True,
    }
    resp = requests.post(create_url, headers=_headers(token), json=payload, timeout=30)
    if resp.status_code == 201:
        logger.info("Created GitHub repo %s/%s", owner, repo)
        return True
    resp.raise_for_status()
    return False


def _get_default_branch_sha(owner: str, repo: str, token: str) -> tuple[str, str]:
    """Get the default branch name and its latest commit SHA."""
    url = f"{GITHUB_API}/repos/{owner}/{repo}"
    resp = requests.get(url, headers=_headers(token), timeout=30)
    resp.raise_for_status()
    default_branch = resp.json()["default_branch"]

    ref_url = f"{GITHUB_API}/repos/{owner}/{repo}/git/ref/heads/{default_branch}"
    resp = requests.get(ref_url, headers=_headers(token), timeout=30)
    resp.raise_for_status()
    sha = resp.json()["object"]["sha"]
    return default_branch, sha


def _create_branch(owner: str, repo: str, branch: str, from_sha: str, token: str) -> None:
    """Create a new branch. No-op if it already exists."""
    url = f"{GITHUB_API}/repos/{owner}/{repo}/git/refs"
    payload = {"ref": f"refs/heads/{branch}", "sha": from_sha}
    resp = requests.post(url, headers=_headers(token), json=payload, timeout=30)
    if resp.status_code == 201:
        logger.info("Created branch %s", branch)
    elif resp.status_code == 422:
        logger.info("Branch %s already exists", branch)
    else:
        resp.raise_for_status()


def _upload_file(
    owner: str, repo: str, branch: str,
    file_path: str, content: bytes, commit_message: str, token: str,
) -> str:
    """Create or update a file. Returns the commit SHA."""
    url = f"{GITHUB_API}/repos/{owner}/{repo}/contents/{file_path}"

    resp = requests.get(url, headers=_headers(token), params={"ref": branch}, timeout=30)
    sha = None
    if resp.status_code == 200:
        sha = resp.json()["sha"]

    payload: dict[str, Any] = {
        "message": commit_message,
        "content": base64.b64encode(content).decode("ascii"),
        "branch": branch,
    }
    if sha:
        payload["sha"] = sha

    resp = requests.put(url, headers=_headers(token), json=payload, timeout=30)
    if resp.status_code in (200, 201):
        commit_sha = resp.json().get("commit", {}).get("sha", "")
        logger.info("  %s %s", "updated" if sha else "created", file_path)
        return commit_sha
    else:
        logger.error("  FAILED %s: %s", file_path, resp.status_code)
        resp.raise_for_status()
    return ""


def _get_branch_sha(owner: str, repo: str, branch: str, token: str) -> str:
    """Get the latest commit SHA of a branch."""
    url = f"{GITHUB_API}/repos/{owner}/{repo}/git/ref/heads/{branch}"
    resp = requests.get(url, headers=_headers(token), timeout=30)
    resp.raise_for_status()
    return resp.json()["object"]["sha"]


def _create_tag_and_release(
    owner: str, repo: str, tag: str, commit_sha: str,
    release_name: str, release_body: str, token: str,
) -> str:
    """Create a lightweight tag and a GitHub Release. Returns release URL."""
    # Create the tag ref
    tag_url = f"{GITHUB_API}/repos/{owner}/{repo}/git/refs"
    tag_payload = {"ref": f"refs/tags/{tag}", "sha": commit_sha}
    resp = requests.post(tag_url, headers=_headers(token), json=tag_payload, timeout=30)
    if resp.status_code == 201:
        logger.info("Created tag %s", tag)
    elif resp.status_code == 422:
        logger.info("Tag %s already exists", tag)
    else:
        resp.raise_for_status()

    # Create the release
    release_url = f"{GITHUB_API}/repos/{owner}/{repo}/releases"
    release_payload = {
        "tag_name": tag,
        "name": release_name,
        "body": release_body,
        "draft": False,
        "prerelease": False,
    }
    resp = requests.post(release_url, headers=_headers(token), json=release_payload, timeout=30)
    if resp.status_code == 201:
        html_url = resp.json()["html_url"]
        logger.info("Created release %s: %s", release_name, html_url)
        return html_url
    elif resp.status_code == 422:
        logger.info("Release for tag %s already exists", tag)
        return f"https://github.com/{owner}/{repo}/releases/tag/{tag}"
    else:
        resp.raise_for_status()
    return ""


def push_to_github(
    s3_bucket: str,
    ticket_id: str,
    github_owner: str = "rakidummy-account",
    github_repo: str = "digital-worker-state",
) -> dict:
    """
    Push artifacts to GitHub with one Release per version.

    All data is read from S3 — no local filesystem dependency.

    Returns
    -------
    dict with keys: branch, releases, total_files, repo_url
    """
    token = _get_token()
    s3_client = boto3.client("s3")
    branch = ticket_id.lower()

    logger.info("GitHub push | ticket=%s | repo=%s/%s | branch=%s",
                ticket_id, github_owner, github_repo, branch)

    # 1. Ensure repo exists
    was_created = _ensure_repo_exists(github_owner, github_repo, token)
    if was_created:
        time.sleep(3)

    # 2. Create branch
    default_branch, base_sha = _get_default_branch_sha(github_owner, github_repo, token)
    _create_branch(github_owner, github_repo, branch, base_sha, token)

    releases = []
    total_files = 0

    # 3. Discover all versions in S3
    versions = []
    for v in range(100):
        prefix = f"sessions/{ticket_id}/generated/v{v}/"
        paginator = s3_client.get_paginator("list_objects_v2")
        pages = paginator.paginate(Bucket=s3_bucket, Prefix=prefix)
        version_files = []
        for page in pages:
            for obj in page.get("Contents", []):
                relative = obj["Key"][len(prefix):]
                if relative:
                    version_files.append((obj["Key"], relative))
        if not version_files:
            break
        versions.append((v, version_files))

    logger.info("GitHub push | found %d versions in S3", len(versions))

    # 4. Get common files from S3 (input.json, plan.json)
    input_content = None
    input_key = f"sessions/{ticket_id}/input.json"
    try:
        resp = s3_client.get_object(Bucket=s3_bucket, Key=input_key)
        input_content = resp["Body"].read()
    except Exception:
        logger.warning("input.json not found in S3")

    plan_content = None
    plan_key = f"sessions/{ticket_id}/plan.json"
    try:
        resp = s3_client.get_object(Bucket=s3_bucket, Key=plan_key)
        plan_content = resp["Body"].read()
    except Exception:
        logger.warning("plan.json not found in S3")

    # 5. For each version: clear branch, upload files, tag, release
    for version_num, version_files in versions:
        tag = f"{ticket_id}-v{version_num}".lower()
        logger.info("GitHub push | === Version v%d (%d files) ===", version_num, len(version_files))

        # Upload input.json
        if input_content:
            _upload_file(
                github_owner, github_repo, branch,
                "input.json", input_content,
                f"[{ticket_id}] v{version_num}: input.json", token,
            )
            total_files += 1

        # Upload plan.json
        if plan_content:
            _upload_file(
                github_owner, github_repo, branch,
                "plan.json", plan_content,
                f"[{ticket_id}] v{version_num}: plan.json", token,
            )
            total_files += 1

        # Upload Terraform files (flat, no v{N}/ prefix — just terraform/modules/...)
        for s3_key, relative_path in version_files:
            resp = s3_client.get_object(Bucket=s3_bucket, Key=s3_key)
            content = resp["Body"].read()
            _upload_file(
                github_owner, github_repo, branch,
                relative_path, content,
                f"[{ticket_id}] v{version_num}: {relative_path}", token,
            )
            total_files += 1

        # Upload validation result if exists for this version
        val_key = f"sessions/{ticket_id}/validation_v{version_num}.json"
        try:
            resp = s3_client.get_object(Bucket=s3_bucket, Key=val_key)
            val_content = resp["Body"].read()
            _upload_file(
                github_owner, github_repo, branch,
                f"validation_v{version_num}.json", val_content,
                f"[{ticket_id}] v{version_num}: validation result", token,
            )
            total_files += 1
        except Exception:
            pass

        # Get the latest commit SHA on the branch after all uploads
        commit_sha = _get_branch_sha(github_owner, github_repo, branch, token)

        # Create tag and release
        is_final = (version_num == versions[-1][0])
        status = "FINAL (validated)" if is_final else "intermediate"
        release_body = (
            f"## {ticket_id} — Version v{version_num}\n\n"
            f"**Status:** {status}\n\n"
            f"**Files:** {len(version_files)} Terraform files\n\n"
            f"Generated by Digital Worker pipeline."
        )
        release_url = _create_tag_and_release(
            github_owner, github_repo, tag, commit_sha,
            f"{ticket_id} v{version_num} ({status})",
            release_body, token,
        )
        releases.append({"version": version_num, "tag": tag, "url": release_url})

    repo_url = f"https://github.com/{github_owner}/{github_repo}/tree/{branch}"
    logger.info("GitHub push | DONE | %d files | %d releases | %s",
                total_files, len(releases), repo_url)

    return {
        "branch": branch,
        "releases": releases,
        "total_files": total_files,
        "repo_url": repo_url,
    }

"""
github_client.py
----------------
Pushes generated code to GitHub as a feature branch + pull request.
Uses the access token obtained via BedrockAgentCore's @requires_access_token decorator.

Flow:
  1. Get the default branch's latest commit SHA
  2. Create a new feature branch  (feature/<ticket_id>-<slug>)
  3. Create / update a single file commit on that branch
  4. Open a pull request targeting the default branch
"""

#TODO:to Avoid Duplicate PRs
#Add a check in github_client.py before creating the PR to see if an open PR already exists for that ticket

import base64
import json
import logging
import re
import urllib.error
import urllib.request
from datetime import datetime

logger = logging.getLogger(__name__)

GITHUB_API = "https://api.github.com"


# ---------------------------------------------------------------------------
# Low-level helper
# ---------------------------------------------------------------------------

def _gh_request(
    path: str,
    access_token: str,
    method: str = "GET",
    data: dict | None = None,
) -> dict:
    url = f"{GITHUB_API}{path}"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/vnd.github.v3+json",
        "Content-Type": "application/json",
    }
    body = json.dumps(data).encode("utf-8") if data else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)

    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        error_body = e.read().decode("utf-8")
        logger.error(f"GitHub HTTP {e.code} on {url}: {error_body}")
        raise RuntimeError(f"GitHub API error {e.code}: {error_body}") from e


# ---------------------------------------------------------------------------
# Code extraction
# ---------------------------------------------------------------------------

def extract_code_from_response(llm_response: str) -> tuple[str, str]:
    """
    Strip markdown fences from an LLM response and return (clean_code, language).

    Handles:
        ```hcl ... ```
        ```python ... ```
        ``` ... ```
        Raw code with no fences at all
    """
    # Match optional language tag after the opening fence
    pattern = re.compile(r"```(\w*)\n?([\s\S]*?)```", re.MULTILINE)
    matches = pattern.findall(llm_response)

    if matches:
        # Take the largest block if multiple fences exist
        lang, code = max(matches, key=lambda m: len(m[1]))
        return code.strip(), lang.strip() or "txt"

    # No fences found — treat entire response as code
    return llm_response.strip(), "txt"



def _infer_filename(code: str, language: str, ticket_id: str) -> str:
    """Pick a sensible filename based on the detected language."""
    ext_map = {
        "python": "py",
        "py": "py",
        "javascript": "js",
        "js": "js",
        "typescript": "ts",
        "ts": "ts",
        "hcl": "tf",
        "terraform": "tf",
        "tf": "tf",
        "bash": "sh",
        "sh": "sh",
        "yaml": "yaml",
        "yml": "yaml",
        "json": "json",
        "go": "go",
        "java": "java",
        "rust": "rs",
        "rb": "rb",
        "ruby": "rb",
        "cpp": "cpp",
        "c": "c",
    }
    ext = ext_map.get(language.lower(), "txt")
    slug = ticket_id.lower().replace("-", "_")
    return f"{slug}_generated.{ext}"


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------

def get_default_branch(repo_full_name: str, access_token: str) -> str:
    """Return the default branch name (usually 'main' or 'master')."""
    repo = _gh_request(f"/repos/{repo_full_name}", access_token)
    return repo.get("default_branch", "main")


def get_branch_sha(repo_full_name: str, branch: str, access_token: str) -> str:
    """Return the latest commit SHA on a branch."""
    ref = _gh_request(
        f"/repos/{repo_full_name}/git/ref/heads/{branch}", access_token
    )
    return ref["object"]["sha"]


def create_branch(
    repo_full_name: str,
    new_branch: str,
    base_sha: str,
    access_token: str,
) -> None:
    """Create a new branch from base_sha. Silently ignores 422 (already exists)."""
    try:
        _gh_request(
            f"/repos/{repo_full_name}/git/refs",
            access_token,
            method="POST",
            data={"ref": f"refs/heads/{new_branch}", "sha": base_sha},
        )
        logger.info(f"Created branch '{new_branch}' from {base_sha[:8]}")
    except RuntimeError as e:
        if "422" in str(e):
            logger.warning(f"Branch '{new_branch}' already exists — continuing")
        else:
            raise

#to prevent false 404 alarms 
def _file_exists(repo_full_name: str, file_path: str, branch: str, access_token: str) -> str | None:
    """Return file SHA if it exists on branch, None if it doesn't. Never raises."""
    url = f"{GITHUB_API}/repos/{repo_full_name}/contents/{file_path}?ref={branch}"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/vnd.github.v3+json",
    }
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("sha")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            logger.debug(f"File '{file_path}' not found on branch '{branch}' — will create fresh")
            return None
        # Unexpected error — log as warning, not error
        logger.warning(f"Unexpected {e.code} checking file existence: {file_path}")
        return None
    
def commit_file(repo_full_name, branch, file_path, content, commit_message, access_token):
    encoded = base64.b64encode(content.encode("utf-8")).decode("utf-8")

    # Use the quiet helper — no ERROR log on 404
    existing_sha = _file_exists(repo_full_name, file_path, branch, access_token)

    payload = {
        "message": commit_message,
        "content": encoded,
        "branch": branch,
    }
    if existing_sha:
        payload["sha"] = existing_sha

    result = _gh_request(
        f"/repos/{repo_full_name}/contents/{file_path}",
        access_token,
        method="PUT",
        data=payload,
    )
    logger.info(f"Committed '{file_path}' to branch '{branch}'")
    return result


def create_pull_request(
    repo_full_name: str,
    head_branch: str,
    base_branch: str,
    title: str,
    body: str,
    access_token: str,
) -> dict:
    """Open a pull request and return the PR dict (includes html_url)."""
    pr = _gh_request(
        f"/repos/{repo_full_name}/pulls",
        access_token,
        method="POST",
        data={
            "title": title,
            "body": body,
            "head": head_branch,
            "base": base_branch,
        },
    )
    logger.info(f"Created PR #{pr['number']}: {pr['html_url']}")
    return pr


# ---------------------------------------------------------------------------
# High-level: push generated code as a PR
# ---------------------------------------------------------------------------

def push_code_as_pr(
    llm_code_response: str,
    ticket_id: str,
    ticket_summary: str,
    repo_full_name: str,
    access_token: str,
    target_directory: str = "generated",
) -> dict:
    """
    Full flow:
      1. Extract code from LLM response
      2. Create feature branch
      3. Commit file
      4. Open PR

    Returns a result dict:
        branch, file_path, pr_url, pr_number, language
    """
    # --- 1. Extract code ---
    clean_code, language = extract_code_from_response(llm_code_response)
    filename = _infer_filename(clean_code, language, ticket_id)
    file_path = f"{target_directory}/{filename}" if target_directory else filename

    logger.info(f"Extracted {len(clean_code)} chars of {language} code for {ticket_id}")

    # --- 2. Branch setup ---
    slug = re.sub(r"[^a-z0-9]+", "-", ticket_summary.lower())[:40].strip("-")
    timestamp = datetime.utcnow().strftime("%Y%m%d%H%M%S")
    branch_name = f"feature/{ticket_id.lower()}-{slug}-{timestamp}"

    default_branch = get_default_branch(repo_full_name, access_token)
    base_sha = get_branch_sha(repo_full_name, default_branch, access_token)
    create_branch(repo_full_name, branch_name, base_sha, access_token)

    # --- 3. Commit ---
    commit_message = f"feat({ticket_id}): auto-generated code\n\n{ticket_summary}"
    commit_file(
        repo_full_name,
        branch_name,
        file_path,
        clean_code,
        commit_message,
        access_token,
    )

    # --- 4. Pull request ---
    pr_title = f"[{ticket_id}] {ticket_summary}"
    pr_body = (
        f"## Auto-generated by AI Agent\n\n"
        f"**Jira Ticket:** [{ticket_id}](https://atlassian.net/browse/{ticket_id})\n"
        f"**Summary:** {ticket_summary}\n\n"
        f"### What's in this PR\n"
        f"- Language detected: `{language}`\n"
        f"- File: `{file_path}`\n\n"
        f"> ⚠️ This code was auto-generated. Please review carefully before merging.\n"
    )

    pr = create_pull_request(
        repo_full_name,
        branch_name,
        default_branch,
        pr_title,
        pr_body,
        access_token,
    )

    return {
        "branch": branch_name,
        "file_path": file_path,
        "language": language,
        "pr_url": pr["html_url"],
        "pr_number": pr["number"],
        "pr_title": pr_title,
    }
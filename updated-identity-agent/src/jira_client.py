"""
jira_client.py
--------------
Thin wrapper around the Atlassian REST API v3.
Uses the access token obtained via BedrockAgentCore's @requires_access_token decorator.
"""

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
import json

logger = logging.getLogger(__name__)

CLOUD_ID = "3ed5a8db-8dde-4f92-a911-c3cd8cc8af82"
JIRA_BASE = f"https://api.atlassian.com/ex/jira/{CLOUD_ID}/rest/api/3"


# ---------------------------------------------------------------------------
# Low-level helper
# ---------------------------------------------------------------------------

def _jira_request(url: str, access_token: str, method: str = "GET", data: dict | None = None) -> dict:
    """Make an authenticated request to the Jira REST API."""
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    body = json.dumps(data).encode("utf-8") if data else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)

    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        error_body = e.read().decode("utf-8")
        logger.error(f"Jira HTTP {e.code} on {url}: {error_body}")
        raise RuntimeError(f"Jira API error {e.code}: {error_body}") from e


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------

def get_ticket_details(ticket_id: str, access_token: str) -> dict:
    """
    Fetch ALL fields for a Jira story and log the complete raw response.
    Use this to discover which fields are available before deciding what to keep.
    """
    # Empty fields param = Jira returns everything it has for this issue
    url = f"{JIRA_BASE}/issue/{ticket_id}"
    raw = _jira_request(url, access_token)

    #  LOG EVERYTHING to inspect in CloudWatch
    # This prints the full raw Jira response as pretty JSON.
    # once fields decided , replace this with targeted extraction.

    logger.info(f"JIRA_RAW_FULL_RESPONSE for {ticket_id}:\n{json.dumps(raw, indent=2)}")
    # ─────────────────────────────────────────────────────────────────────────

    f = raw.get("fields", {})

    # Log just the field keys to see what is available at a glance
    # without scrolling through the full value dump
    logger.info(f"JIRA_AVAILABLE_FIELD_KEYS for {ticket_id}: {sorted(f.keys())}")

    def _extract_description(adf) -> str:
        if adf is None:
            return ""
        if isinstance(adf, str):
            return adf
        texts: list[str] = []
        for node in adf.get("content", []):
            for inner in node.get("content", []):
                if inner.get("type") == "text":
                    texts.append(inner.get("text", ""))
        return " ".join(texts).strip()

    def _extract_comments(comment_obj) -> list[str]:
        comments = []
        for c in (comment_obj or {}).get("comments", [])[-5:]:
            body = _extract_description(c.get("body"))
            author = (c.get("author") or {}).get("displayName", "unknown")
            comments.append(f"[{author}] {body}")
        return comments

    # raw_fields now contains everything.
    details = {
        "ticket_id": ticket_id,
        "summary": f.get("summary", ""),
        "description": _extract_description(f.get("description")),
        "status": (f.get("status") or {}).get("name", ""),
        "priority": (f.get("priority") or {}).get("name", ""),
        "issue_type": (f.get("issuetype") or {}).get("name", ""),
        "assignee": (f.get("assignee") or {}).get("displayName", "Unassigned"),
        "reporter": (f.get("reporter") or {}).get("displayName", ""),
        "labels": f.get("labels", []),
        "components": [c.get("name") for c in f.get("components", [])],
        "story_points": f.get("customfield_10016"),
        "epic_link": f.get("customfield_10014"),
        "recent_comments": _extract_comments(f.get("comment")),
        "raw_fields": f,   # full unfiltered fields dict, inspect in logs
    }

    logger.info(f"Fetched Jira story {ticket_id}: '{details['summary']}' [{details['status']}]")
    return details


def format_ticket_for_prompt(details: dict) -> str:
    """Convert ticket details dict → a clean string for the planner prompt."""
    lines = [
        f"## Jira Ticket: {details['ticket_id']}",
        f"**Summary:** {details['summary']}",
        f"**Type:** {details['issue_type']}  |  **Priority:** {details['priority']}  |  **Status:** {details['status']}",
        f"**Reporter:** {details['reporter']}  |  **Assignee:** {details['assignee']}",
    ]

    if details.get("labels"):
        lines.append(f"**Labels:** {', '.join(details['labels'])}")
    if details.get("components"):
        lines.append(f"**Components:** {', '.join(details['components'])}")
    if details.get("story_points"):
        lines.append(f"**Story Points:** {details['story_points']}")
    if details.get("epic_link"):
        lines.append(f"**Epic:** {details['epic_link']}")

    lines.append("")
    lines.append(f"**Description:**\n{details['description'] or '(no description)'}")

    if details.get("recent_comments"):
        lines.append("")
        lines.append("**Recent Comments:**")
        for c in details["recent_comments"]:
            lines.append(f"  - {c}")

    return "\n".join(lines)


def add_comment_to_ticket(ticket_id: str, pr_url: str, pr_number: int, branch: str, access_token: str) -> None:
    """Add a PR link comment to a Jira ticket in ADF format."""
    
    url = f"{JIRA_BASE}/issue/{ticket_id}/comment"
    
    body = {
        "body": {
            "type": "doc",
            "version": 1,
            "content": [
                {
                    "type": "paragraph",
                    "content": [
                        {
                            "type": "text",
                            "text": "AI Agent has generated Terraform code for this story.",
                            "marks": [{"type": "strong"}]
                        }
                    ]
                },
                {
                    "type": "paragraph",
                    "content": [
                        {"type": "text", "text": "📌 Pull Request: "},
                        {
                            "type": "text",
                            "text": f"PR #{pr_number} — View on GitHub",
                            "marks": [{"type": "link", "attrs": {"href": pr_url}}]
                        }
                    ]
                },
                {
                    "type": "paragraph",
                    "content": [
                        {"type": "text", "text": f"Branch: "},
                        {"type": "text", "text": branch, "marks": [{"type": "code"}]}
                    ]
                },
                {
                    "type": "paragraph",
                    "content": [
                        {
                            "type": "text",
                            "text": "⚠️ This code was auto-generated. Please review carefully before merging."
                        }
                    ]
                }
            ]
        }
    }
    
    _jira_request(url, access_token, method="POST", data=body)
    logger.info(f"Comment added to Jira ticket {ticket_id} with PR URL {pr_url}")
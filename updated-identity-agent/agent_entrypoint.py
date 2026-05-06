# print(" ENTRYPOINT FILE STARTED")
import asyncio
import logging
import traceback
import os
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from bedrock_agentcore.identity.auth import requires_access_token
from src.orchestrator import run_orchestrator

logger = logging.getLogger()
logger.setLevel(logging.INFO)
if not logger.handlers:
    handler = logging.StreamHandler()
    formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    handler.setFormatter(formatter)
    logger.addHandler(handler)

os.environ["BEDROCK_MODEL_ID"] = "openai.gpt-oss-120b-1:0"

# Set the target GitHub repo: "owner/repo-name"
# Can also be set in the container/task environment instead of hardcoding here.
os.environ.setdefault("GITHUB_REPO", "febaathomas/agent-test-code")
os.environ.setdefault("GITHUB_TARGET_DIR", "generated")

# print("BEFORE APP INIT")
app = BedrockAgentCoreApp()
# print("AFTER APP INIT")


# ============================================================
# AUTH HELPERS  (kept for re-triggering auth if tokens expire)
# ============================================================

@requires_access_token(
    provider_name="jira-oauth-v2",
    scopes=["read:jira-work", "write:jira-work", "read:jira-user", "offline_access"],
    auth_flow="USER_FEDERATION",
    on_auth_url=lambda url: print(f"JIRA_AUTH_URL:{url}", flush=True),
    force_authentication=False,
    callback_url="http://localhost:5000/callback",
)
async def _trigger_jira_auth(*, access_token: str):
    print(f"JIRA AUTH COMPLETE - token received: {access_token[:20]}...", flush=True)
    return access_token


@requires_access_token(
    provider_name="jira-oauth-v2",
    scopes=["read:jira-work", "write:jira-work", "read:jira-user", "offline_access"],
    auth_flow="USER_FEDERATION",
    on_auth_url=lambda url: print(f"JIRA_AUTH_URL:{url}", flush=True),
    force_authentication=False,
    callback_url="http://localhost:5000/callback",
)
async def _test_jira_scopes(*, access_token: str):
    import urllib.request
    import json

    CLOUD_ID = "3ed5a8db-8dde-4f92-a911-c3cd8cc8af82"
    JIRA_BASE = f"https://api.atlassian.com/ex/jira/{CLOUD_ID}/rest/api/3"
    results = {}

    def _req(url, method="GET", data=None):
        import urllib.error
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
            "Content-Type": "application/json"
        }
        body = json.dumps(data).encode("utf-8") if data else None
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            error_body = e.read().decode("utf-8")
            print(f"HTTP {e.code} on {url}: {error_body}", flush=True)
            raise

    try:
        import urllib.request as ur
        req = ur.Request(
            "https://api.atlassian.com/oauth/token/accessible-resources",
            headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"}
        )
        with ur.urlopen(req) as r:
            resources = json.loads(r.read().decode())
            for res in resources:
                print(f"SITE: {res['name']} | ID: {res['id']} | URL: {res['url']}", flush=True)
    except Exception as e:
        print(f"accessible-resources FAILED: {e}", flush=True)

    try:
        me = _req(f"{JIRA_BASE}/myself")
        results["read:jira-user"] = f"✅ {me.get('displayName')} ({me.get('emailAddress')})"
        print(results["read:jira-user"], flush=True)
    except Exception as e:
        results["read:jira-user"] = f"❌ FAILED: {e}"
        print(results["read:jira-user"], flush=True)

    try:
        import urllib.parse
        jql = urllib.parse.quote("project = KAN ORDER BY created DESC")
        resp = _req(f"{JIRA_BASE}/search/jql?jql={jql}&maxResults=3&fields=key,summary")
        issues = resp.get("issues", [])
        keys = [i.get("key") for i in issues]
        results["read:jira-work"] = f"✅ found {len(issues)} issues: {keys}"
        print(results["read:jira-work"], flush=True)
    except Exception as e:
        results["read:jira-work"] = f"❌ FAILED: {e}"
        print(results["read:jira-work"], flush=True)

    try:
        ticket_id = "KAN-19"
        transitions = _req(f"{JIRA_BASE}/issue/{ticket_id}/transitions").get("transitions", [])
        results["write:jira-work"] = f"✅ {len(transitions)} transitions on {ticket_id}"
        print(results["write:jira-work"], flush=True)
    except Exception as e:
        results["write:jira-work"] = f"❌ FAILED: {e}"
        print(results["write:jira-work"], flush=True)

    print(f"JIRA_TEST_RESULTS: {json.dumps(results)}", flush=True)
    return results


@requires_access_token(
    provider_name="github-oauth-v2-new",
    scopes=["repo", "read:user"],
    auth_flow="USER_FEDERATION",
    on_auth_url=lambda url: print(f"GITHUB_AUTH_URL:{url}", flush=True),
    force_authentication=False,
    callback_url="http://localhost:5000/callback",
)
async def _trigger_github_auth(*, access_token: str):
    print(f"GITHUB AUTH COMPLETE - token received: {access_token[:20]}...", flush=True)
    return access_token


@requires_access_token(
    provider_name="github-oauth-v2-new"
,
    scopes=["repo", "read:user"],
    auth_flow="USER_FEDERATION",
    on_auth_url=lambda url: print(f"GITHUB_AUTH_URL:{url}", flush=True),
    force_authentication=False,
    callback_url="http://localhost:5000/callback",
)
async def _test_github_scopes(*, access_token: str):
    import urllib.request
    import urllib.error
    import json

    results = {}

    def _req(url):
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/vnd.github.v3+json"
        }
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            print(f"HTTP {e.code} on {url}: {e.read().decode()}", flush=True)
            raise

    try:
        user = _req("https://api.github.com/user")
        results["read:user"] = f"✅ {user.get('login')} ({user.get('email')})"
        print(results["read:user"], flush=True)
    except Exception as e:
        results["read:user"] = f"❌ FAILED: {e}"
        print(results["read:user"], flush=True)

    try:
        repos = _req("https://api.github.com/user/repos?per_page=3&sort=updated")
        names = [r.get("full_name") for r in repos]
        results["repo"] = f"✅ found {len(repos)} repos: {names}"
        print(results["repo"], flush=True)
    except Exception as e:
        results["repo"] = f"❌ FAILED: {e}"
        print(results["repo"], flush=True)

    print(f"GITHUB_TEST_RESULTS: {json.dumps(results)}", flush=True)
    return results


# ============================================================
# MAIN ENTRYPOINT
# ============================================================

@app.entrypoint
def handler(payload, context):
    # print(" ENTRYPOINT FUNCTION CALLED")
    # print(" PAYLOAD:", payload)

    session_id = context.session_id
    logger.info(f"SESSION_ID={session_id} | Entrypoint received input : {payload}")

    try:
        user_input = payload.get("prompt") or payload.get("input")
        if not user_input:
            raise ValueError("Missing 'prompt' or 'input' field in payload")

        # ---- Dev / diagnostic commands ----

        if user_input.strip() == "JIRA_AUTH_TRIGGER":
            result = asyncio.run(_trigger_jira_auth())
            return {"status": "auth_triggered", "provider": "jira", "result": str(result)}

        if user_input.strip() == "JIRA_TEST_SCOPES":
            result = asyncio.run(_test_jira_scopes())
            return {"status": "test_complete", "provider": "jira", "result": str(result)}

        if user_input.strip() == "GITHUB_AUTH_TRIGGER":
            result = asyncio.run(_trigger_github_auth())
            return {"status": "auth_triggered", "provider": "github", "result": str(result)}

        if user_input.strip() == "GITHUB_TEST_SCOPES":
            result = asyncio.run(_test_github_scopes())
            return {"status": "test_complete", "provider": "github", "result": str(result)}

        # ---- Normal orchestrator flow ----
        # Expected payload:  {"prompt": "KAN-42"}
        # or:                {"prompt": "KAN-42: implement the S3 bucket for logs"}
        # The orchestrator will extract the ticket ID, fetch Jira details,
        # plan → code → test → push PR.

        result = run_orchestrator(user_input, session_id=session_id)

        return {
            "status": "success",
            "session_id": session_id,
            "ticket_id": result.get("ticket_id", ""),
            "ticket_summary": result.get("ticket_summary", ""),
            "plan_score": result.get("plan_score", 0),
            "code_score": result.get("code_score", 0),
            "test_passed": result.get("test_passed", False),
            "pr_url": result.get("pr_url", ""),
            "pr_number": result.get("pr_number", 0),
            "github_branch": result.get("github_branch", ""),
            # Include full data for debugging; can be removed in production
            "data": result,
        }

    except Exception as e:
        logger.error(f"SESSION_ID={session_id} | Unhandled error: {e}")  #logger added
        logger.error(traceback.format_exc())
        return {"status": "error", "message": str(e)}


# print("ENTRYPOINT REGISTERED")
if __name__ == "__main__":
    app.run()
else:
    app.run()
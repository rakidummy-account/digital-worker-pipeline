# print("ORCHESTRATOR FILE LOADED")
from typing import TypedDict
import logging
import os
import traceback

from langgraph.graph import StateGraph, START, END

# subgraphs
from src.planner_node import build_planner_graph
from src.coding_node import build_coder_graph
from src.tester_node import build_testing_graph

# new integrations
from src.jira_client import get_ticket_details, format_ticket_for_prompt, add_comment_to_ticket
from src.github_client import push_code_as_pr

import re
import asyncio
from bedrock_agentcore.identity.auth import requires_access_token as _rat
  

from opentelemetry import trace
tracer = trace.get_tracer(__name__)


# =========================
# LOGGING SETUP (CloudWatch)
# =========================

logger = logging.getLogger()
logger.setLevel(logging.INFO)

if not logger.handlers:
    handler = logging.StreamHandler()
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)


# =========================
# STATE
# =========================

class OrchestratorState(TypedDict):
    # ---- Input ----
    input: str              # raw user/payload input (may be a ticket ID like "KAN-42")
    session_id: str

    # ---- Jira context ----
    ticket_id: str
    ticket_summary: str
    jira_context: str       # formatted ticket details for the planner prompt

    # ---- Planner ----
    plan: str
    plan_score: int

    # ---- Coder ----
    code: str               # raw LLM response (may contain ``` fences)
    code_score: int

    # ---- Tester ----
    test_passed: bool

    # ---- GitHub output ----
    pr_url: str
    pr_number: int
    github_branch: str


# =========================
# NODES
# =========================

# -----------------------------------------------------------------------
# 1.  GET JIRA DETAILS
#     Resolves the ticket ID from the payload and fetches full details.
#     The formatted context is stored in state["jira_context"] and passed
#     downstream to the planner.
# -----------------------------------------------------------------------

def get_jira_details_node(state: OrchestratorState) -> OrchestratorState:
    with tracer.start_as_current_span("jira.get_ticket_details") as span:
        sid = state.get("session_id", "unknown")
        span.set_attribute("agent.node", "get_jira_details")
        span.set_attribute("agent.session_id", sid)
        logger.info(f"SESSION_ID={sid} | JIRA DETAILS NODE STARTED")
        
        sid = state.get("session_id", "unknown")
        logger.info(f"SESSION_ID={sid} | JIRA DETAILS NODE STARTED")

        raw_input = state.get("input", "").strip()

        # The input can be just a ticket ID ("KAN-42") or a full sentence
        # containing a ticket ID.  Try to extract it with a simple pattern.
       
        ticket_match = re.search(r"\b([A-Z][A-Z0-9]+-\d+)\b", raw_input)
        ticket_id = ticket_match.group(1) if ticket_match else raw_input.upper()

        logger.info(f"SESSION_ID={sid} | Resolved ticket ID: {ticket_id}")

        try:
            jira_access_token = _get_jira_token(sid)
            details = get_ticket_details(ticket_id, jira_access_token)
            jira_context = format_ticket_for_prompt(details)

            logger.info(f"SESSION_ID={sid} | Jira context fetched for {ticket_id}")
            
            span.set_attribute("agent.ticket_id", ticket_id)
            span.set_attribute("agent.status", "success")

            return {
                **state,
                "ticket_id": ticket_id,
                "ticket_summary": details.get("summary", ""),
                "jira_context": jira_context,
            }

        except Exception as e:
            logger.error(f"SESSION_ID={sid} | Failed to fetch Jira details: {e}")
            logger.error(traceback.format_exc())
            span.set_attribute("agent.status", "degraded")
            # Graceful degradation: continue with whatever was in the raw input
            return {
                **state,
                "ticket_id": ticket_id,
                "ticket_summary": raw_input,
                "jira_context": f"[Jira fetch failed: {e}]\n\nOriginal input: {raw_input}",
            }


# -----------------------------------------------------------------------
# 2.  PLANNER
#     Enriched with Jira context so the LLM understands the full ticket.
# -----------------------------------------------------------------------

def planner_node(state: OrchestratorState) -> OrchestratorState:
    with tracer.start_as_current_span("planner_agent.invoke") as span:
        sid = state.get("session_id", "unknown")
        span.set_attribute("agent.node", "planner")
        span.set_attribute("agent.session_id", sid)
        
        logger.info(f"SESSION_ID={sid} | PLANNER NODE STARTED")
        planner_graph = build_planner_graph()

        try:
            # Combine the original input with the full Jira context
            enriched_input = (
                f"{state.get('jira_context', '')}\n\n"
                f"---\n"
                f"Original request: {state.get('input', '')}"
            )

            logger.info(f"SESSION_ID={sid} | Planner enriched input length: {len(enriched_input)}")

            planner_initial_state = {
                "input": enriched_input,
                "session_id": sid,
                "tasks": "",
                "services": "",
                "rag_context": "",
                "web_search": "",
                "plan": "",
                "review_score": 0,
                "review_feedback": "",
                "retry_count": 0,
            }

            planner_result = planner_graph.invoke(planner_initial_state)
            span.set_attribute("agent.plan_score", planner_result.get("review_score", 0))
            span.set_attribute("agent.status", "success")   # ← add this
            logger.info(f"SESSION_ID={sid} | Planner execution completed")

            return {
                **state,
                "plan": planner_result.get("plan", ""),
                "plan_score": planner_result.get("review_score", 0),
            }


        except Exception as e:
            # Mark span as failed so it shows red in observability
            span.set_attribute("agent.status", "error")
            span.set_attribute("agent.error", str(e))
            span.record_exception(e)
            logger.error("Error in planner_node")
            logger.error(traceback.format_exc())
            raise e
    


# -----------------------------------------------------------------------
# 3.  CODER
# -----------------------------------------------------------------------

def coder_node(state: OrchestratorState) -> OrchestratorState:
    with tracer.start_as_current_span("coder_agent.invoke") as span:
        sid = state.get("session_id", "unknown")
        span.set_attribute("agent.node", "coder")
        span.set_attribute("agent.session_id", sid)
        span.set_attribute("agent.iteration", state.get("iteration_count", 0))

        logger.info(f"SESSION_ID={sid} | CODER NODE STARTED")
        coder_graph = build_coder_graph()

        try:
            plan = state.get("plan", "")
            logger.info(f"Coder received plan. Plan: {plan}")

            coder_initial_state = {
                "session_id": sid,
                "plan": plan,
                "code": "",
                "review_score": 0,
                "feedback": "",
                "retry_count": 0
            }

            coder_result = coder_graph.invoke(coder_initial_state)

            span.set_attribute("agent.code_score", coder_result.get("review_score", 0))
            span.set_attribute("agent.status", "success")
            logger.info("Coder execution completed")

            return {
                **state,
                "code": coder_result.get("code", ""),
                "code_score": coder_result.get("review_score", 0)
            }

        except Exception as e:
            span.set_attribute("agent.status", "error")
            span.set_attribute("agent.error", str(e))
            span.record_exception(e)
            logger.error("Error in coder_node")
            logger.error(traceback.format_exc())
            raise e

# -----------------------------------------------------------------------
# 4.  TESTER
# -----------------------------------------------------------------------

def tester_node(state: OrchestratorState) -> OrchestratorState:
    with tracer.start_as_current_span("tester_agent.invoke") as span:
        sid = state.get("session_id", "unknown")
        span.set_attribute("agent.node", "tester")
        span.set_attribute("agent.session_id", sid)

        logger.info(f"SESSION_ID={sid} | TESTER NODE STARTED")
        tester_graph = build_testing_graph()

        try:
            tester_initial_state = {
                "session_id": sid,
                "plan": state.get("plan", ""),
                "code": state.get("code", ""),
                "test_passed": False
            }

            tester_result = tester_graph.invoke(tester_initial_state)

            test_passed = tester_result.get("test_passed", False)

            span.set_attribute("agent.test_passed", test_passed)
            span.set_attribute("agent.status", "success" if test_passed else "test_failed")
            logger.info(f"Tester result: test_passed={test_passed}")

            return {
                **state,
                "test_passed": test_passed
            }

        except Exception as e:
            span.set_attribute("agent.status", "error")
            span.set_attribute("agent.error", str(e))
            span.record_exception(e)
            logger.error("Error in tester_node")
            logger.error(traceback.format_exc())
            raise e

# -----------------------------------------------------------------------
# 5.  PUSH TO GITHUB
#     Extracts clean code from the LLM response and opens a PR.
# -----------------------------------------------------------------------

def push_to_github_node(state: OrchestratorState) -> OrchestratorState:
     with tracer.start_as_current_span("github.push_pr") as span:
        sid = state.get("session_id", "unknown")
        span.set_attribute("agent.node", "push_to_github")
        span.set_attribute("agent.session_id", sid)
        span.set_attribute("agent.ticket_id", state.get("ticket_id", ""))
        logger.info(f"SESSION_ID={sid} | GITHUB PUSH NODE STARTED")
        
        sid = state.get("session_id", "unknown")
        logger.info(f"SESSION_ID={sid} | GITHUB PUSH NODE STARTED")

        ticket_id = state.get("ticket_id", "UNKNOWN")
        ticket_summary = state.get("ticket_summary", "auto-generated code")
        raw_code_response = state.get("code", "")

        # Read repo from env so it's easy to configure per deployment
        repo_full_name = os.environ.get("GITHUB_REPO", "")
        if not repo_full_name:
            raise ValueError(
                "GITHUB_REPO env var is not set. "
                "Set it to 'owner/repo-name' (e.g. 'myorg/infra-repo')."
            )

        target_directory = os.environ.get("GITHUB_TARGET_DIR", "generated")

        try:
            github_access_token = _get_github_token(sid)

            result = push_code_as_pr(
                llm_code_response=raw_code_response,
                ticket_id=ticket_id,
                ticket_summary=ticket_summary,
                repo_full_name=repo_full_name,
                access_token=github_access_token,
                target_directory=target_directory,
            )

            logger.info(
                f"SESSION_ID={sid} | PR created: #{result['pr_number']} "
                f"branch={result['branch']} url={result['pr_url']}"
            )
            span.set_attribute("agent.pr_number", result["pr_number"])
            span.set_attribute("agent.pr_url", result["pr_url"])
            span.set_attribute("agent.status", "success")
            
            #Add PR link as comment on the Jira story
            try:
                jira_access_token = _get_jira_token(sid)
                add_comment_to_ticket(
                    ticket_id=ticket_id,
                    pr_url=result["pr_url"],
                    pr_number=result["pr_number"],
                    branch=result["branch"],
                    access_token=jira_access_token,
                )
                logger.info(f"SESSION_ID={sid} | Jira comment added to {ticket_id}")
            except Exception as comment_error:
                # Don't fail the whole workflow if comment fails
                logger.warning(f"SESSION_ID={sid} | Failed to add Jira comment: {comment_error}")
        
            return {
                **state,
                "pr_url": result["pr_url"],
                "pr_number": result["pr_number"],
                "github_branch": result["branch"],
            }

        except Exception as e:
            logger.error(f"SESSION_ID={sid} | Failed to push to GitHub: {e}")
            logger.error(traceback.format_exc())
            # Don't crash the whole workflow — record the error but let it surface
            raise e


# =========================
# TOKEN HELPERS
# Fetches tokens from BedrockAgentCore's identity store.
# These mirror the @requires_access_token pattern used in app.py
# but are called imperatively from inside graph nodes.
# =========================



def _get_jira_token(session_id: str) -> str:
    """Retrieve a valid Jira access token for the current session."""
    

    _token_holder: list[str] = []

    @_rat(
        provider_name="jira-oauth-v2",
        scopes=["read:jira-work", "write:jira-work", "read:jira-user", "offline_access"],
        auth_flow="USER_FEDERATION",
        on_auth_url=lambda url: logger.warning(f"JIRA re-auth required: {url}"),
        force_authentication=False,
        callback_url="http://localhost:5000/callback",
    )
    async def _fetch(*, access_token: str):
        _token_holder.append(access_token)
        return access_token

    asyncio.run(_fetch())
    if not _token_holder:
        raise RuntimeError("Jira access token could not be retrieved")
    return _token_holder[0]


def _get_github_token(session_id: str) -> str:
    """Retrieve a valid GitHub access token for the current session."""
   

    _token_holder: list[str] = []

    @_rat(
        provider_name="github-oauth-v2-new",
        scopes=["repo", "read:user"],
        auth_flow="USER_FEDERATION",
        on_auth_url=lambda url: logger.warning(f"GitHub re-auth required: {url}"),
        force_authentication=False,
        callback_url="http://localhost:5000/callback",
    )
    async def _fetch(*, access_token: str):
        _token_holder.append(access_token)
        return access_token

    asyncio.run(_fetch())
    if not _token_holder:
        raise RuntimeError("GitHub access token could not be retrieved")
    return _token_holder[0]


# =========================
# RETRY LOGIC
# =========================

def should_retry(state: OrchestratorState):
    with tracer.start_as_current_span("orchestrator.should_retry") as span:
        sid = state.get("session_id", "unknown")
        test_passed = state.get("test_passed", False)

        span.set_attribute("agent.session_id", sid)
        span.set_attribute("agent.test_passed", test_passed)

        if not test_passed:
            span.set_attribute("agent.decision", "retry")
            logger.warning(f"SESSION_ID={sid} | Test failed → retrying coder node")
            return "retry"

        span.set_attribute("agent.decision", "end")
        logger.info(f"SESSION_ID={sid} | Test passed → workflow complete")
        return "push"


# =========================
# GRAPH
# =========================

def build_orchestrator_graph():
    # print("BUILD GRAPH STARTED")
    builder = StateGraph(OrchestratorState)

    builder.add_node("get_jira_details", get_jira_details_node)
    builder.add_node("planner", planner_node)
    builder.add_node("coder", coder_node)
    builder.add_node("tester", tester_node)
    builder.add_node("push_to_github", push_to_github_node)

    builder.add_edge(START, "get_jira_details")
    builder.add_edge("get_jira_details", "planner")
    builder.add_edge("planner", "coder")
    builder.add_edge("coder", "tester")

    builder.add_conditional_edges(
        "tester",
        should_retry,
        {
            "retry": "coder",
            "push": "push_to_github",
        },
    )

    builder.add_edge("push_to_github", END)

    return builder.compile()


def get_graph():
    return build_orchestrator_graph()


# =========================
# ENTRYPOINT
# =========================

def run_orchestrator(input_text: str, session_id: str = "local-dev-session-default-001"):
    # print("RUN ORCHESTRATOR CALLED")
    graph = get_graph()
    logger.info(f"SESSION_ID={session_id} | Orchestrator starting")

    initial_state = {
        "input": input_text,
        "session_id": session_id,
        # Jira
        "ticket_id": "",
        "ticket_summary": "",
        "jira_context": "",
        # Planner
        "plan": "",
        "plan_score": 0,
        # Coder
        "code": "",
        "code_score": 0,
        # Tester
        "test_passed": False,
        # GitHub
        "pr_url": "",
        "pr_number": 0,
        "github_branch": "",
    }

    result = graph.invoke(initial_state)

    logger.info(
        f"SESSION_ID={session_id} | Workflow complete. "
        f"PR: {result.get('pr_url', 'N/A')}"
    )

    return result
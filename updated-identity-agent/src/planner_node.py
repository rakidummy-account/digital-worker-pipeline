from dotenv import load_dotenv
from typing import TypedDict
import logging
import traceback

from langgraph.graph import StateGraph, START, END
from src.llm import BedrockLLM
from pydantic import BaseModel, Field


# =========================
# ENV + LOGGING SETUP
# =========================

load_dotenv()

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
# LLM INIT
# =========================
def get_llm():
    return BedrockLLM(model_id="openai.gpt-oss-120b-1:0")


# =========================
# PYDANTIC MODEL
# =========================

class reviewResponse(BaseModel):
    review_score: int = Field(description="Integer score between 0 and 10", ge=0, le=10)
    feedback: str = Field(description="Feedback on the plan(if any)")


# =========================
# STATE
# =========================

class PlannerState(TypedDict):
    input: str
    session_id : str

    tasks: str
    services: str
    rag_context: str
    web_search: str
    plan: str

    review_score: int
    review_feedback: str

    retry_count: int


# =========================
# NODES
# =========================

def task_decomposition_node(state: PlannerState) -> PlannerState:
    sid = state.get("session_id", "unknown")    
    logger.info(f"SESSION_ID={sid} | Task decomposition node started")
    llm = get_llm()

    try:
        query = state['input']

        PROMPT = f"""
        You are an AWS Task Decomposition Agent.

        Your job is to analyze a user's query related to AWS infrastructure or services and break it down into clear, actionable tasks required to successfully complete the request.

        Instructions:
        - Understand the user's intent carefully.
        - Decompose the request into step-by-step tasks.
        - Each task should be concise and specific.
        - Focus only on necessary tasks (avoid over-engineering).
        - Ensure the tasks logically lead to successful completion of the user's goal.

        Output Format:
        Return the tasks as a numbered list.
        
        User Query: {query}
        """

        response = llm.invoke(PROMPT)

        state['tasks'] = response.content.strip()

        logger.info("Task decomposition completed")

        return state

    except Exception as e:
        logger.error("Error in task_decomposition_node")
        logger.error(traceback.format_exc())
        raise e


def get_rag_context(state: PlannerState) -> PlannerState:
    sid = state.get("session_id", "unknown")    
    
    logger.info(f"SESSION_ID={sid} | RAG context node started")

    try:
        state["rag_context"] = "Plan properly, do not overenginner things."
        logger.info("RAG context generated")
        return state

    except Exception as e:
        logger.error("Error in get_rag_context")
        logger.error(traceback.format_exc())
        raise e


def get_web_context(state: PlannerState) -> PlannerState:
    sid = state.get("session_id", "unknown")    

    logger.info(f"SESSION_ID={sid} | Web context node started")

    try:
        state['web_search'] = "Amazon Web Services (AWS) is the world’s most comprehensive and broadly adopted cloud platform, offering over 200 fully featured services from global data centers. It provides on-demand, scalable, and secure infrastructure—including compute, storage, databases, and AI—enabling businesses to lower costs and innovate faster without managing physical servers"

        logger.info("Web context generated")

        return state

    except Exception as e:
        logger.error("Error in get_web_context")
        logger.error(traceback.format_exc())
        raise e


def plan_generation_node(state: PlannerState) -> PlannerState:
    sid = state.get("session_id", "unknown")    

    logger.info(f"SESSION_ID={sid} | Plan generation node started")
    llm = get_llm()

    try:
        feedback = state.get("review_feedback", "")

        PROMPT = f"""
        You are a Terraform Planning Agent.

        Your task is to design the structure of the Terraform code (do NOT write the actual code).

        Use:
        - tasks list
        - rag_context
        - web_context

        Output a clear, minimal plan of resources, configurations, and their relationships.
        Avoid over-engineering.
        
        Tasks List: {state['tasks']}
        rag_context: {state['rag_context']}
        web_context : {state['web_search']}
        
        Previous plan feedback(if any): 
        {feedback}
        """

        response = llm.invoke(PROMPT)

        state['plan'] = response.content.strip()

        logger.info("Plan generation completed")

        return state

    except Exception as e:
        logger.error("Error in plan_generation_node")
        logger.error(traceback.format_exc())
        raise e


def plan_review_node(state: PlannerState) -> PlannerState:
    sid = state.get("session_id", "unknown")    

    logger.info(f"SESSION_ID={sid} | Plan review node started")
    llm = get_llm()


    try:
        PROMPT = f"""
        Review the given Terraform plan.
        Plan: 
        {state['plan']}

        Evaluate:
        - correctness
        - completeness
        - security best practices
        - unnecessary complexity
       
        Return STRICT JSON:
        {{
            "review_score": integer BETWEEN 0 AND 10 ONLY,
            "feedback": "string"
        }}
        IMPORTANT:
        - review_score MUST be between 0 and 10
        """

        review: reviewResponse = llm.invoke_structured(PROMPT, reviewResponse)

        if review:
            logger.info(f"Plan review score: {review.review_score}")

            state['review_score'] = review.review_score
            state['review_feedback'] = review.feedback

        else:
            logger.warning("Review parsing failed")

            state['review_score'] = 5
            state['review_feedback'] = "Parsing failed"

        return state

    except Exception as e:
        logger.error("Error in plan_review_node")
        logger.error(traceback.format_exc())
        raise e


# =========================
# RETRY LOGIC
# =========================

def should_retry(state: PlannerState):
    sid = state.get("session_id", "unknown")    

    logger.info(f"SESSION_ID={sid} | Evaluating retry condition")

    threshold = 6
    max_retries = 2

    if state["review_score"] < threshold and state["retry_count"] < max_retries:
        state["retry_count"] += 1
        logger.warning(f"SESSION_ID={sid} | Retrying plan generation")
        return "retry"

    logger.info(f"SESSION_ID={sid} | Plan accepted")
    return "end"


# =========================
# GRAPH BUILDER
# =========================

def build_planner_graph():
    builder = StateGraph(PlannerState)

    builder.add_node("task_decomposition", task_decomposition_node)
    builder.add_node("rag", get_rag_context)
    builder.add_node("web", get_web_context)
    builder.add_node("plan_generation", plan_generation_node)
    builder.add_node("plan_review", plan_review_node)

    builder.add_edge(START, "task_decomposition")
    builder.add_edge("task_decomposition", "rag")
    builder.add_edge("rag", "web")
    builder.add_edge("web", "plan_generation")
    builder.add_edge("plan_generation", "plan_review")

    builder.add_conditional_edges(
        "plan_review",
        should_retry,
        {
            "retry": "plan_generation",
            "end": END
        }
    )

    return builder.compile()


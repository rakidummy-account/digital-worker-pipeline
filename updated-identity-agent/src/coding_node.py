from typing import TypedDict
import logging
import traceback

from langgraph.graph import StateGraph, START, END
from pydantic import BaseModel, Field
from src.llm import BedrockLLM
from dotenv import load_dotenv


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
# PYDANTIC RESPONSE MODEL
# =========================

class CodeReviewResponse(BaseModel):
    review_score: int = Field(ge=0, le=10, description="Score between 0 and 10")
    feedback: str


# =========================
# STATE
# =========================

class CoderState(TypedDict):
    session_id : str
    plan: str
    code: str

    review_score: int
    feedback: str

    retry_count: int


# =========================
# NODES
# =========================

def generate_code_node(state: CoderState) -> CoderState:
    sid = state.get("session_id", "unknown")    

    logger.info(f"SESSION_ID={sid} | Generate code node started")
    llm = get_llm()

    try:
        plan = state.get("plan", "")
        feedback = state.get("feedback", "")

        PROMPT = f"""
        You are a Terraform Code Generation Agent.

        Write Terraform code strictly based on:
        - the given plan
        - previous feedback (if provided)

        Instructions:
        - Do NOT add anything beyond the plan
        - Follow Terraform best practices
        - Keep the code minimal and correct

        Output ONLY the Terraform code.
        
        Plan : {plan}
        
        Feedback(if any) : {feedback}
        """

        response = llm.invoke(PROMPT)

        state['code'] = response.content.strip()

        logger.info("Code generation completed")

        return state

    except Exception as e:
        logger.error("Error in generate_code_node")
        logger.error(traceback.format_exc())
        raise e


def review_code_node(state: CoderState) -> CoderState:
    sid = state.get("session_id", "unknown")    

    logger.info(f"SESSION_ID={sid} | Review code node started")
    llm = get_llm()

    try:
        plan = state.get("plan", "")
        code = state.get("code", "")

        PROMPT = f"""
        Review the given Terraform code based on the provided plan.

        Evaluate:
        - correctness (matches the plan)
        - completeness
        - security best practices
        - syntax and Terraform validity
        - unnecessary complexity

        Return STRICT JSON keys:
        "review_score": int (0–10),
        "feedback": "short, actionable feedback"
        
        plan : {plan}
        
        code : {code}
        """

        review: CodeReviewResponse = llm.invoke_structured(PROMPT, CodeReviewResponse)

        if review:
            state['review_score'] = review.review_score
            state['feedback'] = review.feedback

            logger.info(f"Code review score: {review.review_score}")

        else:
            logger.warning("Review parsing failed")

            state['review_score'] = 5
            state['feedback'] = "Parsing failed"

        return state

    except Exception as e:
        logger.error("Error in review_code_node")
        logger.error(traceback.format_exc())
        raise e


# =========================
# RETRY LOGIC
# =========================

def should_retry(state: CoderState):
    
    sid = state.get("session_id", "unknown")    

    logger.info(f"SESSION_ID={sid} | Evaluating retry condition")

    threshold = 6
    max_retries = 2

    if state["review_score"] < threshold and state["retry_count"] < max_retries:
        state["retry_count"] += 1
        logger.warning(f"SESSION_ID={sid} | Retrying code generation")
        return "retry"

    logger.info(f"SESSION_ID={sid} | Code accepted")
    return "end"


# =========================
# GRAPH BUILDER
# =========================

def build_coder_graph():
    builder = StateGraph(CoderState)

    builder.add_node("generate_code", generate_code_node)
    builder.add_node("review_code", review_code_node)

    builder.add_edge(START, "generate_code")
    builder.add_edge("generate_code", "review_code")

    builder.add_conditional_edges(
        "review_code",
        should_retry,
        {
            "retry": "generate_code",
            "end": END
        }
    )

    return builder.compile()



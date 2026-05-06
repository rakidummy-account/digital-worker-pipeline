from typing import TypedDict
import logging
import traceback

from langgraph.graph import StateGraph, START, END


# =========================
# LOGGING SETUP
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

class TestingState(TypedDict):
    session_id : str
    plan: str
    code: str

    test_passed: bool


# =========================
# NODE
# =========================

def run_tests_node(state: TestingState) -> TestingState:
    sid = state.get("session_id", "unknown")    

    logger.info(f"SESSION_ID={sid} | Testing node started")

    try:
        # Simulated testing
        state["test_passed"] = True

        logger.info(f"SESSION_ID={sid} | Testing completed successfully (simulated pass)")

        return state

    except Exception as e:
        logger.error("Error in run_tests_node")
        logger.error(traceback.format_exc())
        raise e


# =========================
# GRAPH BUILDER
# =========================

def build_testing_graph():
    builder = StateGraph(TestingState)

    builder.add_node("run_tests", run_tests_node)

    builder.add_edge(START, "run_tests")
    builder.add_edge("run_tests", END)

    return builder.compile()


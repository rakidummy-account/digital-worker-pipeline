"""
Pydantic schemas for the Orchestrator Agent.

NextAction
----------
Structured output produced by the Orchestrator node.
The LLM returns this to tell the main graph which agent to invoke next.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class NextAction(BaseModel):
    """Orchestrator decision on which agent to invoke next."""

    next_agent: Literal["plan", "codegen", "validate", "end"] = Field(
        ...,
        description=(
            "Which agent to invoke next: "
            "'plan' = run the planning subgraph, "
            "'codegen' = run the code generation agent, "
            "'validate' = run the validation agent, "
            "'end' = terminate the workflow."
        ),
    )
    reason: str = Field(
        ...,
        description="Brief explanation of why this next action was chosen.",
    )

"""
Pydantic schemas for the Planner Agent.

Covers:
  - Input (parsed from S3 input.json)
  - Plan & PlanStep (planner LLM output)
  - ToDo tracking (middleware state)
  - Reviewer output (reviewer LLM output)
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Configuration constants
# ---------------------------------------------------------------------------

REVIEWER_APPROVAL_THRESHOLD: int = 80
MAX_PLANNER_RETRIES: int = 5


# ---------------------------------------------------------------------------
# Input schema (mirrors sessions/{jira_ticket_id}/input.json)
# ---------------------------------------------------------------------------


class PlannerInput(BaseModel):
    """Structured representation of the Jira infrastructure request stored in S3."""

    jira_ticket_id: str = Field(
        ...,
        description="Unique Jira ticket ID, e.g. 'INFRA-1234'.",
    )
    title: str = Field(
        ...,
        description="Short title of the infrastructure request.",
    )
    description: str = Field(
        ...,
        description="Full description of what infrastructure needs to be provisioned.",
    )
    requester: str = Field(
        ...,
        description="Name or email of the person who raised the ticket.",
    )
    priority: str = Field(
        default="medium",
        description="Ticket priority: low | medium | high | critical.",
    )
    context: Optional[str] = Field(
        default=None,
        description="Optional additional context (environment, constraints, links).",
    )


# ---------------------------------------------------------------------------
# Plan schemas (planner LLM structured output)
# ---------------------------------------------------------------------------


class TerraformPlanStep(BaseModel):
    """A single atomic step in the Terraform provisioning plan."""

    id: str = Field(
        ...,
        description="Short unique identifier for this step, e.g. 'step_01'.",
    )
    name: str = Field(
        ...,
        description="Human-readable name of the step.",
    )
    resource_type: str = Field(
        ...,
        description=(
            "Terraform resource type to be created/modified, "
            "e.g. 'aws_vpc', 'aws_s3_bucket', 'aws_iam_role'."
        ),
    )
    description: str = Field(
        ...,
        description="What this step does and why it is required.",
    )
    dependencies: List[str] = Field(
        default_factory=list,
        description=(
            "List of step IDs that must complete before this step, "
            "expressed as step 'id' values."
        ),
    )
    terraform_hint: Optional[str] = Field(
        default=None,
        description=(
            "Optional hint about key Terraform arguments, module names, "
            "or configuration notes for the CodeGen agent."
        ),
    )


class Plan(BaseModel):
    """Complete Terraform provisioning plan produced by the Planner node."""

    jira_ticket_id: str = Field(
        ...,
        description="Jira ticket ID this plan addresses.",
    )
    title: str = Field(
        ...,
        description="Title summarising the plan.",
    )
    steps: List[TerraformPlanStep] = Field(
        ...,
        description="Ordered list of plan steps; execution follows dependency order.",
    )
    version: int = Field(
        default=1,
        description="Plan version number, incremented on each Planner retry.",
    )
    generated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC timestamp when this plan was generated.",
    )
    planner_notes: Optional[str] = Field(
        default=None,
        description="Free-form notes from the Planner about assumptions or risks.",
    )


# ---------------------------------------------------------------------------
# ToDo middleware schemas
# ---------------------------------------------------------------------------


class ToDoStatus(str, Enum):
    """Lifecycle states for a ToDo task item."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"


class ToDoItem(BaseModel):
    """A single tracked task managed by the ToDo middleware."""

    id: str = Field(
        ...,
        description="Unique ID for this ToDo item, e.g. 'todo_planner_node_001'.",
    )
    task_name: str = Field(
        ...,
        description="Human-readable name of the task being tracked.",
    )
    node_name: str = Field(
        ...,
        description="Name of the LangGraph node that owns this task.",
    )
    status: ToDoStatus = Field(
        default=ToDoStatus.PENDING,
        description="Current lifecycle status of the task.",
    )
    error_message: Optional[str] = Field(
        default=None,
        description="Error details if the task failed.",
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
    )
    completed_at: Optional[datetime] = Field(
        default=None,
        description="UTC timestamp when the task reached COMPLETED or FAILED.",
    )

    def mark_in_progress(self) -> "ToDoItem":
        return self.model_copy(update={"status": ToDoStatus.IN_PROGRESS})

    def mark_completed(self) -> "ToDoItem":
        return self.model_copy(
            update={
                "status": ToDoStatus.COMPLETED,
                "completed_at": datetime.now(timezone.utc),
            }
        )

    def mark_failed(self, error: str) -> "ToDoItem":
        return self.model_copy(
            update={
                "status": ToDoStatus.FAILED,
                "error_message": error,
                "completed_at": datetime.now(timezone.utc),
            }
        )


# ---------------------------------------------------------------------------
# Reviewer schemas
# ---------------------------------------------------------------------------


class ReviewerOutput(BaseModel):
    """Structured output produced by the Reviewer node."""

    score: int = Field(
        ...,
        ge=0,
        le=100,
        description=(
            "Quality score from 0 to 100. A score >= "
            f"{REVIEWER_APPROVAL_THRESHOLD} means the plan is approved."
        ),
    )
    feedback: str = Field(
        ...,
        description=(
            "Detailed feedback explaining the score. "
            "If score < threshold, must describe what needs to be fixed."
        ),
    )
    approved: bool = Field(
        ...,
        description=(
            f"True if score >= {REVIEWER_APPROVAL_THRESHOLD}, otherwise False."
        ),
    )
    reviewed_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC timestamp when the review was completed.",
    )

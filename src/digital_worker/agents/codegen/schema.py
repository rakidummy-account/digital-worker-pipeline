"""
Pydantic schemas for the CodeGen Agent.

CodegenOutput
-------------
Structured summary of the code generation run stored in state.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional

from pydantic import BaseModel, Field


class CodegenOutput(BaseModel):
    """Result produced by the CodeGen agent after Terraform file generation."""

    files_created: List[str] = Field(
        default_factory=list,
        description="Relative paths of all files written by the agent.",
    )
    generated_output_dir: str = Field(
        ...,
        description="Root directory where Terraform files were written.",
    )
    generated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC timestamp when code generation completed.",
    )
    summary: Optional[str] = Field(
        default=None,
        description="Agent-provided summary of what was generated.",
    )

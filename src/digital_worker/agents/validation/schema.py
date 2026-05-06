"""
Pydantic schemas for the Validation Agent.

ValidationOutput
-----------------
Structured result of a validation run stored in state.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional

from pydantic import BaseModel, Field

MAX_VALIDATION_RETRIES: int = 1


class ValidationOutput(BaseModel):
    """Result produced by the Validation Agent after checking generated Terraform."""

    passed: bool = Field(
        ...,
        description="True if all validation checks passed, False otherwise.",
    )
    error_count: int = Field(
        default=0,
        description="Number of errors found during validation.",
    )
    errors: List[str] = Field(
        default_factory=list,
        description="List of error descriptions found during validation.",
    )
    patches_parsed: int = Field(
        default=0,
        description="Number of patch blocks parsed from the agent response.",
    )
    patches_applied: Dict[str, List[str]] = Field(
        default_factory=dict,
        description="Map of file path to list of patch outcomes (✓ applied / ✗ failed).",
    )
    ok_count: int = Field(
        default=0,
        description="Number of patches successfully applied.",
    )
    fail_count: int = Field(
        default=0,
        description="Number of patches that failed to apply.",
    )
    validation_version: int = Field(
        default=0,
        description="Which codegen version was validated (maps to v{N}/ folder).",
    )
    s3_uri: Optional[str] = Field(
        default=None,
        description="S3 URI where the validation result JSON was stored.",
    )
    validated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC timestamp when validation completed.",
    )
    summary: Optional[str] = Field(
        default=None,
        description="Agent-provided summary of validation results.",
    )

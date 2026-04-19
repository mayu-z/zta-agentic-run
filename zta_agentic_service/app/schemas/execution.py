"""
Pydantic v2 schemas for workflow execution.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.db.enums import ExecutionState, PersonaType


# ═══════════════════════════════════════════════════════════════════════
# Requests
# ═══════════════════════════════════════════════════════════════════════

class ExecuteRequest(BaseModel):
    """Incoming request to execute a workflow (POST /execute)."""

    tenant_id: uuid.UUID
    persona: PersonaType
    query: str = Field(..., min_length=1, max_length=4096)
    metadata: dict = Field(default_factory=dict)
    confirmed: bool = False


class ConfirmRequest(BaseModel):
    """Request to confirm a pending risky action (POST /confirm)."""

    confirmation_token: uuid.UUID


# ═══════════════════════════════════════════════════════════════════════
# Responses
# ═══════════════════════════════════════════════════════════════════════

class ExecuteResponse(BaseModel):
    """API response returned after execution completes or pauses."""

    execution_id: uuid.UUID
    state: ExecutionState
    output_summary: str = ""
    data: dict = Field(default_factory=dict)
    requires_confirmation: bool = False
    confirmation_token: uuid.UUID | None = None
    trace_id: str = ""
    timestamp: datetime | None = None


class StepStatusResponse(BaseModel):
    """Status of a single execution step."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    step_name: str
    step_index: int
    state: ExecutionState
    started_at: datetime
    completed_at: datetime | None = None
    duration_ms: int | None = None
    retried: bool = False
    retry_count: int = 0
    error_detail: str | None = None


class ExecutionStatusResponse(BaseModel):
    """Full execution status with step-level detail."""

    model_config = {"from_attributes": True}

    execution_id: uuid.UUID
    tenant_id: uuid.UUID
    agent_id: str
    persona: PersonaType
    state: ExecutionState
    chain_depth: int = 0
    output_summary: str | None = None
    error_detail: str | None = None
    started_at: datetime
    completed_at: datetime | None = None
    duration_ms: int | None = None
    steps: list[StepStatusResponse] = Field(default_factory=list)


# ═══════════════════════════════════════════════════════════════════════
# Internal context (used across services / handlers)
# ═══════════════════════════════════════════════════════════════════════

class ExecutionContext(BaseModel):
    """
    Immutable context built at the start of each execution.
    Passed to handlers, invariant checks, and audit logging.
    """

    execution_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    tenant_id: uuid.UUID
    persona: PersonaType
    query: str
    config_version_id: uuid.UUID
    definition_version_id: uuid.UUID | None = None
    chain_depth: int = 0
    confirmed: bool = False
    metadata: dict = Field(default_factory=dict)


class HandlerResult(BaseModel):
    """Standardised output from every handler's execute() method."""

    success: bool
    output_summary: str = ""
    data: dict = Field(default_factory=dict)
    next_action: str | None = None
    requires_confirmation: bool = False
    audit_payload: dict = Field(default_factory=dict)


# ── Backward-compat aliases ──────────────────────────────────────────

# Phase 1 routes used ExecutionRequest; keep alias
ExecutionRequest = ExecuteRequest
ExecutionResponse = ExecuteResponse

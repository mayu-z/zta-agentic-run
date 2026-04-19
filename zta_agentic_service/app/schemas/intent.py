"""
Pydantic v2 schemas for intent resolution.
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field

from app.db.enums import PersonaType


# ── Request ───────────────────────────────────────────────────────────

class IntentRequest(BaseModel):
    """Input to the intent resolver."""

    tenant_id: uuid.UUID
    persona: PersonaType
    query: str = Field(..., min_length=1, max_length=4096)
    metadata: dict = Field(default_factory=dict)


# ── Candidate ─────────────────────────────────────────────────────────

class CandidateAgent(BaseModel):
    """A single candidate agent matched during intent resolution."""

    agent_id: str
    score: float = Field(ge=0.0, le=1.0)
    score_breakdown: dict = Field(default_factory=dict)


# ── Result ────────────────────────────────────────────────────────────

class IntentResolutionResult(BaseModel):
    """
    Full output of the intent resolver.
    Contains the winning agent plus all scored candidates.
    """

    agent_id: str
    confidence: float = Field(ge=0.0, le=1.0)
    resolution_method: str = "keyword"
    candidates: list[CandidateAgent] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)


# ── Backward-compat alias ────────────────────────────────────────────
ResolvedIntent = IntentResolutionResult

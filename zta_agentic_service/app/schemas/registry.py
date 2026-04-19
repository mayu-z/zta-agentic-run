"""
Pydantic v2 schemas for agent registry management.

Covers both levels of config:
  LEVEL 1 — AgentDefinition (system/global)
  LEVEL 2 — TenantAgentConfig (per-tenant)
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.db.enums import (
    AgentStatus,
    ConfigVersionStatus,
    PersonaType,
    RollbackStrategy,
)


# ═══════════════════════════════════════════════════════════════════════
# LEVEL 1 — Agent Definitions (global / system)
# ═══════════════════════════════════════════════════════════════════════

class AgentDefinitionSchema(BaseModel):
    """Full agent definition response."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    agent_id: str
    agent_name: str
    description: str | None = None
    template_type: str
    status: AgentStatus
    handler_class: str
    allowed_personas: list[str]
    requires_confirmation: bool
    requires_approval: bool
    is_risky: bool
    approval_sla_hours: int
    rollback_strategy: RollbackStrategy
    schema_version: str
    template_config: dict = Field(default_factory=dict)
    template_schema_version: str = "1.0"
    active_version_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime
    created_by: uuid.UUID | None = None


class AgentDefinitionSummary(BaseModel):
    """Compact list-view for agent definitions."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    agent_id: str
    agent_name: str
    status: AgentStatus
    template_type: str
    is_risky: bool
    requires_confirmation: bool
    schema_version: str
    template_schema_version: str = "1.0"


# ═══════════════════════════════════════════════════════════════════════
# LEVEL 2 — Tenant Agent Config (per-tenant)
# ═══════════════════════════════════════════════════════════════════════

class TenantAgentConfigSchema(BaseModel):
    """Full tenant agent config response."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    tenant_id: uuid.UUID
    agent_definition_id: uuid.UUID
    agent_id: str
    is_enabled: bool
    active_version_id: uuid.UUID | None = None
    custom_approval_sla_hours: int | None = None
    custom_allowed_personas: list[str] | None = None
    submit_api_allowlist: list[str]
    created_at: datetime
    updated_at: datetime
    updated_by: uuid.UUID | None = None


class TenantConfigVersionSchema(BaseModel):
    """Version history item for a tenant config."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    tenant_config_id: uuid.UUID
    tenant_id: uuid.UUID
    agent_id: str
    version_number: int
    status: ConfigVersionStatus
    config_snapshot: dict
    published_at: datetime | None = None
    published_by: uuid.UUID | None = None
    rollback_from: uuid.UUID | None = None
    created_at: datetime


# ── Requests ──────────────────────────────────────────────────────────

class PublishRequest(BaseModel):
    """Request to publish a config version."""

    actor_user_id: uuid.UUID


class RollbackRequest(BaseModel):
    """Request to rollback to a previous version."""

    actor_user_id: uuid.UUID
    target_version: int | None = None


class TemplateValidateRequest(BaseModel):
    """Validate an incoming template payload."""

    template: dict = Field(default_factory=dict)


class TemplateUpdateRequest(BaseModel):
    """Save a template into draft versions after validation."""

    template: dict = Field(default_factory=dict)
    actor_user_id: uuid.UUID


class ValidationResultSchema(BaseModel):
    """Template validation result contract."""

    valid: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


# ── Backward-compat aliases (Phase 1 routes used these) ──────────────

class AgentConfigCreate(BaseModel):
    """Schema for registering a new agent configuration."""

    agent_id: str = Field(..., min_length=1, max_length=128)
    agent_name: str = Field(..., min_length=1, max_length=255)
    version: str = "1.0.0"
    status: AgentStatus = AgentStatus.DRAFT
    handler_class: str = Field(..., min_length=1, max_length=255)
    allowed_personas: list[PersonaType] = Field(default_factory=list)
    requires_confirmation: bool = False
    requires_approval: bool = False
    is_risky: bool = False
    config_payload: dict = Field(default_factory=dict)
    rollback_strategy: RollbackStrategy = RollbackStrategy.NONE


class AgentConfigRead(BaseModel):
    """Schema for reading an agent configuration from the registry."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    tenant_id: uuid.UUID
    agent_id: str
    agent_name: str
    version: str = "1.0.0"
    status: AgentStatus
    handler_class: str
    allowed_personas: list[str]
    requires_confirmation: bool
    requires_approval: bool
    is_risky: bool
    config_payload: dict = Field(default_factory=dict)
    rollback_strategy: str = "none"
    created_at: datetime
    updated_at: datetime


class AgentConfigUpdate(BaseModel):
    """Schema for updating an existing agent configuration."""

    agent_name: str | None = None
    version: str | None = None
    status: AgentStatus | None = None
    allowed_personas: list[PersonaType] | None = None
    requires_confirmation: bool | None = None
    requires_approval: bool | None = None
    is_risky: bool | None = None
    config_payload: dict | None = None
    rollback_strategy: RollbackStrategy | None = None

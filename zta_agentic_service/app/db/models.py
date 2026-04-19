"""
SQLAlchemy 2.0 ORM models for ZTA Agentic Service.

Two-level config architecture:
  LEVEL 1 — agent_definitions + agent_definition_versions  (global / platform)
  LEVEL 2 — tenant_agent_configs + tenant_config_versions   (per-tenant)

Every table that stores tenant data has a non-null, indexed tenant_id column
to enforce INVARIANT_TENANT_ISOLATION at the data layer.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.db.enums import (
    AgentStatus,
    ConfigVersionStatus,
    ExecutionState,
    PersonaType,
    RollbackStrategy,
)


# ═══════════════════════════════════════════════════════════════════════
# Base
# ═══════════════════════════════════════════════════════════════════════

class Base(DeclarativeBase):
    """Shared declarative base for all models."""
    pass


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ═══════════════════════════════════════════════════════════════════════
# TABLE 1: agent_definitions  (LEVEL 1 — global)
# ═══════════════════════════════════════════════════════════════════════

class AgentDefinition(Base):
    __tablename__ = "agent_definitions"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    agent_id: Mapped[str] = mapped_column(
        String(100), unique=True, nullable=False, index=True
    )
    agent_name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    template_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    status: Mapped[AgentStatus] = mapped_column(
        default=AgentStatus.DRAFT, nullable=False, index=True
    )
    handler_class: Mapped[str] = mapped_column(String(200), nullable=False)
    allowed_personas: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    requires_confirmation: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    requires_approval: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    is_risky: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    approval_sla_hours: Mapped[int] = mapped_column(
        Integer, nullable=False, default=4
    )
    rollback_strategy: Mapped[RollbackStrategy] = mapped_column(
        default=RollbackStrategy.NONE, nullable=False
    )
    schema_version: Mapped[str] = mapped_column(
        String(20), nullable=False, default="1.0"
    )
    template_config: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    template_schema_version: Mapped[str] = mapped_column(
        String(10), nullable=False, default="1.0", server_default="1.0"
    )
    active_version_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("agent_definition_versions.id", use_alter=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=_utcnow
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )

    # relationships
    versions: Mapped[list["AgentDefinitionVersion"]] = relationship(
        back_populates="agent_definition",
        foreign_keys="AgentDefinitionVersion.agent_definition_id",
    )
    tenant_configs: Mapped[list["TenantAgentConfig"]] = relationship(
        back_populates="agent_definition"
    )

    def __repr__(self) -> str:
        return (
            f"<AgentDefinition agent_id={self.agent_id!r} "
            f"status={self.status!r} template_type={self.template_type!r}>"
        )


# ═══════════════════════════════════════════════════════════════════════
# TABLE 2: agent_definition_versions  (LEVEL 1 — immutable history)
# ═══════════════════════════════════════════════════════════════════════

class AgentDefinitionVersion(Base):
    __tablename__ = "agent_definition_versions"

    __table_args__ = (
        UniqueConstraint(
            "agent_definition_id", "version_number",
            name="uq_agent_def_version",
        ),
        Index("ix_agent_def_ver_published_at", "published_at", postgresql_ops={"published_at": "DESC NULLS LAST"}),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    agent_definition_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("agent_definitions.id"),
        nullable=False,
        index=True,
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[ConfigVersionStatus] = mapped_column(
        default=ConfigVersionStatus.DRAFT, nullable=False, index=True
    )
    config_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    published_by: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )
    rollback_from: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("agent_definition_versions.id"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # relationships
    agent_definition: Mapped["AgentDefinition"] = relationship(
        back_populates="versions",
        foreign_keys=[agent_definition_id],
    )

    def __repr__(self) -> str:
        return (
            f"<AgentDefinitionVersion def_id={self.agent_definition_id!r} "
            f"v={self.version_number} status={self.status!r}>"
        )


# ═══════════════════════════════════════════════════════════════════════
# TABLE 3: tenant_agent_configs  (LEVEL 2 — per-tenant)
# ═══════════════════════════════════════════════════════════════════════

class TenantAgentConfig(Base):
    __tablename__ = "tenant_agent_configs"

    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "agent_definition_id",
            name="uq_tenant_agent_def",
        ),
        Index("ix_tac_tenant_enabled", "tenant_id", "is_enabled"),
        Index("ix_tac_tenant_agent", "tenant_id", "agent_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, index=True
    )
    agent_definition_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("agent_definitions.id"),
        nullable=False,
    )
    agent_id: Mapped[str] = mapped_column(
        String(100), nullable=False, index=True
    )
    is_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, index=True
    )
    active_version_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenant_config_versions.id", use_alter=True),
        nullable=True,
    )
    custom_approval_sla_hours: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    custom_allowed_personas: Mapped[list | None] = mapped_column(
        JSONB, nullable=True
    )
    submit_api_allowlist: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=_utcnow
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )

    # relationships
    agent_definition: Mapped["AgentDefinition"] = relationship(
        back_populates="tenant_configs"
    )
    config_versions: Mapped[list["TenantConfigVersion"]] = relationship(
        back_populates="tenant_config",
        foreign_keys="TenantConfigVersion.tenant_config_id",
    )

    def __repr__(self) -> str:
        return (
            f"<TenantAgentConfig tenant={self.tenant_id!r} "
            f"agent_id={self.agent_id!r} enabled={self.is_enabled}>"
        )


# ═══════════════════════════════════════════════════════════════════════
# TABLE 4: tenant_config_versions  (LEVEL 2 — immutable history)
# ═══════════════════════════════════════════════════════════════════════

class TenantConfigVersion(Base):
    __tablename__ = "tenant_config_versions"

    __table_args__ = (
        UniqueConstraint(
            "tenant_config_id", "version_number",
            name="uq_tenant_config_version",
        ),
        Index(
            "ix_tcv_tenant_agent_status",
            "tenant_id", "agent_id", "status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    tenant_config_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenant_agent_configs.id"),
        nullable=False,
        index=True,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, index=True
    )
    agent_id: Mapped[str] = mapped_column(
        String(100), nullable=False, index=True
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[ConfigVersionStatus] = mapped_column(
        default=ConfigVersionStatus.DRAFT, nullable=False, index=True
    )
    config_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    published_by: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )
    rollback_from: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenant_config_versions.id"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # relationships
    tenant_config: Mapped["TenantAgentConfig"] = relationship(
        back_populates="config_versions",
        foreign_keys=[tenant_config_id],
    )

    def __repr__(self) -> str:
        return (
            f"<TenantConfigVersion tenant={self.tenant_id!r} "
            f"agent_id={self.agent_id!r} v={self.version_number} "
            f"status={self.status!r}>"
        )


# ═══════════════════════════════════════════════════════════════════════
# TABLE 5: agent_executions
# ═══════════════════════════════════════════════════════════════════════

class AgentExecution(Base):
    __tablename__ = "agent_executions"

    __table_args__ = (
        Index("ix_exec_tenant_state", "tenant_id", "state"),
        Index(
            "ix_exec_tenant_agent_started",
            "tenant_id", "agent_id",
            postgresql_ops={"started_at": "DESC"},
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, index=True
    )
    agent_id: Mapped[str] = mapped_column(
        String(100), nullable=False, index=True
    )
    persona: Mapped[PersonaType] = mapped_column(nullable=False, index=True)
    query: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[ExecutionState] = mapped_column(
        default=ExecutionState.INIT, nullable=False, index=True
    )
    chain_depth: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    config_version_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenant_config_versions.id"),
        nullable=False,
    )
    definition_version_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("agent_definition_versions.id"),
        nullable=False,
    )
    input_payload: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    output_payload: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    output_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    confirmation_token: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # relationships
    steps: Mapped[list["ExecutionStep"]] = relationship(back_populates="execution")
    audit_logs: Mapped[list["ExecutionAuditLog"]] = relationship(
        back_populates="execution"
    )

    def __repr__(self) -> str:
        return (
            f"<AgentExecution id={self.id!r} agent_id={self.agent_id!r} "
            f"state={self.state!r} tenant={self.tenant_id!r}>"
        )


# ═══════════════════════════════════════════════════════════════════════
# TABLE 6: execution_steps
# ═══════════════════════════════════════════════════════════════════════

class ExecutionStep(Base):
    __tablename__ = "execution_steps"

    __table_args__ = (
        UniqueConstraint(
            "execution_id", "step_index",
            name="uq_exec_step_index",
        ),
        Index("ix_step_exec_index", "execution_id", "step_index"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    execution_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("agent_executions.id"),
        nullable=False,
        index=True,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, index=True
    )
    step_name: Mapped[str] = mapped_column(String(200), nullable=False)
    step_index: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[ExecutionState] = mapped_column(nullable=False, index=True)
    input_snapshot: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    output_snapshot: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retried: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # relationships
    execution: Mapped["AgentExecution"] = relationship(back_populates="steps")

    def __repr__(self) -> str:
        return (
            f"<ExecutionStep exec={self.execution_id!r} "
            f"step={self.step_name!r} idx={self.step_index} "
            f"state={self.state!r}>"
        )


# ═══════════════════════════════════════════════════════════════════════
# TABLE 7: execution_audit_log  (append-only, immutable)
# ═══════════════════════════════════════════════════════════════════════

class ExecutionAuditLog(Base):
    __tablename__ = "execution_audit_log"

    __table_args__ = (
        # DB-level immutability: prevent UPDATE and DELETE via check
        # constraint + application-level trigger (constraint name used
        # as marker; actual enforcement via DB rule created in migration).
        Index("ix_audit_tenant_exec", "tenant_id", "execution_id"),
        Index(
            "ix_audit_created_at_desc", "created_at",
            postgresql_ops={"created_at": "DESC"},
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    execution_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("agent_executions.id"),
        nullable=False,
        index=True,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, index=True
    )
    step_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    actor: Mapped[str] = mapped_column(String(200), nullable=False)
    event_type: Mapped[str] = mapped_column(
        String(100), nullable=False, index=True
    )
    outcome: Mapped[str] = mapped_column(String(50), nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    detail: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # relationships
    execution: Mapped["AgentExecution"] = relationship(back_populates="audit_logs")

    def __repr__(self) -> str:
        return (
            f"<ExecutionAuditLog exec={self.execution_id!r} "
            f"event={self.event_type!r} outcome={self.outcome!r}>"
        )


# ═══════════════════════════════════════════════════════════════════════
# TABLE 8: agent_trigger_rules
# ═══════════════════════════════════════════════════════════════════════

class AgentTriggerRule(Base):
    __tablename__ = "agent_trigger_rules"

    __table_args__ = (
        Index("ix_trigger_tenant_active", "tenant_id", "is_active"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, index=True
    )
    agent_id: Mapped[str] = mapped_column(
        String(100), nullable=False, index=True
    )
    trigger_type: Mapped[str] = mapped_column(
        String(50), nullable=False, index=True
    )
    trigger_config: Mapped[dict] = mapped_column(JSONB, nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=_utcnow
    )

    def __repr__(self) -> str:
        return (
            f"<AgentTriggerRule tenant={self.tenant_id!r} "
            f"agent_id={self.agent_id!r} type={self.trigger_type!r} "
            f"active={self.is_active}>"
        )


# ═══════════════════════════════════════════════════════════════════════
# TABLE 9: sensitive_access_events
# ═══════════════════════════════════════════════════════════════════════

class SensitiveAccessEvent(Base):
    __tablename__ = "sensitive_access_events"

    __table_args__ = (
        Index(
            "ix_sae_tenant_persona_accessed",
            "tenant_id", "accessor_persona",
            postgresql_ops={"accessed_at": "DESC"},
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, index=True
    )
    execution_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("agent_executions.id"),
        nullable=True,
    )
    accessor_persona: Mapped[PersonaType] = mapped_column(
        nullable=False, index=True
    )
    accessed_field_type: Mapped[str] = mapped_column(
        String(100), nullable=False, index=True
    )
    access_context: Mapped[str | None] = mapped_column(
        String(200), nullable=True
    )
    anomaly_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    flagged: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, index=True
    )
    accessed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )

    def __repr__(self) -> str:
        return (
            f"<SensitiveAccessEvent tenant={self.tenant_id!r} "
            f"field={self.accessed_field_type!r} "
            f"flagged={self.flagged}>"
        )


# ═══════════════════════════════════════════════════════════════════════
# TABLE 10: action_registry  (Phase 6 — action templates)
# ═══════════════════════════════════════════════════════════════════════

class ActionRegistry(Base):
    __tablename__ = "action_registry"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    action_id: Mapped[str] = mapped_column(
        String(100), unique=True, nullable=False, index=True
    )
    action_name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    category: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    required_permissions: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    requires_approval: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    requires_confirmation: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    approval_sla_hours: Mapped[int] = mapped_column(
        Integer, nullable=False, default=4
    )
    rollback_strategy: Mapped[str] = mapped_column(
        String(50), nullable=False, default="none"
    )
    dry_run_supported: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
    ticketing_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    template_config: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    template_schema_version: Mapped[str] = mapped_column(
        String(10), nullable=False, default="1.0", server_default="1.0"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=_utcnow
    )

    def __repr__(self) -> str:
        return (
            f"<ActionRegistry action_id={self.action_id!r} "
            f"category={self.category!r} active={self.is_active}>"
        )


# ═══════════════════════════════════════════════════════════════════════
# TABLE 11: action_executions  (Phase 6 — action execution tracking)
# ═══════════════════════════════════════════════════════════════════════

class ActionExecution(Base):
    __tablename__ = "action_executions"

    __table_args__ = (
        Index("ix_actexec_tenant_action", "tenant_id", "action_id"),
        Index("ix_actexec_tenant_state", "tenant_id", "state"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, index=True
    )
    action_id: Mapped[str] = mapped_column(
        String(100), nullable=False, index=True
    )
    triggered_by: Mapped[str] = mapped_column(
        String(20), nullable=False
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )
    state: Mapped[str] = mapped_column(
        String(30), nullable=False, default="init", index=True
    )
    dry_run: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    input_payload: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    preview_payload: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    result_payload: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    output_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    ticket_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    rollback_available: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    rolled_back_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # relationships
    audit_logs: Mapped[list["ActionAuditLog"]] = relationship(
        back_populates="action_execution"
    )

    def __repr__(self) -> str:
        return (
            f"<ActionExecution id={self.id!r} action_id={self.action_id!r} "
            f"state={self.state!r} tenant={self.tenant_id!r}>"
        )


# ═══════════════════════════════════════════════════════════════════════
# TABLE 12: action_audit_log  (Phase 6 — append-only, immutable)
# ═══════════════════════════════════════════════════════════════════════

class ActionAuditLog(Base):
    __tablename__ = "action_audit_log"

    __table_args__ = (
        Index("ix_action_audit_tenant_exec", "tenant_id", "action_execution_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    action_execution_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("action_executions.id"),
        nullable=False,
        index=True,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, index=True
    )
    step_name: Mapped[str] = mapped_column(String(200), nullable=False)
    actor: Mapped[str] = mapped_column(String(200), nullable=False)
    event_type: Mapped[str] = mapped_column(
        String(100), nullable=False, index=True
    )
    outcome: Mapped[str] = mapped_column(String(50), nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    detail: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # relationships
    action_execution: Mapped["ActionExecution"] = relationship(
        back_populates="audit_logs"
    )

    def __repr__(self) -> str:
        return (
            f"<ActionAuditLog exec={self.action_execution_id!r} "
            f"event={self.event_type!r} outcome={self.outcome!r}>"
        )


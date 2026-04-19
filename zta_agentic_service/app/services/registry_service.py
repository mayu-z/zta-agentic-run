"""
Registry Service — the librarian of the ZTA Agentic Service.

Two-level config architecture:
  LEVEL 1: Agent Definitions (system/global)  → /system/agents
  LEVEL 2: Tenant Agent Configs (per-tenant)  → /admin/agents

Sections:
  A — Agent Lookup Methods  (called by intent_resolver, executor)
  B — Admin Lifecycle        (tenant-level CRUD + publish/rollback)
  C — System Lifecycle       (global-level CRUD + publish/rollback)
  D — Cache Integration      (Redis wrappers around hot-path lookups)
"""

from __future__ import annotations

import hashlib
import json
import inspect
import uuid
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import and_, case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.core.logging import get_logger
from app.db.enums import AgentStatus, ConfigVersionStatus, ExecutionState, PersonaType
from app.db.models import (
    AgentDefinition,
    AgentDefinitionVersion,
    AgentExecution,
    ExecutionAuditLog,
    TenantAgentConfig,
    TenantConfigVersion,
)
from app.schemas.registry import (
    AgentDefinitionSchema,
    AgentDefinitionSummary,
    TenantAgentConfigSchema,
    TenantConfigVersionSchema,
)
from app.services import cache as cache_svc
from app.services.template_validator import template_validator

logger = get_logger(__name__)


# ═══════════════════════════════════════════════════════════════════════
# A — Agent Lookup Methods
# ═══════════════════════════════════════════════════════════════════════


async def get_enabled_agents_for_tenant(
    db: AsyncSession,
    tenant_id: UUID,
    persona: PersonaType | None = None,
) -> list[AgentDefinition]:
    """
    THE most critical method. Called by intent_resolver on every /execute.

    Query logic:
      1. JOIN agent_definitions + tenant_agent_configs
      2. WHERE tenant_agent_configs.tenant_id = :tenant_id
      3. AND tenant_agent_configs.is_enabled = true
      4. AND tenant_agent_configs.active_version_id IS NOT NULL
      5. AND agent_definitions.status IN ('active', 'beta')
      6. AND agent_definitions.active_version_id IS NOT NULL
      7. IF persona: AND :persona IN allowed_personas (JSONB)

    Never raises — returns empty list on any DB error (logs the error).
    """
    try:
        stmt = (
            select(AgentDefinition)
            .join(
                TenantAgentConfig,
                AgentDefinition.id == TenantAgentConfig.agent_definition_id,
            )
            .where(
                TenantAgentConfig.tenant_id == tenant_id,
                TenantAgentConfig.is_enabled.is_(True),
                TenantAgentConfig.active_version_id.isnot(None),
                AgentDefinition.status.in_([AgentStatus.ACTIVE, AgentStatus.BETA]),
                AgentDefinition.active_version_id.isnot(None),
            )
        )

        if persona is not None:
            # JSONB array contains check: '["staff"]' @> '"staff"'
            stmt = stmt.where(
                AgentDefinition.allowed_personas.op("@>")(
                    json.dumps([persona.value])
                )
            )

        result = await db.execute(stmt)
        agents = list(result.scalars().all())

        logger.debug(
            "registry_enabled_agents_fetched",
            extra={
                "detail": {
                    "tenant_id": str(tenant_id),
                    "persona": persona.value if persona else None,
                    "candidate_count": len(agents),
                }
            },
        )
        return agents

    except Exception as exc:
        logger.error(
            "registry_enabled_agents_error",
            extra={
                "detail": {
                    "tenant_id": str(tenant_id),
                    "error": str(exc),
                }
            },
        )
        return []


async def get_agent_by_id(
    db: AsyncSession,
    agent_id: str,
    tenant_id: UUID,
) -> AgentDefinition | None:
    """
    Fetch a single agent definition by agent_id.
    Verifies tenant has an enabled config with a published version.
    Returns None if not found or not enabled for tenant.
    """
    try:
        stmt = (
            select(AgentDefinition)
            .join(
                TenantAgentConfig,
                AgentDefinition.id == TenantAgentConfig.agent_definition_id,
            )
            .where(
                AgentDefinition.agent_id == agent_id,
                TenantAgentConfig.tenant_id == tenant_id,
                TenantAgentConfig.is_enabled.is_(True),
                TenantAgentConfig.active_version_id.isnot(None),
                AgentDefinition.active_version_id.isnot(None),
            )
        )
        result = await db.execute(stmt)
        return result.scalar_one_or_none()
    except Exception as exc:
        logger.error(
            "registry_get_agent_error",
            extra={"detail": {"agent_id": agent_id, "error": str(exc)}},
        )
        return None


async def get_agent_config_snapshot(
    db: AsyncSession,
    agent_id: str,
    tenant_id: UUID,
) -> dict | None:
    """
    Returns the PUBLISHED config snapshot for this tenant+agent.
    Reads from tenant_config_versions where status=published
    and id = tenant_agent_configs.active_version_id.
    Returns None if no published version exists.
    """
    try:
        stmt = (
            select(TenantConfigVersion.config_snapshot)
            .join(
                TenantAgentConfig,
                TenantConfigVersion.id == TenantAgentConfig.active_version_id,
            )
            .where(
                TenantAgentConfig.tenant_id == tenant_id,
                TenantAgentConfig.agent_id == agent_id,
                TenantConfigVersion.status == ConfigVersionStatus.PUBLISHED,
            )
        )
        result = await db.execute(stmt)
        snapshot = result.scalar_one_or_none()
        return snapshot
    except Exception as exc:
        logger.error(
            "registry_config_snapshot_error",
            extra={"detail": {"agent_id": agent_id, "error": str(exc)}},
        )
        return None


async def get_definition_version_snapshot(
    db: AsyncSession,
    agent_id: str,
) -> dict | None:
    """
    Returns the PUBLISHED global definition snapshot.
    Reads from agent_definition_versions where status=published
    and id = agent_definitions.active_version_id.
    Returns None if no published version exists.
    """
    try:
        stmt = (
            select(AgentDefinitionVersion.config_snapshot)
            .join(
                AgentDefinition,
                AgentDefinitionVersion.id == AgentDefinition.active_version_id,
            )
            .where(
                AgentDefinition.agent_id == agent_id,
                AgentDefinitionVersion.status == ConfigVersionStatus.PUBLISHED,
            )
        )
        result = await db.execute(stmt)
        return result.scalar_one_or_none()
    except Exception as exc:
        logger.error(
            "registry_def_snapshot_error",
            extra={"detail": {"agent_id": agent_id, "error": str(exc)}},
        )
        return None


async def get_template_config(
    db: AsyncSession,
    agent_id: str,
    tenant_id: UUID,
) -> dict | None:
    """Return runtime template_config for an enabled tenant agent."""
    try:
        stmt = (
            select(AgentDefinition.template_config)
            .join(
                TenantAgentConfig,
                AgentDefinition.id == TenantAgentConfig.agent_definition_id,
            )
            .where(
                AgentDefinition.agent_id == agent_id,
                TenantAgentConfig.tenant_id == tenant_id,
                TenantAgentConfig.is_enabled.is_(True),
                TenantAgentConfig.active_version_id.isnot(None),
                AgentDefinition.active_version_id.isnot(None),
            )
        )
        result = await db.execute(stmt)
        value = result.scalar_one_or_none()
        if inspect.isawaitable(value):
            value = await value
        return value
    except Exception as exc:
        logger.error(
            "registry_template_fetch_error",
            extra={
                "detail": {
                    "agent_id": agent_id,
                    "tenant_id": str(tenant_id),
                    "error": str(exc),
                }
            },
        )
        return None


async def get_action_template_config(
    db: AsyncSession,
    action_id: str,
) -> dict | None:
    """Return runtime template_config from action registry."""
    try:
        from app.db.models import ActionRegistry

        stmt = select(ActionRegistry.template_config).where(
            ActionRegistry.action_id == action_id,
            ActionRegistry.is_active.is_(True),
        )
        result = await db.execute(stmt)
        value = result.scalar_one_or_none()
        if inspect.isawaitable(value):
            value = await value
        return value
    except Exception as exc:
        logger.error(
            "registry_action_template_fetch_error",
            extra={"detail": {"action_id": action_id, "error": str(exc)}},
        )
        return None


async def resolve_execution_versions(
    db: AsyncSession,
    agent_id: str,
    tenant_id: UUID,
) -> tuple[UUID, UUID] | None:
    """
    Returns (config_version_id, definition_version_id) to pin
    to a new execution. Returns None if either is unpublished.
    Called at execution start — version pinning happens here.
    """
    try:
        # Tenant config version
        tcv_stmt = (
            select(TenantAgentConfig.active_version_id)
            .where(
                TenantAgentConfig.tenant_id == tenant_id,
                TenantAgentConfig.agent_id == agent_id,
                TenantAgentConfig.is_enabled.is_(True),
                TenantAgentConfig.active_version_id.isnot(None),
            )
        )
        tcv_result = await db.execute(tcv_stmt)
        config_version_id = tcv_result.scalar_one_or_none()

        # Definition version
        dv_stmt = (
            select(AgentDefinition.active_version_id)
            .where(
                AgentDefinition.agent_id == agent_id,
                AgentDefinition.active_version_id.isnot(None),
            )
        )
        dv_result = await db.execute(dv_stmt)
        definition_version_id = dv_result.scalar_one_or_none()

        if config_version_id is None or definition_version_id is None:
            logger.warning(
                "registry_version_pin_missing",
                extra={
                    "detail": {
                        "agent_id": agent_id,
                        "tenant_id": str(tenant_id),
                        "config_version": str(config_version_id),
                        "definition_version": str(definition_version_id),
                    }
                },
            )
            return None

        return config_version_id, definition_version_id

    except Exception as exc:
        logger.error(
            "registry_version_pin_error",
            extra={"detail": {"agent_id": agent_id, "error": str(exc)}},
        )
        return None


# ═══════════════════════════════════════════════════════════════════════
# B — Admin Lifecycle Methods (tenant-level)
# ═══════════════════════════════════════════════════════════════════════


async def list_agents_for_tenant(
    db: AsyncSession,
    tenant_id: UUID,
) -> list[TenantAgentConfigSchema]:
    """List all agent configs for a tenant (all statuses)."""
    stmt = (
        select(TenantAgentConfig)
        .where(TenantAgentConfig.tenant_id == tenant_id)
        .order_by(TenantAgentConfig.agent_id)
    )
    result = await db.execute(stmt)
    configs = list(result.scalars().all())
    return [TenantAgentConfigSchema.model_validate(c) for c in configs]


async def get_tenant_config(
    db: AsyncSession,
    agent_id: str,
    tenant_id: UUID,
) -> TenantAgentConfigSchema | None:
    """Get a single tenant agent config."""
    stmt = (
        select(TenantAgentConfig)
        .where(
            TenantAgentConfig.tenant_id == tenant_id,
            TenantAgentConfig.agent_id == agent_id,
        )
    )
    result = await db.execute(stmt)
    config = result.scalar_one_or_none()
    if config is None:
        return None
    return TenantAgentConfigSchema.model_validate(config)


async def update_tenant_config_draft(
    db: AsyncSession,
    agent_id: str,
    tenant_id: UUID,
    config_data: dict,
    actor_user_id: UUID,
) -> TenantConfigVersionSchema:
    """
    Creates a new draft version for a tenant agent config.
    Never modifies the published version.
    Increments version_number from last version + 1.
    """
    # Find the tenant config
    stmt = select(TenantAgentConfig).where(
        TenantAgentConfig.tenant_id == tenant_id,
        TenantAgentConfig.agent_id == agent_id,
    )
    result = await db.execute(stmt)
    tac = result.scalar_one_or_none()
    if tac is None:
        raise ValueError(f"No tenant config found for agent_id={agent_id}")

    # Get latest version number
    max_stmt = (
        select(func.coalesce(func.max(TenantConfigVersion.version_number), 0))
        .where(TenantConfigVersion.tenant_config_id == tac.id)
    )
    max_result = await db.execute(max_stmt)
    latest_version = max_result.scalar_one()

    new_version = TenantConfigVersion(
        tenant_config_id=tac.id,
        tenant_id=tenant_id,
        agent_id=agent_id,
        version_number=latest_version + 1,
        status=ConfigVersionStatus.DRAFT,
        config_snapshot=config_data,
    )
    db.add(new_version)
    await db.flush()
    await db.refresh(new_version)

    logger.info(
        "tenant_config_draft_created",
        extra={
            "detail": {
                "agent_id": agent_id,
                "tenant_id": str(tenant_id),
                "version": latest_version + 1,
            }
        },
    )
    await db.commit()
    return TenantConfigVersionSchema.model_validate(new_version)


async def publish_tenant_config(
    db: AsyncSession,
    agent_id: str,
    tenant_id: UUID,
    actor_user_id: UUID,
) -> TenantConfigVersionSchema:
    """
    Atomically:
      1. Find the latest draft version
      2. Set status = published, published_at, published_by
      3. Update tenant_agent_configs.active_version_id
      4. Write audit log entry
    All in one DB transaction. Raises if no draft exists.
    """
    now = datetime.now(timezone.utc)

    # Find tenant config
    tac_stmt = select(TenantAgentConfig).where(
        TenantAgentConfig.tenant_id == tenant_id,
        TenantAgentConfig.agent_id == agent_id,
    )
    tac_result = await db.execute(tac_stmt)
    tac = tac_result.scalar_one_or_none()
    if tac is None:
        raise ValueError(f"No tenant config for agent_id={agent_id}")

    # Find latest draft
    draft_stmt = (
        select(TenantConfigVersion)
        .where(
            TenantConfigVersion.tenant_config_id == tac.id,
            TenantConfigVersion.status == ConfigVersionStatus.DRAFT,
        )
        .order_by(TenantConfigVersion.version_number.desc())
        .limit(1)
    )
    draft_result = await db.execute(draft_stmt)
    draft = draft_result.scalar_one_or_none()
    if draft is None:
        raise ValueError(f"No draft version to publish for agent_id={agent_id}")

    definition = await get_agent_definition(db, agent_id)
    if definition is None:
        raise ValueError(f"No definition for agent_id={agent_id}")
    validation = template_validator.validate(definition.template_config or {})
    if not validation.valid:
        raise ValueError("Template validation failed: " + "; ".join(validation.errors))

    # 1. Publish the draft
    draft.status = ConfigVersionStatus.PUBLISHED
    draft.published_at = now
    draft.published_by = actor_user_id

    # 2. Update active_version_id
    tac.active_version_id = draft.id
    tac.updated_at = now
    tac.updated_by = actor_user_id

    await db.flush()

    # 3. Invalidate cache
    await _invalidate_tenant_cache(tenant_id, agent_id)
    await cache_svc.delete(f"keywords:{tenant_id}")

    logger.info(
        "tenant_config_published",
        extra={
            "detail": {
                "agent_id": agent_id,
                "tenant_id": str(tenant_id),
                "version": draft.version_number,
                "version_id": str(draft.id),
            }
        },
    )

    await db.commit()
    await db.refresh(draft)
    return TenantConfigVersionSchema.model_validate(draft)


async def rollback_tenant_config(
    db: AsyncSession,
    agent_id: str,
    tenant_id: UUID,
    actor_user_id: UUID,
    target_version: int | None = None,
) -> TenantConfigVersionSchema:
    """
    Rolls back to previous published version (or target_version).
      1. Find previous published version
      2. Set it as active_version_id
      3. Mark current version as rolled_back
    Raises if no previous version exists.
    """
    now = datetime.now(timezone.utc)

    tac_stmt = select(TenantAgentConfig).where(
        TenantAgentConfig.tenant_id == tenant_id,
        TenantAgentConfig.agent_id == agent_id,
    )
    tac_result = await db.execute(tac_stmt)
    tac = tac_result.scalar_one_or_none()
    if tac is None:
        raise ValueError(f"No tenant config for agent_id={agent_id}")

    current_version_id = tac.active_version_id

    if target_version is not None:
        # Rollback to specific version
        target_stmt = select(TenantConfigVersion).where(
            TenantConfigVersion.tenant_config_id == tac.id,
            TenantConfigVersion.version_number == target_version,
            TenantConfigVersion.status == ConfigVersionStatus.PUBLISHED,
        )
    else:
        # Rollback to previous published version
        target_stmt = (
            select(TenantConfigVersion)
            .where(
                TenantConfigVersion.tenant_config_id == tac.id,
                TenantConfigVersion.status == ConfigVersionStatus.PUBLISHED,
                TenantConfigVersion.id != current_version_id,
            )
            .order_by(TenantConfigVersion.version_number.desc())
            .limit(1)
        )

    target_result = await db.execute(target_stmt)
    target_ver = target_result.scalar_one_or_none()
    if target_ver is None:
        raise ValueError("No previous published version to rollback to")

    # Mark current as rolled_back
    if current_version_id is not None:
        current_stmt = select(TenantConfigVersion).where(
            TenantConfigVersion.id == current_version_id
        )
        current_result = await db.execute(current_stmt)
        current_ver = current_result.scalar_one_or_none()
        if current_ver is not None:
            current_ver.status = ConfigVersionStatus.ROLLED_BACK

    # Create a new version pointing to the rollback target
    max_stmt = (
        select(func.coalesce(func.max(TenantConfigVersion.version_number), 0))
        .where(TenantConfigVersion.tenant_config_id == tac.id)
    )
    max_result = await db.execute(max_stmt)
    latest_num = max_result.scalar_one()

    rollback_ver = TenantConfigVersion(
        tenant_config_id=tac.id,
        tenant_id=tenant_id,
        agent_id=agent_id,
        version_number=latest_num + 1,
        status=ConfigVersionStatus.PUBLISHED,
        config_snapshot=target_ver.config_snapshot,
        published_at=now,
        published_by=actor_user_id,
        rollback_from=current_version_id,
    )
    db.add(rollback_ver)
    await db.flush()

    tac.active_version_id = rollback_ver.id
    tac.updated_at = now
    tac.updated_by = actor_user_id

    await _invalidate_tenant_cache(tenant_id, agent_id)

    logger.info(
        "tenant_config_rolled_back",
        extra={
            "detail": {
                "agent_id": agent_id,
                "tenant_id": str(tenant_id),
                "from_version": str(current_version_id),
                "to_version": rollback_ver.version_number,
            }
        },
    )

    await db.commit()
    await db.refresh(rollback_ver)
    return TenantConfigVersionSchema.model_validate(rollback_ver)


async def enable_agent_for_tenant(
    db: AsyncSession,
    agent_id: str,
    tenant_id: UUID,
) -> bool:
    """Set tenant_agent_configs.is_enabled = true."""
    stmt = (
        update(TenantAgentConfig)
        .where(
            TenantAgentConfig.tenant_id == tenant_id,
            TenantAgentConfig.agent_id == agent_id,
        )
        .values(is_enabled=True, updated_at=datetime.now(timezone.utc))
    )
    result = await db.execute(stmt)
    await db.commit()
    if result.rowcount > 0:
        await _invalidate_tenant_cache(tenant_id, agent_id)
        logger.info(
            "agent_enabled",
            extra={"detail": {"agent_id": agent_id, "tenant_id": str(tenant_id)}},
        )
    return result.rowcount > 0


async def disable_agent_for_tenant(
    db: AsyncSession,
    agent_id: str,
    tenant_id: UUID,
) -> bool:
    """Set tenant_agent_configs.is_enabled = false."""
    stmt = (
        update(TenantAgentConfig)
        .where(
            TenantAgentConfig.tenant_id == tenant_id,
            TenantAgentConfig.agent_id == agent_id,
        )
        .values(is_enabled=False, updated_at=datetime.now(timezone.utc))
    )
    result = await db.execute(stmt)
    await db.commit()
    if result.rowcount > 0:
        await _invalidate_tenant_cache(tenant_id, agent_id)
        logger.info(
            "agent_disabled",
            extra={"detail": {"agent_id": agent_id, "tenant_id": str(tenant_id)}},
        )
    return result.rowcount > 0


async def list_tenant_config_versions(
    db: AsyncSession,
    agent_id: str,
    tenant_id: UUID,
) -> list[TenantConfigVersionSchema]:
    """List all versions for a tenant agent config."""
    stmt = (
        select(TenantConfigVersion)
        .where(
            TenantConfigVersion.tenant_id == tenant_id,
            TenantConfigVersion.agent_id == agent_id,
        )
        .order_by(TenantConfigVersion.version_number.desc())
    )
    result = await db.execute(stmt)
    versions = list(result.scalars().all())
    return [TenantConfigVersionSchema.model_validate(v) for v in versions]


# ═══════════════════════════════════════════════════════════════════════
# C — System Lifecycle Methods (global-level)
# ═══════════════════════════════════════════════════════════════════════


async def list_all_agents(
    db: AsyncSession,
) -> list[AgentDefinitionSummary]:
    """List all global agent definitions."""
    stmt = select(AgentDefinition).order_by(AgentDefinition.agent_id)
    result = await db.execute(stmt)
    definitions = list(result.scalars().all())
    return [AgentDefinitionSummary.model_validate(d) for d in definitions]


async def get_agent_definition(
    db: AsyncSession,
    agent_id: str,
) -> AgentDefinition | None:
    """Fetch a single global agent definition."""
    stmt = select(AgentDefinition).where(AgentDefinition.agent_id == agent_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def get_definition_template(
    db: AsyncSession,
    agent_id: str,
) -> dict | None:
    """Return raw template_config for a definition."""
    definition = await get_agent_definition(db, agent_id)
    if definition is None:
        return None
    return definition.template_config or {}


async def update_definition_template_draft(
    db: AsyncSession,
    agent_id: str,
    template: dict,
    actor_user_id: UUID,
) -> AgentDefinitionSchema:
    """Validate and store template as a new draft definition version."""
    definition = await get_agent_definition(db, agent_id)
    if definition is None:
        raise ValueError(f"No definition for agent_id={agent_id}")

    validation = template_validator.validate(template)
    if not validation.valid:
        raise ValueError("Template validation failed: " + "; ".join(validation.errors))

    definition.template_config = template
    if isinstance(template.get("allowed_personas"), list):
        definition.allowed_personas = template.get("allowed_personas", definition.allowed_personas)
    definition.requires_confirmation = bool(
        template.get("requires_confirmation", definition.requires_confirmation)
    )
    definition.requires_approval = bool(template.get("requires_approval", definition.requires_approval))
    definition.is_risky = bool(template.get("is_risky", definition.is_risky))
    definition.agent_name = str(template.get("agent_name", definition.agent_name))
    definition.description = template.get("description", definition.description)
    definition.updated_at = datetime.now(timezone.utc)

    max_stmt = (
        select(func.coalesce(func.max(AgentDefinitionVersion.version_number), 0))
        .where(AgentDefinitionVersion.agent_definition_id == definition.id)
    )
    max_result = await db.execute(max_stmt)
    latest = max_result.scalar_one()

    snapshot = {
        "agent_id": definition.agent_id,
        "agent_name": definition.agent_name,
        "description": definition.description,
        "template_type": definition.template_type,
        "status": definition.status.value if hasattr(definition.status, "value") else definition.status,
        "handler_class": definition.handler_class,
        "allowed_personas": definition.allowed_personas,
        "requires_confirmation": definition.requires_confirmation,
        "requires_approval": definition.requires_approval,
        "is_risky": definition.is_risky,
        "approval_sla_hours": definition.approval_sla_hours,
        "rollback_strategy": definition.rollback_strategy.value
        if hasattr(definition.rollback_strategy, "value")
        else definition.rollback_strategy,
        "schema_version": definition.schema_version,
        "template_config": template,
        "template_schema_version": definition.template_schema_version,
    }

    draft = AgentDefinitionVersion(
        agent_definition_id=definition.id,
        version_number=latest + 1,
        status=ConfigVersionStatus.DRAFT,
        config_snapshot=snapshot,
    )
    db.add(draft)
    await db.commit()
    await db.refresh(definition)
    await cache_svc.delete_pattern("keywords:*")
    return AgentDefinitionSchema.model_validate(definition)


async def create_definition_draft(
    db: AsyncSession,
    data: dict,
    actor_user_id: UUID,
) -> AgentDefinitionSchema:
    """Create a new agent definition in draft status."""
    template_config = data.get("template_config", {})
    template_schema_version = data.get("template_schema_version", "1.0")
    validation = template_validator.validate(template_config)
    if template_config and not validation.valid:
        raise ValueError("Invalid template_config: " + "; ".join(validation.errors))

    allowed_personas = data.get("allowed_personas", [])
    if isinstance(template_config.get("allowed_personas"), list):
        allowed_personas = template_config.get("allowed_personas", allowed_personas)

    definition = AgentDefinition(
        agent_id=data["agent_id"],
        agent_name=data["agent_name"],
        description=data.get("description"),
        template_type=data["template_type"],
        status=AgentStatus.DRAFT,
        handler_class=data["handler_class"],
        allowed_personas=allowed_personas,
        requires_confirmation=bool(template_config.get("requires_confirmation", data.get("requires_confirmation", False))),
        requires_approval=bool(template_config.get("requires_approval", data.get("requires_approval", False))),
        is_risky=bool(template_config.get("is_risky", data.get("is_risky", False))),
        approval_sla_hours=data.get("approval_sla_hours", 4),
        rollback_strategy=data.get("rollback_strategy", "none"),
        schema_version=data.get("schema_version", "1.0"),
        template_config=template_config,
        template_schema_version=template_schema_version,
        created_by=actor_user_id,
    )
    db.add(definition)
    await db.flush()

    # Create initial version
    version = AgentDefinitionVersion(
        agent_definition_id=definition.id,
        version_number=1,
        status=ConfigVersionStatus.DRAFT,
        config_snapshot={
            **data,
            "template_config": template_config,
            "template_schema_version": template_schema_version,
        },
    )
    db.add(version)
    await db.flush()

    logger.info(
        "definition_draft_created",
        extra={"detail": {"agent_id": data["agent_id"]}},
    )
    await db.commit()
    await db.refresh(definition)
    return AgentDefinitionSchema.model_validate(definition)


async def update_definition_draft(
    db: AsyncSession,
    agent_id: str,
    data: dict,
    actor_user_id: UUID,
) -> AgentDefinitionSchema:
    """Update an agent definition's draft version."""
    definition = await get_agent_definition(db, agent_id)
    if definition is None:
        raise ValueError(f"No definition for agent_id={agent_id}")

    if "template_config" in data:
        validation = template_validator.validate(data.get("template_config", {}))
        if not validation.valid:
            raise ValueError("Invalid template_config: " + "; ".join(validation.errors))

    # Update definition fields
    for key, value in data.items():
        if hasattr(definition, key) and key not in ("id", "agent_id", "created_at"):
            setattr(definition, key, value)
    template_cfg = data.get("template_config")
    if isinstance(template_cfg, dict):
        if isinstance(template_cfg.get("allowed_personas"), list):
            definition.allowed_personas = template_cfg.get("allowed_personas", definition.allowed_personas)
        definition.requires_confirmation = bool(
            template_cfg.get("requires_confirmation", definition.requires_confirmation)
        )
        definition.requires_approval = bool(
            template_cfg.get("requires_approval", definition.requires_approval)
        )
        definition.is_risky = bool(template_cfg.get("is_risky", definition.is_risky))
    definition.updated_at = datetime.now(timezone.utc)

    # Create new version
    max_stmt = (
        select(func.coalesce(func.max(AgentDefinitionVersion.version_number), 0))
        .where(AgentDefinitionVersion.agent_definition_id == definition.id)
    )
    max_result = await db.execute(max_stmt)
    latest = max_result.scalar_one()

    snapshot = {
        "agent_id": definition.agent_id,
        "agent_name": definition.agent_name,
        "description": definition.description,
        "template_type": definition.template_type,
        "status": definition.status.value if hasattr(definition.status, "value") else definition.status,
        "handler_class": definition.handler_class,
        "allowed_personas": definition.allowed_personas,
        "requires_confirmation": definition.requires_confirmation,
        "requires_approval": definition.requires_approval,
        "is_risky": definition.is_risky,
        "approval_sla_hours": definition.approval_sla_hours,
        "rollback_strategy": definition.rollback_strategy.value
        if hasattr(definition.rollback_strategy, "value")
        else definition.rollback_strategy,
        "schema_version": definition.schema_version,
        "template_config": definition.template_config,
        "template_schema_version": definition.template_schema_version,
    }

    new_version = AgentDefinitionVersion(
        agent_definition_id=definition.id,
        version_number=latest + 1,
        status=ConfigVersionStatus.DRAFT,
        config_snapshot=snapshot,
    )
    db.add(new_version)

    logger.info(
        "definition_draft_updated",
        extra={"detail": {"agent_id": agent_id, "version": latest + 1}},
    )
    await db.commit()
    await db.refresh(definition)
    return AgentDefinitionSchema.model_validate(definition)


async def publish_definition(
    db: AsyncSession,
    agent_id: str,
    actor_user_id: UUID,
) -> AgentDefinitionSchema:
    """
    Publish the latest draft version of an agent definition.
    Sets active_version_id and marks the version as published.
    """
    now = datetime.now(timezone.utc)
    definition = await get_agent_definition(db, agent_id)
    if definition is None:
        raise ValueError(f"No definition for agent_id={agent_id}")

    # Find latest draft
    draft_stmt = (
        select(AgentDefinitionVersion)
        .where(
            AgentDefinitionVersion.agent_definition_id == definition.id,
            AgentDefinitionVersion.status == ConfigVersionStatus.DRAFT,
        )
        .order_by(AgentDefinitionVersion.version_number.desc())
        .limit(1)
    )
    draft_result = await db.execute(draft_stmt)
    draft = draft_result.scalar_one_or_none()
    if draft is None:
        raise ValueError(f"No draft version to publish for {agent_id}")

    draft_template = draft.config_snapshot.get("template_config", definition.template_config)
    validation = template_validator.validate(draft_template or {})
    if not validation.valid:
        raise ValueError("Template validation failed: " + "; ".join(validation.errors))

    draft.status = ConfigVersionStatus.PUBLISHED
    draft.published_at = now
    draft.published_by = actor_user_id
    definition.template_config = draft_template or {}
    if isinstance(definition.template_config.get("allowed_personas"), list):
        definition.allowed_personas = definition.template_config.get("allowed_personas", definition.allowed_personas)
    definition.requires_confirmation = bool(
        definition.template_config.get("requires_confirmation", definition.requires_confirmation)
    )
    definition.requires_approval = bool(
        definition.template_config.get("requires_approval", definition.requires_approval)
    )
    definition.is_risky = bool(definition.template_config.get("is_risky", definition.is_risky))
    definition.agent_name = str(definition.template_config.get("agent_name", definition.agent_name))
    definition.description = definition.template_config.get("description", definition.description)
    definition.template_schema_version = draft.config_snapshot.get(
        "template_schema_version", definition.template_schema_version
    )
    definition.active_version_id = draft.id
    definition.updated_at = now

    # Invalidate cache
    await cache_svc.delete(f"registry:definition:{agent_id}")
    await cache_svc.delete_pattern("keywords:*")

    logger.info(
        "definition_published",
        extra={"detail": {"agent_id": agent_id, "version": draft.version_number}},
    )
    await db.commit()
    await db.refresh(definition)
    return AgentDefinitionSchema.model_validate(definition)


async def rollback_definition(
    db: AsyncSession,
    agent_id: str,
    actor_user_id: UUID,
    target_version: int | None = None,
) -> AgentDefinitionSchema:
    """Rollback an agent definition to a previous published version."""
    now = datetime.now(timezone.utc)
    definition = await get_agent_definition(db, agent_id)
    if definition is None:
        raise ValueError(f"No definition for agent_id={agent_id}")

    current_version_id = definition.active_version_id

    if target_version is not None:
        target_stmt = select(AgentDefinitionVersion).where(
            AgentDefinitionVersion.agent_definition_id == definition.id,
            AgentDefinitionVersion.version_number == target_version,
            AgentDefinitionVersion.status == ConfigVersionStatus.PUBLISHED,
        )
    else:
        target_stmt = (
            select(AgentDefinitionVersion)
            .where(
                AgentDefinitionVersion.agent_definition_id == definition.id,
                AgentDefinitionVersion.status == ConfigVersionStatus.PUBLISHED,
                AgentDefinitionVersion.id != current_version_id,
            )
            .order_by(AgentDefinitionVersion.version_number.desc())
            .limit(1)
        )

    target_result = await db.execute(target_stmt)
    target_ver = target_result.scalar_one_or_none()
    if target_ver is None:
        raise ValueError("No previous published version to rollback to")

    # Mark current as rolled_back
    if current_version_id is not None:
        cur_stmt = select(AgentDefinitionVersion).where(
            AgentDefinitionVersion.id == current_version_id
        )
        cur_result = await db.execute(cur_stmt)
        cur_ver = cur_result.scalar_one_or_none()
        if cur_ver is not None:
            cur_ver.status = ConfigVersionStatus.ROLLED_BACK

    # Create new version with rollback
    max_stmt = (
        select(func.coalesce(func.max(AgentDefinitionVersion.version_number), 0))
        .where(AgentDefinitionVersion.agent_definition_id == definition.id)
    )
    max_result = await db.execute(max_stmt)
    latest_num = max_result.scalar_one()

    rollback_ver = AgentDefinitionVersion(
        agent_definition_id=definition.id,
        version_number=latest_num + 1,
        status=ConfigVersionStatus.PUBLISHED,
        config_snapshot=target_ver.config_snapshot,
        published_at=now,
        published_by=actor_user_id,
        rollback_from=current_version_id,
    )
    db.add(rollback_ver)
    await db.flush()

    definition.active_version_id = rollback_ver.id
    definition.updated_at = now

    await cache_svc.delete(f"registry:definition:{agent_id}")

    logger.info(
        "definition_rolled_back",
        extra={"detail": {"agent_id": agent_id, "to_version": rollback_ver.version_number}},
    )
    await db.commit()
    await db.refresh(definition)
    return AgentDefinitionSchema.model_validate(definition)


async def update_definition_status(
    db: AsyncSession,
    agent_id: str,
    status: AgentStatus,
) -> AgentDefinitionSchema:
    """Update the status of an agent definition."""
    definition = await get_agent_definition(db, agent_id)
    if definition is None:
        raise ValueError(f"No definition for agent_id={agent_id}")
    definition.status = status
    definition.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(definition)
    logger.info(
        "definition_status_updated",
        extra={"detail": {"agent_id": agent_id, "status": status.value}},
    )
    return AgentDefinitionSchema.model_validate(definition)


async def list_definition_versions(
    db: AsyncSession,
    agent_id: str,
) -> list[dict]:
    """List all versions for an agent definition."""
    definition = await get_agent_definition(db, agent_id)
    if definition is None:
        return []
    stmt = (
        select(AgentDefinitionVersion)
        .where(AgentDefinitionVersion.agent_definition_id == definition.id)
        .order_by(AgentDefinitionVersion.version_number.desc())
    )
    result = await db.execute(stmt)
    versions = list(result.scalars().all())
    return [
        {
            "id": str(v.id),
            "version_number": v.version_number,
            "status": v.status.value if hasattr(v.status, "value") else v.status,
            "published_at": v.published_at.isoformat() if v.published_at else None,
            "created_at": v.created_at.isoformat() if v.created_at else None,
        }
        for v in versions
    ]


async def list_tenants_for_agent(
    db: AsyncSession,
    agent_id: str,
) -> list[dict]:
    """Returns list of tenants that have this agent configured."""
    stmt = (
        select(TenantAgentConfig)
        .where(TenantAgentConfig.agent_id == agent_id)
        .order_by(TenantAgentConfig.tenant_id)
    )
    result = await db.execute(stmt)
    configs = list(result.scalars().all())
    return [
        {
            "tenant_id": str(c.tenant_id),
            "is_enabled": c.is_enabled,
            "active_version_id": str(c.active_version_id) if c.active_version_id else None,
        }
        for c in configs
    ]


async def get_execution_stats(
    db: AsyncSession,
    tenant_id: UUID | None = None,
) -> dict:
    """
    Returns aggregated execution stats:
      total_executions, by_state, by_agent, avg_duration_ms, failure_rate.
    Filter by tenant_id if provided, global if None.
    """
    filters = []
    if tenant_id is not None:
        filters.append(AgentExecution.tenant_id == tenant_id)

    # Total count
    total_stmt = select(func.count(AgentExecution.id)).where(*filters)
    total_result = await db.execute(total_stmt)
    total = total_result.scalar_one()

    # By state
    state_stmt = (
        select(AgentExecution.state, func.count(AgentExecution.id))
        .where(*filters)
        .group_by(AgentExecution.state)
    )
    state_result = await db.execute(state_stmt)
    by_state = {
        (row[0].value if hasattr(row[0], "value") else row[0]): row[1]
        for row in state_result.all()
    }

    # By agent
    agent_stmt = (
        select(AgentExecution.agent_id, func.count(AgentExecution.id))
        .where(*filters)
        .group_by(AgentExecution.agent_id)
    )
    agent_result = await db.execute(agent_stmt)
    by_agent = {row[0]: row[1] for row in agent_result.all()}

    # Avg duration
    avg_stmt = (
        select(func.avg(AgentExecution.duration_ms))
        .where(*filters)
        .where(AgentExecution.duration_ms.isnot(None))
    )
    avg_result = await db.execute(avg_stmt)
    avg_duration = avg_result.scalar_one()

    # Failure rate
    failed_count = by_state.get("failed", 0)
    failure_rate = (failed_count / total * 100) if total > 0 else 0.0

    return {
        "total_executions": total,
        "by_state": by_state,
        "by_agent": by_agent,
        "avg_duration_ms": round(avg_duration, 2) if avg_duration else 0,
        "failure_rate": round(failure_rate, 2),
    }


# ═══════════════════════════════════════════════════════════════════════
# D — Cache Integration
# ═══════════════════════════════════════════════════════════════════════

# Cache TTLs
_TTL_ENABLED_AGENTS = 60     # seconds
_TTL_CONFIG_SNAPSHOT = 120   # seconds
_TTL_DEF_SNAPSHOT = 300      # seconds


async def get_enabled_agents_cached(
    db: AsyncSession,
    tenant_id: UUID,
    persona: PersonaType | None = None,
) -> list[AgentDefinition]:
    """
    Cached wrapper around get_enabled_agents_for_tenant.
    Cache key: "registry:enabled:{tenant_id}:{persona}"
    """
    persona_val = persona.value if persona else "all"
    cache_key = f"registry:enabled:{tenant_id}:{persona_val}"

    cached = await cache_svc.get(cache_key)
    if cached is not None:
        # Cache stores agent_ids — re-fetch from DB by id list
        # (we need ORM objects, not just dicts)
        pass  # Fall through to DB on cache miss or when we need ORM objects

    # Get from DB
    agents = await get_enabled_agents_for_tenant(db, tenant_id, persona)

    # Cache the agent_ids for fast re-validation
    if agents:
        agent_ids = [a.agent_id for a in agents]
        await cache_svc.set(cache_key, agent_ids, _TTL_ENABLED_AGENTS)

    return agents


async def get_agent_config_snapshot_cached(
    db: AsyncSession,
    agent_id: str,
    tenant_id: UUID,
) -> dict | None:
    """
    Cached wrapper around get_agent_config_snapshot.
    Cache key: "registry:config:{tenant_id}:{agent_id}"
    """
    cache_key = f"registry:config:{tenant_id}:{agent_id}"

    cached = await cache_svc.get(cache_key)
    if cached is not None and isinstance(cached, dict):
        return cached

    snapshot = await get_agent_config_snapshot(db, agent_id, tenant_id)
    if snapshot is not None:
        await cache_svc.set(cache_key, snapshot, _TTL_CONFIG_SNAPSHOT)
    return snapshot


async def get_definition_snapshot_cached(
    db: AsyncSession,
    agent_id: str,
) -> dict | None:
    """
    Cached wrapper around get_definition_version_snapshot.
    Cache key: "registry:definition:{agent_id}"
    """
    cache_key = f"registry:definition:{agent_id}"

    cached = await cache_svc.get(cache_key)
    if cached is not None and isinstance(cached, dict):
        return cached

    snapshot = await get_definition_version_snapshot(db, agent_id)
    if snapshot is not None:
        await cache_svc.set(cache_key, snapshot, _TTL_DEF_SNAPSHOT)
    return snapshot


async def _invalidate_tenant_cache(tenant_id: UUID, agent_id: str) -> None:
    """Invalidate all tenant-related cache keys."""
    await cache_svc.delete_pattern(f"registry:enabled:{tenant_id}:*")
    await cache_svc.delete(f"registry:config:{tenant_id}:{agent_id}")


# ── Backward-compat aliases ──────────────────────────────────────────

async def get_agent_config(
    db: AsyncSession,
    tenant_id: UUID,
    agent_id: str,
) -> TenantAgentConfig | None:
    """Backward-compatible alias."""
    stmt = (
        select(TenantAgentConfig)
        .where(
            TenantAgentConfig.tenant_id == tenant_id,
            TenantAgentConfig.agent_id == agent_id,
        )
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def list_agent_configs(
    db: AsyncSession,
    tenant_id: UUID,
) -> list[TenantAgentConfig]:
    """Backward-compatible alias."""
    stmt = (
        select(TenantAgentConfig)
        .where(TenantAgentConfig.tenant_id == tenant_id)
        .order_by(TenantAgentConfig.agent_id)
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def create_agent_config(
    db: AsyncSession,
    tenant_id: UUID,
    data: dict,
) -> TenantAgentConfig:
    """Backward-compatible create."""
    config = TenantAgentConfig(
        tenant_id=tenant_id,
        agent_id=data.get("agent_id", ""),
        agent_definition_id=data.get("agent_definition_id", tenant_id),
        is_enabled=data.get("is_enabled", False),
        submit_api_allowlist=data.get("submit_api_allowlist", []),
    )
    db.add(config)
    await db.commit()
    await db.refresh(config)
    return config

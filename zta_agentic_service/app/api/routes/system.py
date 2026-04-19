"""
System endpoints — global agent definitions + diagnostics (LEVEL 1).
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.registry_loader import get_handler_registry
from app.api.dependencies import get_db_session
from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.enums import AgentStatus
from app.schemas.registry import (
    AgentDefinitionSchema,
    AgentDefinitionSummary,
    PublishRequest,
    RollbackRequest,
    TemplateUpdateRequest,
    TemplateValidateRequest,
    ValidationResultSchema,
)
from app.services import registry_service
from app.services.step_executor import get_supported_step_types
from app.services.template_validator import template_validator

logger = get_logger(__name__)

router = APIRouter(tags=["system"])


# ═══════════════════════════════════════════════════════════════════════
# Diagnostics
# ═══════════════════════════════════════════════════════════════════════


@router.get("/system/config")
async def system_config() -> dict:
    """
    Return non-sensitive system configuration for diagnostics.
    Never exposes SECRET_KEY, API keys, or database credentials.
    """
    settings = get_settings()
    return {
        "algorithm": settings.ALGORITHM,
        "max_chain_depth": settings.MAX_CHAIN_DEPTH,
        "execution_timeout_seconds": settings.EXECUTION_TIMEOUT_SECONDS,
        "sensitive_monitor_budget_ms": settings.SENSITIVE_MONITOR_BUDGET_MS,
        "llm_enabled": settings.LLM_ENABLED,
        "ticketing_provider": settings.TICKETING_PROVIDER,
    }


@router.get("/system/handlers")
async def list_registered_handlers() -> dict:
    """Return a list of all in-memory registered handler agent_ids."""
    registry = get_handler_registry()
    return {
        "handlers": [
            {
                "agent_id": handler_cls.agent_id,
                "agent_name": handler_cls.agent_name,
                "version": handler_cls.version,
                "is_risky": handler_cls.is_risky,
                "requires_confirmation": handler_cls.requires_confirmation,
            }
            for handler_cls in registry.values()
        ],
        "count": len(registry),
    }


@router.post("/registry/validate")
async def validate_registry_template(
    body: TemplateValidateRequest,
) -> ValidationResultSchema:
    result = template_validator.validate(body.template)
    return ValidationResultSchema(
        valid=result.valid,
        errors=result.errors,
        warnings=result.warnings,
    )


@router.get("/registry/step-types")
async def registry_step_types() -> dict:
    return {"step_types": get_supported_step_types()}


# ═══════════════════════════════════════════════════════════════════════
# Agent Definitions CRUD (LEVEL 1)
# ═══════════════════════════════════════════════════════════════════════


@router.get("/system/agents")
async def list_definitions(
    db: AsyncSession = Depends(get_db_session),
) -> list[AgentDefinitionSummary]:
    """List all agent definitions from the database."""
    return await registry_service.list_all_agents(db)


@router.get("/system/agents/{agent_id}")
async def get_definition(
    agent_id: str,
    db: AsyncSession = Depends(get_db_session),
) -> AgentDefinitionSchema:
    """Get a specific agent definition."""
    definition = await registry_service.get_agent_definition(db, agent_id)
    if definition is None:
        raise HTTPException(status_code=404, detail=f"No definition for agent_id={agent_id}")
    return AgentDefinitionSchema.model_validate(definition)


@router.get("/system/agents/{agent_id}/template")
async def get_definition_template(
    agent_id: str,
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    template = await registry_service.get_definition_template(db, agent_id)
    if template is None:
        raise HTTPException(status_code=404, detail=f"No definition for agent_id={agent_id}")
    return {"agent_id": agent_id, "template": template}


@router.put("/system/agents/{agent_id}/template")
async def update_definition_template(
    agent_id: str,
    body: TemplateUpdateRequest,
    db: AsyncSession = Depends(get_db_session),
) -> AgentDefinitionSchema:
    try:
        return await registry_service.update_definition_template_draft(
            db,
            agent_id,
            body.template,
            body.actor_user_id,
        )
    except ValueError as exc:
        message = str(exc)
        status = 404 if "No definition" in message else 400
        raise HTTPException(status_code=status, detail=message)


@router.post("/system/agents", status_code=201)
async def create_definition(
    data: dict,
    db: AsyncSession = Depends(get_db_session),
) -> AgentDefinitionSchema:
    """Create a new agent definition in draft status."""
    actor = UUID("00000000-0000-0000-0000-000000000000")
    try:
        return await registry_service.create_definition_draft(db, data, actor)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.put("/system/agents/{agent_id}")
async def update_definition(
    agent_id: str,
    data: dict,
    db: AsyncSession = Depends(get_db_session),
) -> AgentDefinitionSchema:
    """Update an agent definition's draft version."""
    actor = UUID("00000000-0000-0000-0000-000000000000")
    try:
        return await registry_service.update_definition_draft(db, agent_id, data, actor)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.put("/system/agents/{agent_id}/status")
async def update_status(
    agent_id: str,
    body: dict,
    db: AsyncSession = Depends(get_db_session),
) -> AgentDefinitionSchema:
    """Update the status of an agent definition."""
    try:
        status = AgentStatus(body.get("status", "draft"))
        return await registry_service.update_definition_status(db, agent_id, status)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/system/agents/{agent_id}/publish")
async def publish_def(
    agent_id: str,
    body: PublishRequest,
    db: AsyncSession = Depends(get_db_session),
) -> AgentDefinitionSchema:
    """Publish the latest draft version of a definition."""
    try:
        return await registry_service.publish_definition(
            db, agent_id, body.actor_user_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.post("/system/agents/{agent_id}/rollback")
async def rollback_def(
    agent_id: str,
    body: RollbackRequest,
    db: AsyncSession = Depends(get_db_session),
) -> AgentDefinitionSchema:
    """Rollback to a previous published version of a definition."""
    try:
        return await registry_service.rollback_definition(
            db, agent_id, body.actor_user_id, body.target_version
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


# ═══════════════════════════════════════════════════════════════════════
# Version history & cross-tenant views
# ═══════════════════════════════════════════════════════════════════════


@router.get("/system/agents/{agent_id}/versions")
async def list_def_versions(
    agent_id: str,
    db: AsyncSession = Depends(get_db_session),
) -> list[dict]:
    """List all versions for an agent definition."""
    versions = await registry_service.list_definition_versions(db, agent_id)
    if not versions:
        raise HTTPException(status_code=404, detail=f"No definition for agent_id={agent_id}")
    return versions


@router.get("/system/agents/{agent_id}/tenants")
async def list_agent_tenants(
    agent_id: str,
    db: AsyncSession = Depends(get_db_session),
) -> list[dict]:
    """List all tenants that have this agent configured."""
    return await registry_service.list_tenants_for_agent(db, agent_id)


# ═══════════════════════════════════════════════════════════════════════
# Execution stats
# ═══════════════════════════════════════════════════════════════════════


@router.get("/system/executions")
async def execution_stats(
    tenant_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    """
    Aggregated execution statistics.
    Filter by tenant_id query param, or global if omitted.
    """
    tid = UUID(tenant_id) if tenant_id else None
    return await registry_service.get_execution_stats(db, tid)

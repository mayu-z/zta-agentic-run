"""
Orchestrator — the central decision maker.

Wires together: intent_resolver → registry_service → state_machine → executor.
Every /execute call flows through here.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.invariants import (
    InvariantContext,
    InvariantViolation,
    check_tenant_isolation,
)
from app.core.logging import get_logger, trace_id_ctx
from app.db.enums import ExecutionState, PersonaType
from app.db.models import AgentExecution
from app.schemas.execution import ExecuteRequest, ExecuteResponse, ExecutionContext
from app.services import intent_resolver, registry_service
from app.services.context_manager import context_manager
from app.services.executor import executor
from app.services.state_machine import state_machine

logger = get_logger(__name__)


class Orchestrator:
    """Coordinates the full execution pipeline."""

    async def execute(
        self,
        db: AsyncSession,
        request: ExecuteRequest,
    ) -> dict:
        """
        Full execution flow:
        1. Resolve intent → agent_id
        2. Validate invariants (tenant-level)
        3. Resolve + pin versions
        4. Create execution context
        5. Transition to VALIDATED
        6. Run executor
        7. Return response
        """
        trace_id = trace_id_ctx.get("")

        try:
            # ── Step 1: Resolve intent ────────────────────────────────
            resolution = await intent_resolver.resolve(
                db, request.tenant_id, request.persona, request.query
            )

            if resolution.resolution_method == "no_match" or not resolution.agent_id:
                return {
                    "execution_id": None,
                    "state": "failed",
                    "output_summary": (
                        "I could not map this to a safe registered agent. "
                        "Please rephrase your request; your persona may not be allowed for this request."
                    ),
                    "data": {
                        "resolution_method": resolution.resolution_method,
                        "candidates": [
                            {"agent_id": c.agent_id, "score": c.score}
                            for c in resolution.candidates
                        ],
                    },
                    "requires_confirmation": False,
                    "confirmation_token": None,
                    "trace_id": trace_id,
                }

            if resolution.resolution_method == "ambiguous":
                clarification = await intent_resolver.get_clarification_question(
                    resolution.candidates, request.query
                )
                return {
                    "execution_id": None,
                    "state": "failed",
                    "output_summary": clarification,
                    "data": {
                        "resolution_method": "ambiguous",
                        "candidates": [
                            {"agent_id": c.agent_id, "score": c.score}
                            for c in resolution.candidates
                        ],
                    },
                    "requires_confirmation": False,
                    "confirmation_token": None,
                    "trace_id": trace_id,
                }

            agent_id = resolution.agent_id

            # ── Step 2: Validate invariants (tenant-level) ────────────
            inv_ctx = InvariantContext(
                tenant_id=str(request.tenant_id),
                persona=request.persona.value,
            )
            try:
                check_tenant_isolation(inv_ctx)
            except InvariantViolation as exc:
                return {
                    "execution_id": None,
                    "state": "failed",
                    "output_summary": f"Security check failed: {exc.detail}",
                    "data": {"invariant": exc.invariant_name},
                    "requires_confirmation": False,
                    "confirmation_token": None,
                    "trace_id": trace_id,
                }

            # ── Step 3: Pin versions ──────────────────────────────────
            versions = await registry_service.resolve_execution_versions(
                db, agent_id, request.tenant_id
            )
            if versions is None:
                return {
                    "execution_id": None,
                    "state": "failed",
                    "output_summary": (
                        f"Agent {agent_id} has no published configuration. "
                        "Contact your administrator."
                    ),
                    "data": {"error": "no_published_config"},
                    "requires_confirmation": False,
                    "confirmation_token": None,
                    "trace_id": trace_id,
                }

            config_version_id, definition_version_id = versions

            # ── Step 4: Create execution context ──────────────────────
            context, execution = await context_manager.create_context(
                db, request, agent_id, config_version_id, definition_version_id
            )

            # ── Step 5: Transition to VALIDATED ───────────────────────
            await state_machine.transition(
                db, execution, ExecutionState.VALIDATED,
                actor=request.persona.value,
                detail={"agent_id": agent_id, "confidence": resolution.confidence},
            )

            # ── Step 6: Run executor ──────────────────────────────────
            handler_result = await executor.run(db, context, execution)

            # ── Step 7: Return response ───────────────────────────────
            return {
                "execution_id": str(execution.id),
                "state": execution.state.value,
                "output_summary": handler_result.output_summary,
                "data": handler_result.data,
                "requires_confirmation": handler_result.requires_confirmation,
                "confirmation_token": handler_result.data.get("confirmation_token"),
                "trace_id": trace_id,
            }

        except InvariantViolation as exc:
            logger.error(
                "orchestrator_invariant_violation",
                extra={"detail": exc.to_dict()},
            )
            return {
                "execution_id": None,
                "state": "failed",
                "output_summary": f"Security violation: {exc.detail}",
                "data": {"invariant": exc.invariant_name},
                "requires_confirmation": False,
                "confirmation_token": None,
                "trace_id": trace_id,
            }

        except Exception as exc:
            logger.critical(
                "orchestrator_unhandled_error",
                extra={"detail": {"error": str(exc), "type": type(exc).__name__}},
            )
            return {
                "execution_id": None,
                "state": "failed",
                "output_summary": "An unexpected error occurred. Please try again.",
                "data": {},
                "requires_confirmation": False,
                "confirmation_token": None,
                "trace_id": trace_id,
            }

    async def resume_after_confirmation(
        self,
        db: AsyncSession,
        token: UUID,
        tenant_id: UUID,
    ) -> dict:
        """Resume execution after user confirmation."""
        trace_id = trace_id_ctx.get("")

        result = await context_manager.validate_confirmation_token(db, token, tenant_id)
        if result is None:
            return {
                "execution_id": None,
                "state": "failed",
                "output_summary": "Confirmation token is expired or invalid.",
                "trace_id": trace_id,
            }

        context, execution = result

        # Transition back to RUNNING
        await state_machine.transition(
            db, execution, ExecutionState.RUNNING,
            actor="user_confirmation",
            detail={"confirmed": True},
        )
        execution.confirmed_at = datetime.now(timezone.utc)

        # Update context to confirmed
        context = context.model_copy(update={"confirmed": True})

        # Re-run executor
        handler_result = await executor.run(db, context, execution)

        return {
            "execution_id": str(execution.id),
            "state": execution.state.value,
            "output_summary": handler_result.output_summary,
            "data": handler_result.data,
            "requires_confirmation": False,
            "confirmation_token": None,
            "trace_id": trace_id,
        }

    async def cancel_confirmation(
        self,
        db: AsyncSession,
        token: UUID,
        tenant_id: UUID,
    ) -> dict:
        """Cancel a pending confirmation."""
        trace_id = trace_id_ctx.get("")

        result = await context_manager.validate_confirmation_token(db, token, tenant_id)
        if result is None:
            return {
                "execution_id": None,
                "state": "failed",
                "output_summary": "Confirmation token is expired or invalid.",
                "trace_id": trace_id,
            }

        context, execution = result

        await state_machine.transition(
            db, execution, ExecutionState.FAILED,
            actor="user_cancellation",
            detail={"reason": "user_cancelled_confirmation"},
        )
        await db.commit()

        return {
            "execution_id": str(execution.id),
            "state": "failed",
            "output_summary": "Action cancelled by user.",
            "trace_id": trace_id,
        }

    async def approve_execution(
        self,
        db: AsyncSession,
        execution_id: UUID,
        tenant_id: UUID,
        approver_id: UUID,
    ) -> dict:
        """Approve a pending execution."""
        trace_id = trace_id_ctx.get("")

        loaded = await context_manager.load_context(db, execution_id, tenant_id)
        if loaded is None:
            return {"state": "failed", "output_summary": "Execution not found."}

        context, execution = loaded

        if execution.state != ExecutionState.WAITING_APPROVAL:
            return {
                "state": "failed",
                "output_summary": f"Execution is in state '{execution.state.value}', not waiting_approval.",
            }

        execution.approved_by = approver_id
        execution.approved_at = datetime.now(timezone.utc)

        await state_machine.transition(
            db, execution, ExecutionState.RESUMED,
            actor=str(approver_id),
            detail={"approved_by": str(approver_id)},
        )

        # Delete SLA timer
        from app.services import cache as cache_svc
        await cache_svc.delete(f"sla:{execution_id}")

        # Transition RESUMED → RUNNING and run executor
        context = context.model_copy(update={"confirmed": True})
        handler_result = await executor.run(db, context, execution)

        return {
            "execution_id": str(execution.id),
            "state": execution.state.value,
            "output_summary": handler_result.output_summary,
            "data": handler_result.data,
            "trace_id": trace_id,
        }

    async def reject_execution(
        self,
        db: AsyncSession,
        execution_id: UUID,
        tenant_id: UUID,
        approver_id: UUID,
        reason: str = "Rejected by approver",
    ) -> dict:
        """Reject a pending execution."""
        trace_id = trace_id_ctx.get("")

        loaded = await context_manager.load_context(db, execution_id, tenant_id)
        if loaded is None:
            return {"state": "failed", "output_summary": "Execution not found."}

        context, execution = loaded

        if execution.state != ExecutionState.WAITING_APPROVAL:
            return {
                "state": "failed",
                "output_summary": f"Execution is in state '{execution.state.value}', not waiting_approval.",
            }

        await state_machine.transition(
            db, execution, ExecutionState.FAILED,
            actor=str(approver_id),
            detail={"reason": reason, "rejected_by": str(approver_id)},
        )

        from app.services import cache as cache_svc
        await cache_svc.delete(f"sla:{execution_id}")

        await db.commit()

        return {
            "execution_id": str(execution.id),
            "state": "failed",
            "output_summary": f"Execution rejected: {reason}",
            "trace_id": trace_id,
        }


# Module-level singleton
orchestrator = Orchestrator()


# Backward-compat function
async def orchestrate_execution(
    tenant_id: str,
    persona: str,
    query: str,
    metadata: dict | None = None,
    confirmed: bool = False,
    db: AsyncSession | None = None,
) -> dict:
    """Backward-compatible wrapper for the orchestrator."""
    if db is None:
        return {
            "status": "error",
            "message": "DB session required for orchestration.",
        }

    request = ExecuteRequest(
        tenant_id=UUID(tenant_id),
        persona=PersonaType(persona),
        query=query,
        metadata=metadata or {},
        confirmed=confirmed,
    )
    return await orchestrator.execute(db, request)

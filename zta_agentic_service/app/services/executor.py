"""Template-driven executor runtime for agent workflows."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.invariants import ChainDepthExceededViolation, InvariantContext, check_chain_depth
from app.core.logging import get_logger
from app.db.enums import ExecutionState
from app.db.models import AgentExecution, ExecutionStep
from app.schemas.execution import ExecutionContext, HandlerResult
from app.services import registry_service
from app.services.context_manager import context_manager
from app.services.state_machine import state_machine
from app.services.step_executor import StepExecutor
from app.services.template_validator import template_validator

logger = get_logger(__name__)


class HandlerNotFoundError(Exception):
    """Backward-compatible exception type kept for older imports."""


class Executor:
    """Runs template-configured workflows with execution tracking."""

    async def run(
        self,
        db: AsyncSession,
        context: ExecutionContext,
        execution: AgentExecution,
    ) -> HandlerResult:
        settings = get_settings()

        try:
            template = await registry_service.get_template_config(
                db,
                execution.agent_id,
                execution.tenant_id,
            )
            if not template:
                await state_machine.transition(
                    db,
                    execution,
                    ExecutionState.FAILED,
                    actor="executor",
                    detail={"error": "missing_template_config"},
                )
                await db.commit()
                return HandlerResult(
                    success=False,
                    output_summary="Agent template is missing or not enabled for this tenant.",
                    data={"error": "missing_template_config"},
                )

            validation = template_validator.validate(template)
            if not validation.valid:
                await state_machine.transition(
                    db,
                    execution,
                    ExecutionState.FAILED,
                    actor="executor",
                    detail={"error": "invalid_template", "errors": validation.errors},
                )
                await db.commit()
                return HandlerResult(
                    success=False,
                    output_summary="Template validation failed at runtime.",
                    data={"errors": validation.errors, "warnings": validation.warnings},
                )

            if execution.state != ExecutionState.RUNNING:
                await state_machine.transition(
                    db,
                    execution,
                    ExecutionState.RUNNING,
                    actor="executor",
                    detail={"agent_id": execution.agent_id},
                )
                # Persist execution row and initial transitions before step loop so
                # downstream transaction rollback does not erase the execution record.
                await db.commit()

            is_risky = bool(template.get("is_risky", False))
            requires_confirmation = bool(template.get("requires_confirmation", False))
            requires_approval = bool(template.get("requires_approval", False))

            if is_risky and requires_confirmation and not context.confirmed:
                token = await context_manager.set_confirmation_token(db, execution)
                await state_machine.transition(
                    db,
                    execution,
                    ExecutionState.WAITING_CONFIRMATION,
                    actor="executor",
                    detail={"reason": "risky_action_requires_confirmation"},
                )
                await db.commit()
                return HandlerResult(
                    success=False,
                    output_summary="This action requires confirmation before proceeding.",
                    requires_confirmation=True,
                    data={"confirmation_token": str(token)},
                )

            if requires_approval and execution.approved_at is None and execution.state != ExecutionState.RESUMED:
                await state_machine.transition(
                    db,
                    execution,
                    ExecutionState.WAITING_APPROVAL,
                    actor="executor",
                    detail={"reason": "requires_manager_approval"},
                )
                try:
                    from app.services import cache as cache_svc

                    sla_hours = int(template.get("approval_sla_hours", 4))
                    await cache_svc.set(
                        f"sla:{execution.id}",
                        {"execution_id": str(execution.id), "agent_id": execution.agent_id},
                        ttl_seconds=max(1, sla_hours) * 3600,
                    )
                except Exception:
                    pass

                await db.commit()
                return HandlerResult(
                    success=False,
                    output_summary="This action requires manager approval. Request submitted.",
                    data={"execution_id": str(execution.id), "awaiting": "approval"},
                )

            inv_ctx = InvariantContext(
                tenant_id=str(context.tenant_id),
                execution_id=str(context.execution_id),
                chain_depth=context.chain_depth,
            )
            check_chain_depth(inv_ctx)

            steps = template.get("steps", []) or []
            step_id_to_index = {
                str(step.get("step_id")): idx
                for idx, step in enumerate(steps)
                if isinstance(step, dict) and step.get("step_id")
            }

            outputs = self._build_initial_outputs(template, context)
            allowlist = (context.metadata or {}).get("submit_api_allowlist", [])
            step_executor = StepExecutor(
                db=db,
                template=template,
                endpoint_allowlist=allowlist if isinstance(allowlist, list) else [],
            )

            step_position = 0
            hop_count = 0
            step_row_index = 0
            max_hops = max(1, len(steps) * 5)
            max_execution_ms = int((template.get("constraints", {}) or {}).get("max_execution_ms", 0))
            timeout_seconds = float(settings.EXECUTION_TIMEOUT_SECONDS)
            if max_execution_ms > 0:
                timeout_seconds = min(timeout_seconds, max_execution_ms / 1000.0)

            while step_position < len(steps):
                hop_count += 1
                if hop_count > max_hops:
                    raise RuntimeError("Step chain exceeded safety limit")

                step = steps[step_position]
                step_name = str(step.get("step_id", step.get("step_name", f"step_{step_row_index}")))
                step_row = ExecutionStep(
                    execution_id=execution.id,
                    tenant_id=execution.tenant_id,
                    step_name=step_name,
                    step_index=step_row_index,
                    state=ExecutionState.RUNNING,
                    input_snapshot=step,
                )
                db.add(step_row)
                await db.flush()

                started = time.perf_counter()
                try:
                    async with asyncio.timeout(timeout_seconds):
                        step_result = await step_executor.execute_step(step, context, outputs)
                    outputs.update(step_result)

                    duration_ms = int((time.perf_counter() - started) * 1000)
                    step_row.state = ExecutionState.COMPLETED
                    step_row.output_snapshot = step_result
                    step_row.completed_at = datetime.now(UTC)
                    step_row.duration_ms = duration_ms

                    next_step = step_result.get("next_step")
                    if isinstance(next_step, str) and next_step in step_id_to_index:
                        step_position = step_id_to_index[next_step]
                    else:
                        step_position += 1
                    step_row_index += 1
                except asyncio.TimeoutError:
                    duration_ms = int((time.perf_counter() - started) * 1000)
                    step_row.state = ExecutionState.FAILED
                    step_row.error_detail = f"Step timed out after {timeout_seconds:.2f}s"
                    step_row.duration_ms = duration_ms
                    step_row.completed_at = datetime.now(UTC)

                    await self._run_template_rollback(db, template, context, outputs)
                    await state_machine.transition(
                        db,
                        execution,
                        ExecutionState.FAILED,
                        actor="executor",
                        detail={"error": "execution_timeout", "step": step_name},
                    )
                    await db.commit()
                    return HandlerResult(
                        success=False,
                        output_summary="Execution timed out. Please try again.",
                        data={"error": "timeout", "failed_step": step_name},
                    )
                except Exception as exc:
                    duration_ms = int((time.perf_counter() - started) * 1000)
                    step_row.state = ExecutionState.FAILED
                    step_row.error_detail = str(exc)
                    step_row.duration_ms = duration_ms
                    step_row.completed_at = datetime.now(UTC)

                    # Clear aborted transaction state before writing failure updates.
                    try:
                        await db.rollback()
                    except Exception:
                        pass

                    await self._run_template_rollback(db, template, context, outputs)
                    await state_machine.transition(
                        db,
                        execution,
                        ExecutionState.FAILED,
                        actor="executor",
                        detail={"error": str(exc), "step": step_name},
                    )
                    await db.commit()
                    return HandlerResult(
                        success=False,
                        output_summary="Execution failed while running template step.",
                        data={"error": str(exc), "failed_step": step_name},
                    )

            output_schema = template.get("output_schema", {}) or {}
            final_data: dict[str, Any]
            if isinstance(output_schema, dict) and output_schema:
                final_data = {key: outputs.get(key) for key in output_schema.keys()}
            else:
                final_data = outputs

            output_summary = str(final_data.get("summary") or outputs.get("summary") or "Execution completed.")

            execution.output_payload = final_data
            execution.output_summary = output_summary

            await state_machine.transition(
                db,
                execution,
                ExecutionState.COMPLETED,
                actor="executor",
                detail={"duration_ms": execution.duration_ms, "template": execution.agent_id},
            )
            await db.commit()

            return HandlerResult(success=True, output_summary=output_summary, data=final_data)

        except ChainDepthExceededViolation:
            await state_machine.transition(
                db,
                execution,
                ExecutionState.FAILED,
                actor="executor",
                detail={"error": "chain_depth_exceeded"},
            )
            await db.commit()
            raise

        except Exception as exc:
            logger.error(
                "executor_unhandled_error",
                extra={
                    "detail": {
                        "execution_id": str(execution.id),
                        "error": str(exc),
                        "type": type(exc).__name__,
                    }
                },
            )
            try:
                await db.rollback()
            except Exception:
                pass

            try:
                await state_machine.transition(
                    db,
                    execution,
                    ExecutionState.FAILED,
                    actor="executor",
                    detail={"error": str(exc)},
                )
                await db.commit()
            except Exception:
                pass

            return HandlerResult(
                success=False,
                output_summary="An internal error occurred. Please try again.",
                data={"error": "internal_error"},
            )

    def _build_initial_outputs(
        self,
        template: dict[str, Any],
        context: ExecutionContext,
    ) -> dict[str, Any]:
        input_schema = template.get("input_schema", {}) or {}
        constraints = template.get("constraints", {}) or {}
        tokenize_fields = set(constraints.get("tokenize_fields", []) or [])

        raw_inputs: dict[str, Any] = {}
        metadata = context.metadata or {}

        for field_name, cfg in input_schema.items():
            if not isinstance(cfg, dict):
                continue

            source = cfg.get("source")
            required = bool(cfg.get("required", False))
            default = cfg.get("default")

            value = None
            if source:
                value = self._resolve_source(source, context)
            elif isinstance(metadata, dict) and field_name in metadata:
                value = metadata.get(field_name)
            else:
                value = default

            if value is None and required:
                raise ValueError(f"Missing required input field: {field_name}")

            raw_inputs[field_name] = value
            if cfg.get("sensitive", False):
                tokenize_fields.add(field_name)

        tokenized_input: dict[str, Any] = dict(raw_inputs)
        for field_name in tokenize_fields:
            if field_name in tokenized_input and tokenized_input[field_name] is not None:
                tokenized_input[field_name] = f"__TOKEN_{field_name.upper()}__"

        return {
            **raw_inputs,
            "tokenized_input": tokenized_input,
            "tenant_id": str(context.tenant_id),
            "persona": context.persona.value,
            "execution_id": str(context.execution_id),
            "query": context.query,
        }

    def _resolve_source(self, source: str, context: ExecutionContext) -> Any:
        source = str(source)
        metadata = context.metadata or {}

        if source == "context.tenant_id":
            return str(context.tenant_id)
        if source == "context.persona":
            return context.persona.value
        if source == "context.execution_id":
            return str(context.execution_id)
        if source == "context.query":
            return context.query

        if source.startswith("context."):
            key = source.split("context.", 1)[1]
            if key == "persona_id":
                return metadata.get("persona_id", context.persona.value)
            return metadata.get(key)

        return metadata.get(source)

    async def _run_template_rollback(
        self,
        db: AsyncSession,
        template: dict[str, Any],
        context: ExecutionContext,
        outputs: dict[str, Any],
    ) -> None:
        rollback_steps = template.get("rollback_steps", []) or []
        if not rollback_steps:
            return

        step_executor = StepExecutor(db=db, template=template)
        for rollback_step in rollback_steps:
            try:
                rollback_result = await step_executor.execute_step(rollback_step, context, outputs)
                outputs.update(rollback_result)
            except Exception as exc:
                logger.warning(
                    "rollback_step_failed",
                    extra={
                        "detail": {
                            "execution_id": str(context.execution_id),
                            "step": rollback_step.get("step_id"),
                            "error": str(exc),
                        }
                    },
                )

    async def _load_handler(self, agent_id: str) -> None:
        """Backward-compatible shim; handlers are no longer used."""
        raise HandlerNotFoundError(f"Template runtime does not load handler classes: {agent_id}")

    async def _run_rollback_chain(self, db: AsyncSession, execution: AgentExecution) -> None:
        """Backward-compatible shim for old rollback API."""
        return None


executor = Executor()

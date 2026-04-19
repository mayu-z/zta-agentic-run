"""Tests for template-driven executor runtime."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.db.enums import ExecutionState, PersonaType
from app.schemas.execution import ExecutionContext
from app.services.executor import Executor


def _make_context(
    agent_id: str = "leave_balance_v1",
    confirmed: bool = False,
    chain_depth: int = 0,
) -> ExecutionContext:
    return ExecutionContext(
        execution_id=uuid.uuid4(),
        tenant_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
        persona=PersonaType.STAFF,
        query=f"test query for {agent_id}",
        config_version_id=uuid.uuid4(),
        definition_version_id=uuid.uuid4(),
        chain_depth=chain_depth,
        confirmed=confirmed,
    )


def _make_execution(
    agent_id: str = "leave_balance_v1",
    state: ExecutionState = ExecutionState.VALIDATED,
) -> MagicMock:
    exe = MagicMock()
    exe.id = uuid.uuid4()
    exe.tenant_id = uuid.UUID("00000000-0000-0000-0000-000000000001")
    exe.agent_id = agent_id
    exe.state = state
    exe.started_at = datetime.now(timezone.utc)
    exe.completed_at = None
    exe.duration_ms = None
    exe.error_detail = None
    exe.output_summary = None
    exe.output_payload = None
    exe.approved_at = None
    return exe


def _make_template(*, risky: bool = False, requires_approval: bool = False) -> dict:
    return {
        "agent_id": "template_agent_v1",
        "agent_name": "Template Agent",
        "allowed_personas": ["staff", "admin"],
        "requires_confirmation": risky,
        "requires_approval": requires_approval,
        "is_risky": risky,
        "intent_keywords": ["test", "template", "agent"],
        "input_schema": {
            "query": {"type": "string", "source": "context.query", "required": True},
        },
        "steps": [
            {
                "step_id": "render",
                "type": "compute",
                "operation": "concat",
                "input": ["Test", " completed"],
                "output_key": "summary",
            }
        ],
        "output_schema": {"summary": {"type": "string"}},
        "rollback_steps": [],
        "constraints": {"max_execution_ms": 10000, "llm_sees_raw_data": False},
    }


def _mock_settings(timeout_seconds: float = 30) -> MagicMock:
    s = MagicMock()
    s.EXECUTION_TIMEOUT_SECONDS = timeout_seconds
    s.MAX_CHAIN_DEPTH = 3
    return s


def _make_db_mock() -> AsyncMock:
    db = AsyncMock()
    db.add = MagicMock()
    return db


class TestExecutor:
    @pytest.mark.asyncio
    async def test_leave_balance_executes_successfully(self) -> None:
        executor = Executor()

        with (
            patch("app.services.executor.get_settings", return_value=_mock_settings()),
            patch("app.core.invariants.get_settings", return_value=_mock_settings()),
            patch("app.services.executor.registry_service.get_template_config", new_callable=AsyncMock, return_value=_make_template()),
            patch("app.services.executor.state_machine") as mock_sm,
        ):
            mock_sm.transition = AsyncMock(
                side_effect=lambda db, exe, state, **kw: setattr(exe, "state", state) or exe
            )

            context = _make_context(confirmed=True)
            execution = _make_execution()
            db = _make_db_mock()

            result = await executor.run(db, context, execution)
            assert result.success is True
            assert "Test completed" in result.output_summary

    @pytest.mark.asyncio
    async def test_risky_handler_requires_confirmation(self) -> None:
        executor = Executor()

        with (
            patch("app.services.executor.get_settings", return_value=_mock_settings()),
            patch("app.services.executor.registry_service.get_template_config", new_callable=AsyncMock, return_value=_make_template(risky=True)),
            patch("app.services.executor.state_machine") as mock_sm,
            patch("app.services.executor.context_manager") as mock_cm,
        ):
            mock_sm.transition = AsyncMock(
                side_effect=lambda db, exe, state, **kw: setattr(exe, "state", state) or exe
            )
            mock_cm.set_confirmation_token = AsyncMock(return_value=uuid.uuid4())

            context = _make_context(agent_id="upi_payment_v1", confirmed=False)
            execution = _make_execution(agent_id="upi_payment_v1")
            db = _make_db_mock()

            result = await executor.run(db, context, execution)
            assert result.requires_confirmation is True
            assert "confirmation" in result.output_summary.lower()

    @pytest.mark.asyncio
    async def test_risky_handler_executes_after_confirmation(self) -> None:
        executor = Executor()

        with (
            patch("app.services.executor.get_settings", return_value=_mock_settings()),
            patch("app.core.invariants.get_settings", return_value=_mock_settings()),
            patch("app.services.executor.registry_service.get_template_config", new_callable=AsyncMock, return_value=_make_template(risky=True)),
            patch("app.services.executor.state_machine") as mock_sm,
        ):
            mock_sm.transition = AsyncMock(
                side_effect=lambda db, exe, state, **kw: setattr(exe, "state", state) or exe
            )

            context = _make_context(agent_id="upi_payment_v1", confirmed=True)
            execution = _make_execution(agent_id="upi_payment_v1")
            db = _make_db_mock()

            result = await executor.run(db, context, execution)
            assert result.success is True

    @pytest.mark.asyncio
    async def test_handler_failure_triggers_rollback(self) -> None:
        executor = Executor()
        bad_template = _make_template()
        bad_template["steps"] = [{"step_id": "bad", "type": "unknown", "output_key": "x"}]

        with (
            patch("app.services.executor.get_settings", return_value=_mock_settings()),
            patch("app.services.executor.registry_service.get_template_config", new_callable=AsyncMock, return_value=bad_template),
            patch("app.services.executor.state_machine") as mock_sm,
            patch.object(executor, "_run_template_rollback", new_callable=AsyncMock),
        ):
            mock_sm.transition = AsyncMock(
                side_effect=lambda db, exe, state, **kw: setattr(exe, "state", state) or exe
            )

            context = _make_context()
            execution = _make_execution()
            db = _make_db_mock()

            result = await executor.run(db, context, execution)
            assert result.success is False

    @pytest.mark.asyncio
    async def test_chain_depth_exceeded_raises(self) -> None:
        from app.core.invariants import ChainDepthExceededViolation

        executor = Executor()

        with (
            patch("app.services.executor.get_settings", return_value=_mock_settings()),
            patch("app.core.invariants.get_settings", return_value=_mock_settings()),
            patch("app.services.executor.registry_service.get_template_config", new_callable=AsyncMock, return_value=_make_template()),
            patch("app.services.executor.state_machine") as mock_sm,
        ):
            mock_sm.transition = AsyncMock(
                side_effect=lambda db, exe, state, **kw: setattr(exe, "state", state) or exe
            )

            context = _make_context(chain_depth=100)
            execution = _make_execution()
            db = _make_db_mock()

            with pytest.raises(ChainDepthExceededViolation):
                await executor.run(db, context, execution)

    @pytest.mark.asyncio
    async def test_timeout_triggers_failed_state(self) -> None:
        executor = Executor()

        async def slow_step(*args, **kwargs):
            await asyncio.sleep(0.1)
            return {"summary": "slow"}

        with (
            patch("app.services.executor.get_settings", return_value=_mock_settings(timeout_seconds=0.01)),
            patch("app.core.invariants.get_settings", return_value=_mock_settings(timeout_seconds=0.01)),
            patch("app.services.executor.registry_service.get_template_config", new_callable=AsyncMock, return_value=_make_template()),
            patch("app.services.executor.state_machine") as mock_sm,
            patch("app.services.executor.StepExecutor.execute_step", side_effect=slow_step),
        ):
            mock_sm.transition = AsyncMock(
                side_effect=lambda db, exe, state, **kw: setattr(exe, "state", state) or exe
            )

            context = _make_context()
            execution = _make_execution()
            db = _make_db_mock()

            result = await executor.run(db, context, execution)
            assert result.success is False
            assert "timed out" in result.output_summary.lower()

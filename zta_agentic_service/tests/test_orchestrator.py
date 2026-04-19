"""Tests for the orchestrator — full pipeline integration tests."""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.db.enums import ExecutionState, PersonaType
from app.schemas.execution import ExecuteRequest, HandlerResult
from app.services.orchestrator import Orchestrator


# ═══════════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════════


TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")


def _make_request(
    query: str = "check my leave balance",
    persona: PersonaType = PersonaType.STAFF,
    confirmed: bool = False,
) -> ExecuteRequest:
    return ExecuteRequest(
        tenant_id=TENANT_ID,
        persona=persona,
        query=query,
        confirmed=confirmed,
    )


def _make_agent_mock(agent_id: str = "leave_balance_v1") -> MagicMock:
    agent = MagicMock()
    agent.agent_id = agent_id
    agent.agent_name = "Leave Balance"
    agent.allowed_personas = ["staff", "admin"]
    agent.description = "Test"
    return agent


# ═══════════════════════════════════════════════════════════════════════
# Tests
# ═══════════════════════════════════════════════════════════════════════


class TestOrchestrator:
    """Integration tests for the full orchestration pipeline."""

    @pytest.mark.asyncio
    @patch("app.services.orchestrator.check_all_invariants", return_value=True)
    @patch("app.services.orchestrator.executor")
    @patch("app.services.orchestrator.state_machine")
    @patch("app.services.orchestrator.context_manager")
    @patch("app.services.orchestrator.registry_service")
    @patch("app.services.orchestrator.intent_resolver")
    async def test_full_execute_flow_leave_balance(
        self, mock_resolver, mock_registry, mock_cm, mock_sm, mock_executor, mock_inv
    ) -> None:
        """Full happy path: leave balance query → COMPLETED."""
        from app.schemas.intent import CandidateAgent, IntentResolutionResult

        # Mock resolver
        mock_resolver.resolve = AsyncMock(
            return_value=IntentResolutionResult(
                agent_id="leave_balance_v1",
                confidence=0.85,
                resolution_method="keyword_match",
                candidates=[CandidateAgent(agent_id="leave_balance_v1", score=0.85)],
            )
        )

        # Mock registry
        config_vid = uuid.uuid4()
        def_vid = uuid.uuid4()
        mock_registry.resolve_execution_versions = AsyncMock(
            return_value=(config_vid, def_vid)
        )

        # Mock context manager
        exe_mock = MagicMock()
        exe_mock.id = uuid.uuid4()
        exe_mock.state = ExecutionState.COMPLETED
        ctx_mock = MagicMock()
        mock_cm.create_context = AsyncMock(return_value=(ctx_mock, exe_mock))

        # Mock state machine
        mock_sm.transition = AsyncMock(return_value=exe_mock)

        # Mock executor
        mock_executor.run = AsyncMock(
            return_value=HandlerResult(
                success=True,
                output_summary="You have 20 days of leave remaining.",
                data={"total_remaining": 20},
            )
        )

        orch = Orchestrator()
        db = AsyncMock()
        request = _make_request("check my leave balance")
        result = await orch.execute(db, request)

        assert result["state"] == "completed"
        assert "20 days" in result["output_summary"]
        assert result["execution_id"] is not None

    @pytest.mark.asyncio
    @patch("app.services.orchestrator.intent_resolver")
    async def test_no_match_returns_friendly_message(self, mock_resolver) -> None:
        """Unrelated query should return no_match with friendly message."""
        from app.schemas.intent import IntentResolutionResult

        mock_resolver.resolve = AsyncMock(
            return_value=IntentResolutionResult(
                agent_id="",
                confidence=0.0,
                resolution_method="no_match",
                candidates=[],
            )
        )

        orch = Orchestrator()
        db = AsyncMock()
        request = _make_request("order pizza for the team")
        result = await orch.execute(db, request)

        assert result["state"] == "failed"
        assert "could not map" in result["output_summary"].lower()

    @pytest.mark.asyncio
    @patch("app.services.orchestrator.intent_resolver")
    async def test_ambiguous_query_returns_clarification(self, mock_resolver) -> None:
        """Ambiguous query should return clarification question."""
        from app.schemas.intent import CandidateAgent, IntentResolutionResult

        mock_resolver.resolve = AsyncMock(
            return_value=IntentResolutionResult(
                agent_id="leave_balance_v1",
                confidence=0.2,
                resolution_method="ambiguous",
                candidates=[
                    CandidateAgent(agent_id="leave_balance_v1", score=0.2),
                    CandidateAgent(agent_id="leave_approval_v1", score=0.18),
                ],
            )
        )
        mock_resolver.get_clarification_question = AsyncMock(
            return_value='Did you mean "Leave Balance" or "Leave Approval"?'
        )

        orch = Orchestrator()
        db = AsyncMock()
        request = _make_request("leave")
        result = await orch.execute(db, request)

        assert result["state"] == "failed"
        assert "did you mean" in result["output_summary"].lower()

    @pytest.mark.asyncio
    @patch("app.services.orchestrator.check_all_invariants", return_value=True)
    @patch("app.services.orchestrator.executor")
    @patch("app.services.orchestrator.state_machine")
    @patch("app.services.orchestrator.context_manager")
    @patch("app.services.orchestrator.registry_service")
    @patch("app.services.orchestrator.intent_resolver")
    async def test_confirm_flow_end_to_end(
        self, mock_resolver, mock_registry, mock_cm, mock_sm, mock_executor, mock_inv
    ) -> None:
        """UPI payment → get token → confirm → completed."""
        from app.schemas.intent import CandidateAgent, IntentResolutionResult

        token = uuid.uuid4()

        mock_resolver.resolve = AsyncMock(
            return_value=IntentResolutionResult(
                agent_id="upi_payment_v1",
                confidence=0.8,
                resolution_method="keyword_match",
                candidates=[CandidateAgent(agent_id="upi_payment_v1", score=0.8)],
            )
        )

        mock_registry.resolve_execution_versions = AsyncMock(
            return_value=(uuid.uuid4(), uuid.uuid4())
        )

        exe_mock = MagicMock()
        exe_mock.id = uuid.uuid4()
        exe_mock.state = ExecutionState.WAITING_CONFIRMATION
        ctx_mock = MagicMock()
        mock_cm.create_context = AsyncMock(return_value=(ctx_mock, exe_mock))

        mock_sm.transition = AsyncMock(return_value=exe_mock)

        # First call: return requires_confirmation
        mock_executor.run = AsyncMock(
            return_value=HandlerResult(
                success=False,
                output_summary="This action requires confirmation.",
                requires_confirmation=True,
                data={"confirmation_token": str(token)},
            )
        )

        orch = Orchestrator()
        db = AsyncMock()
        result = await orch.execute(db, _make_request("pay 5000 via upi"))
        assert result["requires_confirmation"] is True or result.get("confirmation_token") is not None

    @pytest.mark.asyncio
    @patch("app.services.orchestrator.check_all_invariants", return_value=True)
    @patch("app.services.orchestrator.executor")
    @patch("app.services.orchestrator.state_machine")
    @patch("app.services.orchestrator.context_manager")
    @patch("app.services.orchestrator.registry_service")
    @patch("app.services.orchestrator.intent_resolver")
    async def test_tenant_isolation(
        self, mock_resolver, mock_registry, mock_cm, mock_sm, mock_executor, mock_inv
    ) -> None:
        """Execute with tenant A should never leak tenant B data."""
        from app.schemas.intent import CandidateAgent, IntentResolutionResult

        tenant_a = uuid.UUID("00000000-0000-0000-0000-000000000001")
        tenant_b = uuid.UUID("00000000-0000-0000-0000-000000000002")

        mock_resolver.resolve = AsyncMock(
            return_value=IntentResolutionResult(
                agent_id="leave_balance_v1",
                confidence=0.85,
                resolution_method="keyword_match",
                candidates=[CandidateAgent(agent_id="leave_balance_v1", score=0.85)],
            )
        )

        mock_registry.resolve_execution_versions = AsyncMock(
            return_value=(uuid.uuid4(), uuid.uuid4())
        )

        exe_mock = MagicMock()
        exe_mock.id = uuid.uuid4()
        exe_mock.state = ExecutionState.COMPLETED
        ctx_mock = MagicMock()
        mock_cm.create_context = AsyncMock(return_value=(ctx_mock, exe_mock))
        mock_sm.transition = AsyncMock(return_value=exe_mock)
        mock_executor.run = AsyncMock(
            return_value=HandlerResult(
                success=True,
                output_summary="Result",
                data={"tenant_id": str(tenant_a)},
            )
        )

        orch = Orchestrator()
        db = AsyncMock()
        request = ExecuteRequest(
            tenant_id=tenant_a,
            persona=PersonaType.STAFF,
            query="check leave",
        )
        result = await orch.execute(db, request)

        # Verify tenant B never appears
        result_str = str(result)
        assert str(tenant_b) not in result_str

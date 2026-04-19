"""
Tests for the intent resolver — scoring, thresholds, and edge cases.

These tests use mocked registry data to test the resolver in isolation
from the database.
"""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.db.enums import PersonaType
from app.schemas.intent import CandidateAgent, IntentResolutionResult
from app.services.intent_resolver import (
    CONFIDENT_THRESHOLD,
    _compute_context_score,
    _compute_keyword_score,
    _compute_persona_score,
    _score_candidate,
    get_clarification_question,
    resolve,
)


# ═══════════════════════════════════════════════════════════════════════
# Helpers — mock AgentDefinition objects
# ═══════════════════════════════════════════════════════════════════════


def _make_agent(
    agent_id: str,
    allowed_personas: list[str],
    description: str = "",
) -> MagicMock:
    """Create a mock AgentDefinition with required attributes."""
    agent = MagicMock()
    agent.agent_id = agent_id
    agent.agent_name = agent_id.replace("_v1", "").replace("_", " ").title()
    agent.allowed_personas = allowed_personas
    agent.description = description
    return agent


# ═══════════════════════════════════════════════════════════════════════
# Unit tests — scoring functions
# ═══════════════════════════════════════════════════════════════════════


class TestKeywordScoring:
    """Tests for the keyword scoring function."""

    def test_leave_balance_keywords(self) -> None:
        """'check my leave balance' should score > 0 for leave_balance_v1."""
        score = _compute_keyword_score("check my leave balance", "leave_balance_v1")
        assert score > 0.0

    def test_no_match_returns_zero(self) -> None:
        """A completely unrelated query should score 0."""
        score = _compute_keyword_score("the weather is nice today", "leave_balance_v1")
        assert score == 0.0

    def test_payment_keywords(self) -> None:
        """'upi payment' should score > 0 for upi_payment_v1."""
        score = _compute_keyword_score("I need to make a upi payment", "upi_payment_v1")
        assert score > 0.0

    def test_multi_word_keyword(self) -> None:
        """Multi-word keywords match as substrings."""
        score = _compute_keyword_score("please check leave for me", "leave_balance_v1")
        assert score > 0.0  # "leave" matches


class TestPersonaScoring:
    """Tests for the persona scoring function."""

    def test_allowed_persona(self) -> None:
        agent = _make_agent("test_v1", ["staff", "admin"])
        score = _compute_persona_score(PersonaType.STAFF, agent)
        assert score == 1.0

    def test_excluded_persona(self) -> None:
        agent = _make_agent("test_v1", ["admin", "system"])
        score = _compute_persona_score(PersonaType.STUDENT, agent)
        assert score == 0.0


class TestContextScoring:
    """Tests for the context scoring function."""

    def test_long_query_boost(self) -> None:
        score = _compute_context_score(
            "can you please help me check my leave balance for this month", "leave_balance_v1"
        )
        assert score >= 0.1  # > 5 words

    def test_question_mark_boost(self) -> None:
        score = _compute_context_score("what is my leave balance?", "leave_balance_v1")
        assert score >= 0.05


class TestScoringCombined:
    """Tests for the combined scoring pipeline."""

    def test_excluded_persona_returns_none(self) -> None:
        agent = _make_agent("payroll_query_v1", ["admin", "system"])
        result = _score_candidate("process payroll", PersonaType.STUDENT, agent)
        assert result is None

    def test_valid_candidate_returns_score(self) -> None:
        agent = _make_agent("leave_balance_v1", ["staff", "admin"])
        result = _score_candidate("check my leave balance", PersonaType.STAFF, agent)
        assert result is not None
        assert result.score > 0.0
        assert "keyword" in result.score_breakdown


# ═══════════════════════════════════════════════════════════════════════
# Integration tests — full resolve pipeline (mocked DB)
# ═══════════════════════════════════════════════════════════════════════


class TestResolver:
    """Tests for the full resolve() pipeline."""

    @pytest.mark.asyncio
    async def test_keyword_match_leave_balance(self) -> None:
        """
        Input: persona=staff, query="check my leave balance"
        Expected: agent_id=leave_balance_v1, confidence >= 0.3
        """
        agents = [
            _make_agent("leave_balance_v1", ["staff", "admin"]),
            _make_agent("leave_approval_v1", ["staff", "admin"]),
            _make_agent("upi_payment_v1", ["staff", "admin"]),
        ]

        with patch(
            "app.services.intent_resolver.registry_service.get_enabled_agents_for_tenant",
            new_callable=AsyncMock,
            return_value=agents,
        ):
            db = AsyncMock()
            result = await resolve(
                db,
                tenant_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
                persona=PersonaType.STAFF,
                query="check my leave balance",
            )
            assert result.agent_id == "leave_balance_v1"
            assert result.confidence >= CONFIDENT_THRESHOLD
            assert result.resolution_method == "keyword_match"

    @pytest.mark.asyncio
    async def test_keyword_match_payment(self) -> None:
        """
        Input: persona=staff, query="I need to make a upi payment"
        Expected: agent_id=upi_payment_v1, confidence >= 0.3
        """
        agents = [
            _make_agent("leave_balance_v1", ["staff", "admin"]),
            _make_agent("upi_payment_v1", ["staff", "admin"]),
            _make_agent("meeting_scheduler_v1", ["staff", "admin", "student"]),
        ]

        with patch(
            "app.services.intent_resolver.registry_service.get_enabled_agents_for_tenant",
            new_callable=AsyncMock,
            return_value=agents,
        ):
            db = AsyncMock()
            result = await resolve(
                db,
                tenant_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
                persona=PersonaType.STAFF,
                query="I need to make a upi payment",
            )
            assert result.agent_id == "upi_payment_v1"
            assert result.confidence >= CONFIDENT_THRESHOLD
            assert result.resolution_method == "keyword_match"

    @pytest.mark.asyncio
    async def test_persona_exclusion(self) -> None:
        """
        Input: persona=student, query="process payroll"
        Expected: no_match (student not in payroll_query_v1 allowed_personas)
        """
        agents = [
            _make_agent("payroll_query_v1", ["admin", "system"]),
        ]

        with patch(
            "app.services.intent_resolver.registry_service.get_enabled_agents_for_tenant",
            new_callable=AsyncMock,
            return_value=agents,
        ):
            db = AsyncMock()
            result = await resolve(
                db,
                tenant_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
                persona=PersonaType.STUDENT,
                query="process payroll",
            )
            # Student should be excluded by persona filtering
            assert result.resolution_method in ("no_match",)
            assert result.agent_id == ""

    @pytest.mark.asyncio
    async def test_empty_candidates_returns_no_match(self) -> None:
        """
        Mock registry to return empty list.
        Expected: resolution_method=no_match, no exception raised.
        """
        with patch(
            "app.services.intent_resolver.registry_service.get_enabled_agents_for_tenant",
            new_callable=AsyncMock,
            return_value=[],
        ):
            db = AsyncMock()
            result = await resolve(
                db,
                tenant_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
                persona=PersonaType.STAFF,
                query="something random",
            )
            assert result.resolution_method == "no_match"
            assert result.agent_id == ""
            assert result.confidence == 0.0

    @pytest.mark.asyncio
    async def test_ambiguous_returns_multiple_candidates(self) -> None:
        """
        Input: query="leave" (matches both leave_balance and leave_approval)
        Expected: both appear in candidates list.
        """
        agents = [
            _make_agent("leave_balance_v1", ["staff", "admin"]),
            _make_agent("leave_approval_v1", ["staff", "admin"]),
        ]

        with patch(
            "app.services.intent_resolver.registry_service.get_enabled_agents_for_tenant",
            new_callable=AsyncMock,
            return_value=agents,
        ):
            db = AsyncMock()
            result = await resolve(
                db,
                tenant_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
                persona=PersonaType.STAFF,
                query="leave",
            )
            # Both should appear as candidates
            candidate_ids = {c.agent_id for c in result.candidates}
            assert "leave_balance_v1" in candidate_ids
            assert "leave_approval_v1" in candidate_ids
            assert len(result.candidates) >= 2


# ═══════════════════════════════════════════════════════════════════════
# Clarification tests
# ═══════════════════════════════════════════════════════════════════════


class TestClarification:
    """Tests for the clarification question builder."""

    @pytest.mark.asyncio
    async def test_two_candidates(self) -> None:
        candidates = [
            CandidateAgent(agent_id="leave_balance_v1", score=0.4),
            CandidateAgent(agent_id="leave_approval_v1", score=0.35),
        ]
        question = await get_clarification_question(candidates, "leave")
        assert "Leave Balance" in question or "Leave Approval" in question

    @pytest.mark.asyncio
    async def test_single_candidate(self) -> None:
        candidates = [
            CandidateAgent(agent_id="leave_balance_v1", score=0.4),
        ]
        question = await get_clarification_question(candidates, "leave")
        assert "specific" in question.lower() or "more" in question.lower()

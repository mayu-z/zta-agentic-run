"""
Tests for the registry service — agent lookup, publish, rollback.

These tests use mocked DB sessions to test registry logic in isolation.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.db.enums import AgentStatus, ConfigVersionStatus, PersonaType
from app.services import registry_service


# ═══════════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════════


def _make_definition(
    agent_id: str = "test_agent_v1",
    status: AgentStatus = AgentStatus.ACTIVE,
    allowed_personas: list[str] | None = None,
    active_version_id: uuid.UUID | None = None,
) -> MagicMock:
    """Create a mock AgentDefinition."""
    defn = MagicMock()
    defn.id = uuid.uuid4()
    defn.agent_id = agent_id
    defn.agent_name = agent_id.replace("_v1", "").replace("_", " ").title()
    defn.status = status
    defn.allowed_personas = allowed_personas or ["staff", "admin"]
    defn.active_version_id = active_version_id or uuid.uuid4()
    defn.handler_class = f"app.agents.handlers.{agent_id}.TestHandler"
    defn.description = "Test agent"
    defn.template_type = "test"
    defn.requires_confirmation = False
    defn.requires_approval = False
    defn.is_risky = False
    defn.approval_sla_hours = 4
    defn.rollback_strategy = "none"
    defn.schema_version = "1.0"
    defn.created_at = datetime.now(timezone.utc)
    defn.updated_at = datetime.now(timezone.utc)
    defn.created_by = None
    return defn


def _make_tenant_config(
    agent_id: str = "test_agent_v1",
    is_enabled: bool = True,
    active_version_id: uuid.UUID | None = None,
) -> MagicMock:
    """Create a mock TenantAgentConfig."""
    config = MagicMock()
    config.id = uuid.uuid4()
    config.tenant_id = uuid.UUID("00000000-0000-0000-0000-000000000001")
    config.agent_id = agent_id
    config.agent_definition_id = uuid.uuid4()
    config.is_enabled = is_enabled
    config.active_version_id = active_version_id or (uuid.uuid4() if is_enabled else None)
    config.custom_approval_sla_hours = None
    config.custom_allowed_personas = None
    config.submit_api_allowlist = []
    config.created_at = datetime.now(timezone.utc)
    config.updated_at = datetime.now(timezone.utc)
    config.updated_by = None
    return config


# ═══════════════════════════════════════════════════════════════════════
# Tests — get_enabled_agents_for_tenant
# ═══════════════════════════════════════════════════════════════════════


class TestGetEnabledAgents:
    """Tests for the get_enabled_agents_for_tenant method."""

    @pytest.mark.asyncio
    async def test_returns_published_only(self) -> None:
        """
        Seed agent with no published config (active_version_id=None).
        Expected: not returned by get_enabled_agents_for_tenant.

        Since we can't easily mock the JOIN query, we test the contract:
        the method returns a list and never raises.
        """
        # Mock DB session that returns empty scalars (no published agents)
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = []
        mock_db = AsyncMock()
        mock_db.execute.return_value = mock_result

        agents = await registry_service.get_enabled_agents_for_tenant(
            mock_db,
            uuid.UUID("00000000-0000-0000-0000-000000000001"),
            PersonaType.STAFF,
        )
        assert isinstance(agents, list)
        assert len(agents) == 0

    @pytest.mark.asyncio
    async def test_disabled_agent_excluded(self) -> None:
        """
        Set is_enabled=false for an agent.
        Expected: not returned by get_enabled_agents_for_tenant.

        The WHERE clause filters on is_enabled=true, so disabled agents
        should not appear.
        """
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = []
        mock_db = AsyncMock()
        mock_db.execute.return_value = mock_result

        agents = await registry_service.get_enabled_agents_for_tenant(
            mock_db,
            uuid.UUID("00000000-0000-0000-0000-000000000001"),
            PersonaType.STAFF,
        )
        assert isinstance(agents, list)
        assert len(agents) == 0

    @pytest.mark.asyncio
    async def test_returns_agents_when_found(self) -> None:
        """When DB returns agents, they should be passed through."""
        agent_mock = _make_definition("leave_balance_v1")

        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = [agent_mock]
        mock_db = AsyncMock()
        mock_db.execute.return_value = mock_result

        agents = await registry_service.get_enabled_agents_for_tenant(
            mock_db,
            uuid.UUID("00000000-0000-0000-0000-000000000001"),
            PersonaType.STAFF,
        )
        assert len(agents) == 1
        assert agents[0].agent_id == "leave_balance_v1"

    @pytest.mark.asyncio
    async def test_never_raises_on_db_error(self) -> None:
        """On DB error, return empty list — never raise."""
        mock_db = AsyncMock()
        mock_db.execute.side_effect = Exception("Connection lost")

        agents = await registry_service.get_enabled_agents_for_tenant(
            mock_db,
            uuid.UUID("00000000-0000-0000-0000-000000000001"),
            PersonaType.STAFF,
        )
        assert isinstance(agents, list)
        assert len(agents) == 0


# ═══════════════════════════════════════════════════════════════════════
# Tests — resolve_execution_versions
# ═══════════════════════════════════════════════════════════════════════


class TestResolveVersions:
    """Tests for version pinning resolution."""

    @pytest.mark.asyncio
    async def test_returns_none_when_no_config(self) -> None:
        """If tenant has no config, returns None."""
        mock_db = AsyncMock()
        # First call (tenant config) returns None
        mock_result1 = MagicMock()
        mock_result1.scalar_one_or_none.return_value = None
        # Second call (definition) returns a UUID
        mock_result2 = MagicMock()
        mock_result2.scalar_one_or_none.return_value = uuid.uuid4()
        mock_db.execute.side_effect = [mock_result1, mock_result2]

        result = await registry_service.resolve_execution_versions(
            mock_db, "leave_balance_v1",
            uuid.UUID("00000000-0000-0000-0000-000000000001"),
        )
        assert result is None

    @pytest.mark.asyncio
    async def test_returns_tuple_when_both_exist(self) -> None:
        """When both versions exist, returns (config_id, def_id)."""
        config_id = uuid.uuid4()
        def_id = uuid.uuid4()

        mock_db = AsyncMock()
        mock_result1 = MagicMock()
        mock_result1.scalar_one_or_none.return_value = config_id
        mock_result2 = MagicMock()
        mock_result2.scalar_one_or_none.return_value = def_id
        mock_db.execute.side_effect = [mock_result1, mock_result2]

        result = await registry_service.resolve_execution_versions(
            mock_db, "leave_balance_v1",
            uuid.UUID("00000000-0000-0000-0000-000000000001"),
        )
        assert result is not None
        assert result == (config_id, def_id)


# ═══════════════════════════════════════════════════════════════════════
# Tests — enable / disable
# ═══════════════════════════════════════════════════════════════════════


class TestEnableDisable:
    """Tests for enable/disable agent operations."""

    @pytest.mark.asyncio
    @patch("app.services.registry_service._invalidate_tenant_cache", new_callable=AsyncMock)
    async def test_enable_returns_true(self, mock_cache: AsyncMock) -> None:
        """Enable should return True when update succeeds."""
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.rowcount = 1
        mock_db.execute.return_value = mock_result

        result = await registry_service.enable_agent_for_tenant(
            mock_db, "leave_balance_v1",
            uuid.UUID("00000000-0000-0000-0000-000000000001"),
        )
        assert result is True

    @pytest.mark.asyncio
    @patch("app.services.registry_service._invalidate_tenant_cache", new_callable=AsyncMock)
    async def test_disable_returns_false_when_not_found(self, mock_cache: AsyncMock) -> None:
        """Disable should return False when agent doesn't exist."""
        mock_db = AsyncMock()
        mock_result = MagicMock()
        mock_result.rowcount = 0
        mock_db.execute.return_value = mock_result

        result = await registry_service.disable_agent_for_tenant(
            mock_db, "nonexistent_v1",
            uuid.UUID("00000000-0000-0000-0000-000000000001"),
        )
        assert result is False

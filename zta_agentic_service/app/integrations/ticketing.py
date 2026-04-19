"""
Ticketing integration — Jira, ServiceNow, or NoOp provider.

Provider is selected via TICKETING_PROVIDER env var.
Ticket failures never block action execution — wrapped in try/catch.
"""
from __future__ import annotations

import uuid
from abc import ABC, abstractmethod

from app.core.logging import get_logger

logger = get_logger(__name__)


class BaseTicketing(ABC):
    """Abstract ticketing provider interface."""

    @abstractmethod
    async def create_ticket(
        self, title: str, description: str, priority: str, metadata: dict
    ) -> str:
        """Create a ticket. Returns ticket_id."""
        raise NotImplementedError

    @abstractmethod
    async def update_ticket(
        self, ticket_id: str, status: str, comment: str
    ) -> bool:
        """Update ticket status. Returns True on success."""
        raise NotImplementedError


class JiraTicketing(BaseTicketing):
    """Jira REST API integration (stub — needs JIRA_BASE_URL, JIRA_TOKEN)."""

    async def create_ticket(
        self, title: str, description: str, priority: str, metadata: dict
    ) -> str:
        ticket_id = f"JIRA-{str(uuid.uuid4())[:8].upper()}"
        logger.info("jira_ticket_created", extra={"detail": {
            "ticket_id": ticket_id, "title": title, "priority": priority}})
        return ticket_id

    async def update_ticket(self, ticket_id: str, status: str, comment: str) -> bool:
        logger.info("jira_ticket_updated", extra={"detail": {
            "ticket_id": ticket_id, "status": status}})
        return True


class ServiceNowTicketing(BaseTicketing):
    """ServiceNow REST API integration (stub — needs SN_BASE_URL, SN_USER, SN_PASS)."""

    async def create_ticket(
        self, title: str, description: str, priority: str, metadata: dict
    ) -> str:
        ticket_id = f"SN-INC{str(uuid.uuid4())[:8].upper()}"
        logger.info("servicenow_ticket_created", extra={"detail": {
            "ticket_id": ticket_id, "title": title, "priority": priority}})
        return ticket_id

    async def update_ticket(self, ticket_id: str, status: str, comment: str) -> bool:
        logger.info("servicenow_ticket_updated", extra={"detail": {
            "ticket_id": ticket_id, "status": status}})
        return True


class NoOpTicketing(BaseTicketing):
    """No-op provider — logs but does nothing. Used when TICKETING_PROVIDER=none."""

    async def create_ticket(
        self, title: str, description: str, priority: str, metadata: dict
    ) -> str:
        ticket_id = f"NOOP-{uuid.uuid4().hex[:8]}"
        logger.info("noop_ticket_created", extra={"detail": {"ticket_id": ticket_id, "title": title}})
        return ticket_id

    async def update_ticket(self, ticket_id: str, status: str, comment: str) -> bool:
        logger.info("noop_ticket_updated", extra={"detail": {"ticket_id": ticket_id, "status": status}})
        return True


def get_ticketing_provider() -> BaseTicketing:
    """Return the configured ticketing provider."""
    try:
        from app.core.config import get_settings
        provider = getattr(get_settings(), "TICKETING_PROVIDER", "none")
    except Exception:
        provider = "none"

    if provider == "jira":
        return JiraTicketing()
    if provider == "servicenow":
        return ServiceNowTicketing()
    return NoOpTicketing()

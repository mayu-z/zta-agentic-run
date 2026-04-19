"""
Canonical enums for the ZTA Agentic Service.
Used across models, schemas, services, and handlers.
"""

from __future__ import annotations

import enum


class AgentStatus(str, enum.Enum):
    """Lifecycle status of an agent definition."""

    DRAFT = "draft"
    ACTIVE = "active"
    BETA = "beta"
    DEPRECATED = "deprecated"
    DISABLED = "disabled"


class ConfigVersionStatus(str, enum.Enum):
    """Versioning status for agent configuration."""

    DRAFT = "draft"
    PUBLISHED = "published"
    ROLLED_BACK = "rolled_back"


class ExecutionState(str, enum.Enum):
    """State machine states for workflow execution."""

    INIT = "init"
    VALIDATED = "validated"
    RUNNING = "running"
    WAITING_CONFIRMATION = "waiting_confirmation"
    WAITING_APPROVAL = "waiting_approval"
    RESUMED = "resumed"
    COMPLETED = "completed"
    FAILED = "failed"
    ROLLED_BACK = "rolled_back"


class PersonaType(str, enum.Enum):
    """Persona / role of the requesting user."""

    STUDENT = "student"
    STAFF = "staff"
    ADMIN = "admin"
    SYSTEM = "system"
    GUEST = "guest"


class RollbackStrategy(str, enum.Enum):
    """Strategy for undoing a completed handler action."""

    SOFT_DELETE = "soft_delete"
    COMPENSATING_TX = "compensating_tx"
    SNAPSHOT = "snapshot"
    NONE = "none"


class TicketingProvider(str, enum.Enum):
    """Supported ticketing-system integrations."""

    JIRA = "jira"
    SERVICENOW = "servicenow"
    NONE = "none"

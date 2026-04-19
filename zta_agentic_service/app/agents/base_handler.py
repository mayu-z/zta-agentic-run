"""
Base agent handler — abstract class all workflow handlers inherit from.

Every concrete handler must:
  1. Set agent_id, agent_name, version, allowed_personas
  2. Implement execute()
  3. Optionally override validate(), rollback(), get_audit_payload()
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.core.logging import get_logger
from app.db.enums import PersonaType
from app.schemas.execution import ExecutionContext, HandlerResult

logger = get_logger(__name__)


class BaseHandler(ABC):
    """
    Abstract base for all agent handlers.

    Subclasses must set class-level metadata and implement `execute()`.
    """

    # ── Metadata — must be set by every concrete handler ──────────────
    agent_id: str = ""
    agent_name: str = ""
    version: str = "1.0.0"
    allowed_personas: list[PersonaType] = []
    requires_confirmation: bool = False
    requires_approval: bool = False
    is_risky: bool = False

    # ── Lifecycle methods ─────────────────────────────────────────────

    def validate(self, context: ExecutionContext) -> bool:
        """
        Validate input before execution.
        Override in subclass for agent-specific validation.

        Returns True if valid.
        Raises ValueError with detail string on invalid input.
        """
        if not context.query or not context.query.strip():
            raise ValueError(f"[{self.agent_id}] Empty query is not allowed.")

        if context.persona not in self.allowed_personas:
            raise ValueError(
                f"[{self.agent_id}] Persona '{context.persona.value}' is not "
                f"allowed. Allowed: {[p.value for p in self.allowed_personas]}"
            )

        logger.debug(
            "handler_validation_passed",
            extra={"detail": {"agent_id": self.agent_id, "execution_id": str(context.execution_id)}},
        )
        return True

    @abstractmethod
    async def execute(self, context: ExecutionContext) -> HandlerResult:
        """
        Core business logic — must be implemented by every handler.

        Args:
            context: Fully populated ExecutionContext.

        Returns:
            HandlerResult with success status, output, and audit data.
        """
        raise NotImplementedError(
            f"Handler '{self.agent_id}' has not implemented execute()."
        )

    def rollback(self, execution_id: str) -> bool:
        """
        Undo this handler's actions for a given execution.

        Returns True if rollback succeeded, False if not possible.
        Default: returns False (no rollback support).
        """
        logger.info(
            "rollback_not_implemented",
            extra={"detail": {"agent_id": self.agent_id, "execution_id": execution_id}},
        )
        return False

    def get_audit_payload(self, context: ExecutionContext, result: HandlerResult) -> dict:
        """
        Return a dict of what to log for audit purposes.
        Must NOT include raw sensitive values.

        Override in subclass to add agent-specific audit fields.
        """
        return {
            "agent_id": self.agent_id,
            "agent_name": self.agent_name,
            "version": self.version,
            "execution_id": str(context.execution_id),
            "tenant_id": str(context.tenant_id),
            "persona": context.persona.value,
            "success": result.success,
            "output_summary": result.output_summary,
            "requires_confirmation": result.requires_confirmation,
            "next_action": result.next_action,
        }

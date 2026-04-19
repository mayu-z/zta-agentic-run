"""Refund Processing handler — processes refund requests (risky)."""

from __future__ import annotations

import uuid

from app.agents.base_handler import BaseHandler
from app.core.logging import get_logger
from app.db.enums import PersonaType
from app.schemas.execution import ExecutionContext, HandlerResult

logger = get_logger(__name__)


class RefundProcessingHandler(BaseHandler):
    agent_id = "refund_processing"
    agent_name = "Refund Processing"
    version = "1.0.0"
    allowed_personas = [PersonaType.ADMIN, PersonaType.SYSTEM]
    requires_confirmation = True
    requires_approval = True
    is_risky = True

    async def execute(self, context: ExecutionContext) -> HandlerResult:
        refund_id = str(uuid.uuid4())[:8].upper()

        refund_data = {
            "refund_id": refund_id,
            "original_transaction_id": "__TRANSACTION_TOKEN__",
            "amount": "__AMOUNT_TOKEN__",
            "reason": context.query,
            "status": "initiated",
            "tenant_id": str(context.tenant_id),
        }

        logger.info(
            "refund_initiated",
            extra={
                "detail": {
                    "execution_id": str(context.execution_id),
                    "refund_id": refund_id,
                    "status": "initiated",
                }
            },
        )

        return HandlerResult(
            success=True,
            output_summary=f"Refund {refund_id} initiated successfully.",
            data=refund_data,
            audit_payload={
                "agent_id": self.agent_id,
                "action": "refund_initiated",
                "refund_id": refund_id,
            },
        )

    def rollback(self, execution_id: str) -> bool:
        logger.info("refund_cancelled", extra={"detail": {"execution_id": execution_id}})
        return True

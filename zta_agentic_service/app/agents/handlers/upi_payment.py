"""UPI Payment handler — processes UPI payment transactions (risky)."""

from __future__ import annotations

import uuid

from app.agents.base_handler import BaseHandler
from app.core.logging import get_logger
from app.db.enums import PersonaType
from app.schemas.execution import ExecutionContext, HandlerResult

logger = get_logger(__name__)


class UPIPaymentHandler(BaseHandler):
    agent_id = "upi_payment"
    agent_name = "UPI Payment"
    version = "1.0.0"
    allowed_personas = [PersonaType.STAFF, PersonaType.ADMIN]
    requires_confirmation = True
    requires_approval = False
    is_risky = True

    async def execute(self, context: ExecutionContext) -> HandlerResult:
        # Tokenize sensitive values — never log raw amounts
        transaction_id = str(uuid.uuid4())[:8].upper()

        payment_data = {
            "transaction_id": transaction_id,
            "amount": "__AMOUNT_TOKEN__",
            "recipient": "__RECIPIENT_TOKEN__",
            "upi_id": "__UPI_TOKEN__",
            "status": "initiated",
            "tenant_id": str(context.tenant_id),
        }

        logger.info(
            "upi_payment_initiated",
            extra={
                "detail": {
                    "execution_id": str(context.execution_id),
                    "transaction_id": transaction_id,
                    "status": "initiated",
                }
            },
        )

        return HandlerResult(
            success=True,
            output_summary=f"Payment initiated successfully. Transaction ID: {transaction_id}.",
            data=payment_data,
            audit_payload={
                "agent_id": self.agent_id,
                "action": "payment_initiated",
                "transaction_id": transaction_id,
            },
        )

    def rollback(self, execution_id: str) -> bool:
        logger.info("payment_reversal_initiated", extra={"detail": {"execution_id": execution_id}})
        return True

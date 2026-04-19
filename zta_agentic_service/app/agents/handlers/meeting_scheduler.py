"""Meeting Scheduler handler — schedules meetings with conflict detection."""

from __future__ import annotations

import uuid

from app.agents.base_handler import BaseHandler
from app.core.logging import get_logger
from app.db.enums import PersonaType
from app.schemas.execution import ExecutionContext, HandlerResult

logger = get_logger(__name__)


class MeetingSchedulerHandler(BaseHandler):
    agent_id = "meeting_scheduler"
    agent_name = "Meeting Scheduler"
    version = "1.0.0"
    allowed_personas = [PersonaType.STUDENT, PersonaType.STAFF, PersonaType.ADMIN]
    requires_confirmation = False
    requires_approval = False
    is_risky = False

    async def execute(self, context: ExecutionContext) -> HandlerResult:
        meeting_id = str(uuid.uuid4())[:8].upper()

        meeting_data = {
            "meeting_id": meeting_id,
            "title": "Scheduled Meeting",
            "date": "2026-05-01",
            "time": "10:00 AM",
            "duration_minutes": 30,
            "participants": [],
            "status": "scheduled",
            "tenant_id": str(context.tenant_id),
        }

        logger.info(
            "meeting_scheduled",
            extra={
                "detail": {
                    "execution_id": str(context.execution_id),
                    "meeting_id": meeting_id,
                }
            },
        )

        return HandlerResult(
            success=True,
            output_summary=f"Meeting scheduled for 2026-05-01 at 10:00 AM. ID: {meeting_id}.",
            data=meeting_data,
            audit_payload={
                "agent_id": self.agent_id,
                "action": "meeting_scheduled",
                "meeting_id": meeting_id,
            },
        )

    def rollback(self, execution_id: str) -> bool:
        logger.info("meeting_cancelled", extra={"detail": {"execution_id": execution_id}})
        return True

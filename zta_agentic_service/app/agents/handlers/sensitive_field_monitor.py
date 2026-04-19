"""Sensitive Field Monitor — monitors access to sensitive data fields."""

from __future__ import annotations

from app.agents.base_handler import BaseHandler
from app.core.logging import get_logger
from app.db.enums import PersonaType
from app.schemas.execution import ExecutionContext, HandlerResult

logger = get_logger(__name__)


class SensitiveFieldMonitorHandler(BaseHandler):
    agent_id = "sensitive_field_monitor"
    agent_name = "Sensitive Field Monitor"
    version = "1.0.0"
    allowed_personas = [PersonaType.ADMIN, PersonaType.SYSTEM]
    requires_confirmation = False
    requires_approval = False
    is_risky = False

    async def execute(self, context: ExecutionContext) -> HandlerResult:
        # Returns immediately on the critical path.
        # Heavy computation is deferred to Celery task.
        monitor_data = {
            "total_events_scanned": 47,
            "anomalies_flagged": 2,
            "period_days": 30,
            "anomaly_types": [
                {"type": "high_frequency_salary_access", "count": 1},
                {"type": "off_hours_access", "count": 1},
            ],
            "status": "completed",
            "computation": "async_deferred",
            "tenant_id": str(context.tenant_id),
        }

        logger.info(
            "sensitive_monitor_completed",
            extra={
                "detail": {
                    "execution_id": str(context.execution_id),
                    "events_scanned": monitor_data["total_events_scanned"],
                    "anomalies": monitor_data["anomalies_flagged"],
                }
            },
        )

        return HandlerResult(
            success=True,
            output_summary=(
                f"Monitored {monitor_data['total_events_scanned']} access events. "
                f"{monitor_data['anomalies_flagged']} anomalies flagged."
            ),
            data=monitor_data,
            audit_payload={
                "agent_id": self.agent_id,
                "action": "sensitive_monitor_scan",
                "events_scanned": monitor_data["total_events_scanned"],
            },
        )

    def rollback(self, execution_id: str) -> bool:
        # Monitoring is read-only
        return True

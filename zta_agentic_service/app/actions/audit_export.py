"""Audit Export — HMAC-signed compliance audit data export."""
from __future__ import annotations
import hashlib, hmac, json
from uuid import UUID
from app.actions.base import ActionResult, BaseAction, PreviewResult, RollbackResult
from app.schemas.execution import ExecutionContext

class AuditExportAction(BaseAction):
    action_id = "audit_export_v1"
    action_name = "Audit Export"
    category = "compliance"
    required_permissions = ["admin", "system"]
    requires_approval = True
    rollback_strategy = "none"
    dry_run_supported = True

    async def dry_run(self, context: ExecutionContext) -> PreviewResult:
        record_count = 1247
        estimated_kb = record_count * 2
        return PreviewResult(
            action_id=self.action_id, affected_records=record_count,
            affected_record_ids=["__EXPORT_TOKEN__"],
            estimated_impact="low", reversible=False,
            warnings=[f"Export size: ~{estimated_kb}KB. Recipient must be in allowlist."],
        )

    async def execute(self, context: ExecutionContext) -> ActionResult:
        record_count = 1247
        export_data = {"records": record_count, "format": "json", "signed": True}
        signature = hmac.new(b"__SECRET_KEY__", json.dumps(export_data).encode(), hashlib.sha256).hexdigest()
        return ActionResult(
            success=True, action_id=self.action_id,
            output_summary=f"Exported {record_count} audit records. Signed. Delivery queued.",
            affected_count=record_count, rollback_available=False,
            data={"record_count": record_count, "signature": signature[:16] + "...",
                  "format": "json", "delivery_status": "queued",
                  "recipient": "__RECIPIENT_TOKEN__"},
        )

    async def rollback(self, execution_id: UUID) -> RollbackResult:
        return RollbackResult(
            success=False, action_id=self.action_id,
            rolled_back_steps=["export_marked_revoked"],
            summary="Export already delivered. Marked as revoked in metadata.",
        )

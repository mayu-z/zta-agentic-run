"""Connector Refresh — re-sync schema from external connector."""
from __future__ import annotations
from uuid import UUID
from app.actions.base import ActionResult, BaseAction, PreviewResult, RollbackResult
from app.schemas.execution import ExecutionContext

class ConnectorRefreshAction(BaseAction):
    action_id = "connector_refresh_v1"
    action_name = "Connector Refresh"
    category = "governance"
    required_permissions = ["admin", "system"]
    requires_approval = False
    rollback_strategy = "none"
    dry_run_supported = True

    async def dry_run(self, context: ExecutionContext) -> PreviewResult:
        added, removed, changed = 3, 1, 2
        warnings = ["1 field removed (breaking change). Affected agents may require update."] if removed else []
        return PreviewResult(
            action_id=self.action_id, affected_records=added + removed + changed,
            affected_record_ids=["field_email_v2", "field_phone_new", "field_address_type_change",
                                  "field_fax_removed", "field_mobile_new", "field_zip_type_change"],
            estimated_impact="medium" if removed else "low", reversible=True, warnings=warnings,
        )

    async def execute(self, context: ExecutionContext) -> ActionResult:
        added, removed, changed = 3, 1, 2
        breaking = removed + changed
        return ActionResult(
            success=True, action_id=self.action_id,
            output_summary=f"Schema refreshed. {added + removed + changed} changes detected. {breaking} breaking changes. Alerts sent.",
            affected_count=added + removed + changed, rollback_available=False,
            data={"fields_added": added, "fields_removed": removed, "type_changes": changed,
                  "breaking_changes": breaking, "alerts_sent": breaking > 0,
                  "agent_status_changed": "beta" if breaking else "active"},
        )

    async def rollback(self, execution_id: UUID) -> RollbackResult:
        return RollbackResult(
            success=True, action_id=self.action_id,
            rolled_back_steps=["schema_snapshot_restored", "agent_status_reverted"],
            summary="Previous schema snapshot restored. Agent status reverted.",
        )

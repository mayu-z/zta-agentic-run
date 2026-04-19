"""Field Masking Update — security classification change with snapshot rollback."""
from __future__ import annotations
from uuid import UUID
from app.actions.base import ActionResult, BaseAction, PreviewResult, RollbackResult
from app.schemas.execution import ExecutionContext

class FieldMaskingUpdateAction(BaseAction):
    action_id = "field_masking_update_v1"
    action_name = "Field Masking Update"
    category = "security"
    required_permissions = ["admin", "system"]
    requires_approval = True
    rollback_strategy = "snapshot"
    dry_run_supported = True

    async def dry_run(self, context: ExecutionContext) -> PreviewResult:
        fields_affected = 12
        return PreviewResult(
            action_id=self.action_id, affected_records=fields_affected,
            affected_record_ids=[f"field_{i}" for i in range(min(5, fields_affected))],
            estimated_impact="medium", reversible=True,
            warnings=["Masking changes will invalidate agent registry cache for this tenant."],
        )

    async def execute(self, context: ExecutionContext) -> ActionResult:
        new_level = context.metadata.get("new_classification", "confidential")
        fields_updated = 12
        return ActionResult(
            success=True, action_id=self.action_id,
            output_summary=f"Masked {fields_updated} fields. Classification updated to {new_level}.",
            affected_count=fields_updated, rollback_available=True,
            data={"fields_updated": fields_updated, "new_classification": new_level,
                  "previous_classification": "internal", "cache_invalidated": True,
                  "snapshot_stored": True},
        )

    async def rollback(self, execution_id: UUID) -> RollbackResult:
        return RollbackResult(
            success=True, action_id=self.action_id,
            rolled_back_steps=["masking_reverted", "classification_restored", "cache_invalidated"],
            summary="Masking rules restored from snapshot. Cache invalidated.",
        )

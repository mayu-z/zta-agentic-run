"""Alembic migration: add action_registry, action_executions, action_audit_log tables.

Revision ID: 0002
Revises: 0001
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── action_registry ───────────────────────────────────────────────
    op.create_table(
        "action_registry",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("action_id", sa.String(100), unique=True, nullable=False),
        sa.Column("action_name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("category", sa.String(50), nullable=False),
        sa.Column("required_permissions", JSONB, nullable=False, server_default="'[]'::jsonb"),
        sa.Column("requires_approval", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("requires_confirmation", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("approval_sla_hours", sa.Integer, nullable=False, server_default="4"),
        sa.Column("rollback_strategy", sa.String(50), nullable=False, server_default="'none'"),
        sa.Column("dry_run_supported", sa.Boolean, nullable=False, server_default="true"),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default="true"),
        sa.Column("ticketing_enabled", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_action_registry_action_id", "action_registry", ["action_id"])
    op.create_index("ix_action_registry_category", "action_registry", ["category"])

    # ── action_executions ─────────────────────────────────────────────
    op.create_table(
        "action_executions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", UUID(as_uuid=True), nullable=False),
        sa.Column("action_id", sa.String(100), nullable=False),
        sa.Column("triggered_by", sa.String(20), nullable=False),
        sa.Column("actor_user_id", UUID(as_uuid=True), nullable=True),
        sa.Column("state", sa.String(30), nullable=False, server_default="'init'"),
        sa.Column("dry_run", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("input_payload", JSONB, nullable=True),
        sa.Column("preview_payload", JSONB, nullable=True),
        sa.Column("result_payload", JSONB, nullable=True),
        sa.Column("output_summary", sa.Text, nullable=True),
        sa.Column("ticket_id", sa.String(200), nullable=True),
        sa.Column("rollback_available", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("rolled_back_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_detail", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_action_exec_tenant", "action_executions", ["tenant_id"])
    op.create_index("ix_action_exec_action", "action_executions", ["action_id"])
    op.create_index("ix_action_exec_state", "action_executions", ["state"])
    op.create_index("ix_action_exec_dry_run", "action_executions", ["dry_run"])
    op.create_index("ix_action_exec_tenant_action", "action_executions", ["tenant_id", "action_id"])
    op.create_index("ix_action_exec_tenant_state", "action_executions", ["tenant_id", "state"])

    # ── action_audit_log ──────────────────────────────────────────────
    op.create_table(
        "action_audit_log",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("action_execution_id", UUID(as_uuid=True), sa.ForeignKey("action_executions.id"), nullable=False),
        sa.Column("tenant_id", UUID(as_uuid=True), nullable=False),
        sa.Column("step_name", sa.String(200), nullable=False),
        sa.Column("actor", sa.String(200), nullable=False),
        sa.Column("event_type", sa.String(100), nullable=False),
        sa.Column("outcome", sa.String(50), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("detail", JSONB, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_action_audit_exec", "action_audit_log", ["action_execution_id"])
    op.create_index("ix_action_audit_tenant", "action_audit_log", ["tenant_id"])

    # Append-only trigger for action_audit_log
    op.execute("""
        CREATE OR REPLACE FUNCTION prevent_action_audit_modify()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'action_audit_log is append-only. UPDATE and DELETE are prohibited.';
        END;
        $$ LANGUAGE plpgsql;
    """)
    op.execute("""
        CREATE TRIGGER trg_action_audit_immutable
        BEFORE UPDATE OR DELETE ON action_audit_log
        FOR EACH ROW EXECUTE FUNCTION prevent_action_audit_modify();
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_action_audit_immutable ON action_audit_log;")
    op.execute("DROP FUNCTION IF EXISTS prevent_action_audit_modify();")
    op.drop_table("action_audit_log")
    op.drop_table("action_executions")
    op.drop_table("action_registry")

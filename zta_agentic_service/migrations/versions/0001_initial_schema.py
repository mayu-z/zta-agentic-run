"""0001 initial schema — all 9 tables

Revision ID: 0001_initial_schema
Revises: —
Create Date: 2026-04-19
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers
revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create all 9 tables in dependency order."""

    # ── 1. agent_definitions ──────────────────────────────────────────
    op.create_table(
        "agent_definitions",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("agent_id", sa.String(100), unique=True, nullable=False),
        sa.Column("agent_name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("template_type", sa.String(50), nullable=False),
        sa.Column("status", sa.Enum("draft", "active", "beta", "deprecated", "disabled", name="agentstatus", create_type=True), nullable=False, server_default="draft"),
        sa.Column("handler_class", sa.String(200), nullable=False),
        sa.Column("allowed_personas", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("requires_confirmation", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("requires_approval", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("is_risky", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("approval_sla_hours", sa.Integer(), nullable=False, server_default="4"),
        sa.Column("rollback_strategy", sa.Enum("soft_delete", "compensating_tx", "snapshot", "none", name="rollbackstrategy", create_type=True), nullable=False, server_default="none"),
        sa.Column("schema_version", sa.String(20), nullable=False, server_default="1.0"),
        sa.Column("active_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index("ix_agent_definitions_agent_id", "agent_definitions", ["agent_id"], unique=True)
    op.create_index("ix_agent_definitions_status", "agent_definitions", ["status"])
    op.create_index("ix_agent_definitions_template_type", "agent_definitions", ["template_type"])

    # ── 2. agent_definition_versions ──────────────────────────────────
    op.create_table(
        "agent_definition_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("agent_definition_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("agent_definitions.id"), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.Enum("draft", "published", "rolled_back", name="configversionstatus", create_type=True), nullable=False, server_default="draft"),
        sa.Column("config_snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("rollback_from", postgresql.UUID(as_uuid=True), sa.ForeignKey("agent_definition_versions.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("agent_definition_id", "version_number", name="uq_agent_def_version"),
    )
    op.create_index("ix_agent_def_ver_def_id", "agent_definition_versions", ["agent_definition_id"])
    op.create_index("ix_agent_def_ver_status", "agent_definition_versions", ["status"])
    op.create_index("ix_agent_def_ver_published_at", "agent_definition_versions", [sa.text("published_at DESC NULLS LAST")])

    # FK from agent_definitions.active_version_id → agent_definition_versions.id
    op.create_foreign_key(
        "fk_agent_def_active_version",
        "agent_definitions", "agent_definition_versions",
        ["active_version_id"], ["id"],
    )

    # ── 3. tenant_agent_configs ───────────────────────────────────────
    op.create_table(
        "tenant_agent_configs",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("agent_definition_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("agent_definitions.id"), nullable=False),
        sa.Column("agent_id", sa.String(100), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("active_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("custom_approval_sla_hours", sa.Integer(), nullable=True),
        sa.Column("custom_allowed_personas", postgresql.JSONB(), nullable=True),
        sa.Column("submit_api_allowlist", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.UniqueConstraint("tenant_id", "agent_definition_id", name="uq_tenant_agent_def"),
    )
    op.create_index("ix_tac_tenant_id", "tenant_agent_configs", ["tenant_id"])
    op.create_index("ix_tac_agent_id", "tenant_agent_configs", ["agent_id"])
    op.create_index("ix_tac_is_enabled", "tenant_agent_configs", ["is_enabled"])
    op.create_index("ix_tac_tenant_enabled", "tenant_agent_configs", ["tenant_id", "is_enabled"])
    op.create_index("ix_tac_tenant_agent", "tenant_agent_configs", ["tenant_id", "agent_id"])

    # ── 4. tenant_config_versions ─────────────────────────────────────
    op.create_table(
        "tenant_config_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("tenant_config_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenant_agent_configs.id"), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("agent_id", sa.String(100), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.Enum("draft", "published", "rolled_back", name="configversionstatus", create_type=False), nullable=False, server_default="draft"),
        sa.Column("config_snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("rollback_from", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenant_config_versions.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("tenant_config_id", "version_number", name="uq_tenant_config_version"),
    )
    op.create_index("ix_tcv_tenant_config_id", "tenant_config_versions", ["tenant_config_id"])
    op.create_index("ix_tcv_tenant_id", "tenant_config_versions", ["tenant_id"])
    op.create_index("ix_tcv_agent_id", "tenant_config_versions", ["agent_id"])
    op.create_index("ix_tcv_status", "tenant_config_versions", ["status"])
    op.create_index("ix_tcv_tenant_agent_status", "tenant_config_versions", ["tenant_id", "agent_id", "status"])

    # FK from tenant_agent_configs.active_version_id → tenant_config_versions.id
    op.create_foreign_key(
        "fk_tac_active_version",
        "tenant_agent_configs", "tenant_config_versions",
        ["active_version_id"], ["id"],
    )

    # ── 5. agent_executions ───────────────────────────────────────────
    op.create_table(
        "agent_executions",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("agent_id", sa.String(100), nullable=False),
        sa.Column("persona", sa.Enum("student", "staff", "admin", "system", "guest", name="personatype", create_type=True), nullable=False),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("state", sa.Enum("init", "validated", "running", "waiting_confirmation", "waiting_approval", "resumed", "completed", "failed", "rolled_back", name="executionstate", create_type=True), nullable=False, server_default="init"),
        sa.Column("chain_depth", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("config_version_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenant_config_versions.id"), nullable=False),
        sa.Column("definition_version_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("agent_definition_versions.id"), nullable=False),
        sa.Column("input_payload", postgresql.JSONB(), nullable=True),
        sa.Column("output_payload", postgresql.JSONB(), nullable=True),
        sa.Column("output_summary", sa.Text(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("confirmation_token", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
    )
    op.create_index("ix_exec_tenant_id", "agent_executions", ["tenant_id"])
    op.create_index("ix_exec_agent_id", "agent_executions", ["agent_id"])
    op.create_index("ix_exec_state", "agent_executions", ["state"])
    op.create_index("ix_exec_persona", "agent_executions", ["persona"])
    op.create_index("ix_exec_started_at", "agent_executions", [sa.text("started_at DESC")])
    op.create_index("ix_exec_tenant_state", "agent_executions", ["tenant_id", "state"])
    op.create_index("ix_exec_tenant_agent_started", "agent_executions", ["tenant_id", "agent_id", sa.text("started_at DESC")])

    # ── 6. execution_steps ────────────────────────────────────────────
    op.create_table(
        "execution_steps",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("execution_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("agent_executions.id"), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("step_name", sa.String(200), nullable=False),
        sa.Column("step_index", sa.Integer(), nullable=False),
        sa.Column("state", sa.Enum("init", "validated", "running", "waiting_confirmation", "waiting_approval", "resumed", "completed", "failed", "rolled_back", name="executionstate", create_type=False), nullable=False),
        sa.Column("input_snapshot", postgresql.JSONB(), nullable=True),
        sa.Column("output_snapshot", postgresql.JSONB(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("retried", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.UniqueConstraint("execution_id", "step_index", name="uq_exec_step_index"),
    )
    op.create_index("ix_step_execution_id", "execution_steps", ["execution_id"])
    op.create_index("ix_step_tenant_id", "execution_steps", ["tenant_id"])
    op.create_index("ix_step_state", "execution_steps", ["state"])
    op.create_index("ix_step_exec_index", "execution_steps", ["execution_id", "step_index"])

    # ── 7. execution_audit_log (immutable) ────────────────────────────
    op.create_table(
        "execution_audit_log",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("execution_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("agent_executions.id"), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("step_name", sa.String(200), nullable=True),
        sa.Column("actor", sa.String(200), nullable=False),
        sa.Column("event_type", sa.String(100), nullable=False),
        sa.Column("outcome", sa.String(50), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("detail", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_audit_execution_id", "execution_audit_log", ["execution_id"])
    op.create_index("ix_audit_tenant_id", "execution_audit_log", ["tenant_id"])
    op.create_index("ix_audit_event_type", "execution_audit_log", ["event_type"])
    op.create_index("ix_audit_created_at_desc", "execution_audit_log", [sa.text("created_at DESC")])
    op.create_index("ix_audit_tenant_exec", "execution_audit_log", ["tenant_id", "execution_id"])

    # DB rules to prevent UPDATE/DELETE on audit log (immutable)
    op.execute("""
        CREATE OR REPLACE RULE prevent_audit_update AS
        ON UPDATE TO execution_audit_log
        DO INSTEAD NOTHING;
    """)
    op.execute("""
        CREATE OR REPLACE RULE prevent_audit_delete AS
        ON DELETE TO execution_audit_log
        DO INSTEAD NOTHING;
    """)

    # ── 8. agent_trigger_rules ────────────────────────────────────────
    op.create_table(
        "agent_trigger_rules",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("agent_id", sa.String(100), nullable=False),
        sa.Column("trigger_type", sa.String(50), nullable=False),
        sa.Column("trigger_config", postgresql.JSONB(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_trigger_tenant_id", "agent_trigger_rules", ["tenant_id"])
    op.create_index("ix_trigger_agent_id", "agent_trigger_rules", ["agent_id"])
    op.create_index("ix_trigger_type", "agent_trigger_rules", ["trigger_type"])
    op.create_index("ix_trigger_is_active", "agent_trigger_rules", ["is_active"])
    op.create_index("ix_trigger_tenant_active", "agent_trigger_rules", ["tenant_id", "is_active"])

    # ── 9. sensitive_access_events ────────────────────────────────────
    op.create_table(
        "sensitive_access_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("execution_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("agent_executions.id"), nullable=True),
        sa.Column("accessor_persona", sa.Enum("student", "staff", "admin", "system", "guest", name="personatype", create_type=False), nullable=False),
        sa.Column("accessed_field_type", sa.String(100), nullable=False),
        sa.Column("access_context", sa.String(200), nullable=True),
        sa.Column("anomaly_score", sa.Float(), nullable=True),
        sa.Column("flagged", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("accessed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_sae_tenant_id", "sensitive_access_events", ["tenant_id"])
    op.create_index("ix_sae_accessor_persona", "sensitive_access_events", ["accessor_persona"])
    op.create_index("ix_sae_field_type", "sensitive_access_events", ["accessed_field_type"])
    op.create_index("ix_sae_flagged", "sensitive_access_events", ["flagged"])
    op.create_index("ix_sae_accessed_at", "sensitive_access_events", [sa.text("accessed_at DESC")])
    op.create_index("ix_sae_tenant_persona_accessed", "sensitive_access_events", ["tenant_id", "accessor_persona", sa.text("accessed_at DESC")])


def downgrade() -> None:
    """Drop all 9 tables and rules in reverse dependency order."""

    # Drop audit-log immutability rules
    op.execute("DROP RULE IF EXISTS prevent_audit_delete ON execution_audit_log;")
    op.execute("DROP RULE IF EXISTS prevent_audit_update ON execution_audit_log;")

    op.drop_table("sensitive_access_events")
    op.drop_table("agent_trigger_rules")
    op.drop_table("execution_audit_log")
    op.drop_table("execution_steps")
    op.drop_table("agent_executions")

    # Drop FK before dropping tables with circular refs
    op.drop_constraint("fk_tac_active_version", "tenant_agent_configs", type_="foreignkey")
    op.drop_table("tenant_config_versions")
    op.drop_table("tenant_agent_configs")

    op.drop_constraint("fk_agent_def_active_version", "agent_definitions", type_="foreignkey")
    op.drop_table("agent_definition_versions")
    op.drop_table("agent_definitions")

    # Drop enum types
    op.execute("DROP TYPE IF EXISTS personatype;")
    op.execute("DROP TYPE IF EXISTS executionstate;")
    op.execute("DROP TYPE IF EXISTS configversionstatus;")
    op.execute("DROP TYPE IF EXISTS rollbackstrategy;")
    op.execute("DROP TYPE IF EXISTS agentstatus;")

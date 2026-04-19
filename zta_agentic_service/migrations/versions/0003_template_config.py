"""Add template_config columns for data-driven runtime.

Revision ID: 0003
Revises: 0002
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "agent_definitions",
        sa.Column("template_config", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.add_column(
        "agent_definitions",
        sa.Column("template_schema_version", sa.String(length=10), nullable=False, server_default="1.0"),
    )

    op.add_column(
        "action_registry",
        sa.Column("template_config", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.add_column(
        "action_registry",
        sa.Column("template_schema_version", sa.String(length=10), nullable=False, server_default="1.0"),
    )


def downgrade() -> None:
    op.drop_column("action_registry", "template_schema_version")
    op.drop_column("action_registry", "template_config")
    op.drop_column("agent_definitions", "template_schema_version")
    op.drop_column("agent_definitions", "template_config")

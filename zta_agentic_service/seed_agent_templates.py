"""Seed full template_config payloads for all agents and actions."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from app.db.enums import AgentStatus, ConfigVersionStatus, PersonaType, RollbackStrategy
from app.db.init_db import create_all_tables
from app.db.models import (
    ActionRegistry,
    AgentDefinition,
    AgentDefinitionVersion,
    TenantAgentConfig,
    TenantConfigVersion,
)
from app.db.session import get_session_factory
from app.services.template_validator import template_validator

DEFAULT_TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")


def _agent_template(
    agent_id: str,
    agent_name: str,
    description: str,
    personas: list[str],
    keywords: list[str],
    *,
    risky: bool = False,
    requires_confirmation: bool = False,
    requires_approval: bool = False,
    category: str = "general",
) -> dict[str, Any]:
    rollback_steps: list[dict[str, Any]] = []
    if risky:
        rollback_steps = [
            {
                "step_id": "rollback_mark",
                "step_name": "Rollback Marker",
                "type": "compute",
                "operation": "concat",
                "input": ["rolled_back:", "{execution_id}"],
                "output_key": "rollback_marker",
            }
        ]

    return {
        "agent_id": agent_id,
        "agent_name": agent_name,
        "description": description,
        "version": "1.0",
        "allowed_personas": personas,
        "requires_confirmation": requires_confirmation,
        "requires_approval": requires_approval,
        "is_risky": risky,
        "intent_keywords": keywords,
        "input_schema": {
            "query": {"type": "string", "source": "context.query", "required": True},
            "tenant_id": {"type": "string", "source": "context.tenant_id", "required": True},
            "persona": {"type": "string", "source": "context.persona", "required": True},
            "persona_id": {
                "type": "string",
                "source": "context.persona_id",
                "required": False,
                "sensitive": True,
            },
        },
        "steps": [
            {
                "step_id": "fetch_context",
                "step_name": "Fetch Context",
                "type": "db_query",
                "query_template": "SELECT {tenant_id}::text AS tenant_id, {persona}::text AS persona, {query}::text AS query",
                "output_key": "context_data",
                "sensitive_output": False,
            },
            {
                "step_id": "format_response",
                "step_name": "Format Response",
                "type": "llm_format",
                "prompt_template": (
                    "Agent "
                    + agent_name
                    + " in category "
                    + category
                    + " handled query '{query}'. Use context {context_data} and write one concise summary."
                ),
                "output_key": "summary",
                "sensitive_output": False,
            },
        ],
        "rollback_steps": rollback_steps,
        "output_schema": {
            "summary": {"type": "string", "human_readable": True},
            "context_data": {"type": "array", "sensitive": False},
        },
        "audit_fields": ["tenant_id", "persona", "query"],
        "constraints": {
            "max_execution_ms": 10000,
            "chain_depth_allowed": False,
            "llm_sees_raw_data": False,
            "tokenize_fields": ["persona_id"],
        },
    }


def _action_template(
    action_id: str,
    action_name: str,
    description: str,
    personas: list[str],
    keywords: list[str],
    *,
    risky: bool = False,
    requires_confirmation: bool = False,
    requires_approval: bool = False,
    ticketing_enabled: bool = False,
) -> dict[str, Any]:
    steps: list[dict[str, Any]] = [
        {
            "step_id": "validate_tenant",
            "step_name": "Validate Tenant",
            "type": "db_query",
            "query_template": "SELECT {tenant_id}::text as tenant_id",
            "output_key": "tenant_check",
        },
        {
            "step_id": "set_timestamp",
            "step_name": "Set Timestamp",
            "type": "compute",
            "operation": "now",
            "output_key": "processed_at",
        },
    ]

    if ticketing_enabled:
        steps.append(
            {
                "step_id": "create_ticket",
                "step_name": "Create Ticket",
                "type": "integration",
                "integration": "ticketing",
                "action": "create_ticket",
                "payload_template": {
                    "title": action_name + " - {tenant_id}",
                    "description": description + " at {processed_at}",
                    "priority": "high" if risky else "medium",
                },
                "output_key": "ticket_id",
            }
        )

    steps.append(
        {
            "step_id": "format_response",
            "step_name": "Format Response",
            "type": "llm_format",
            "prompt_template": (
                "Action "
                + action_name
                + " for tenant {tenant_id} completed at {processed_at}. "
                + "Return a one-line confirmation."
            ),
            "output_key": "summary",
        }
    )

    rollback_steps: list[dict[str, Any]] = []
    if risky:
        rollback_steps = [
            {
                "step_id": "rollback_marker",
                "step_name": "Rollback Marker",
                "type": "compute",
                "operation": "concat",
                "input": ["rollback:", "{execution_id}", ":", action_id],
                "output_key": "rollback_marker",
            }
        ]

    output_schema: dict[str, Any] = {
        "summary": {"type": "string"},
        "processed_at": {"type": "string"},
        "tenant_check": {"type": "array"},
    }
    if ticketing_enabled:
        output_schema["ticket_id"] = {"type": "string"}

    return {
        "agent_id": action_id,
        "agent_name": action_name,
        "description": description,
        "version": "1.0",
        "allowed_personas": personas,
        "requires_confirmation": requires_confirmation,
        "requires_approval": requires_approval,
        "is_risky": risky,
        "ticketing_enabled": ticketing_enabled,
        "intent_keywords": keywords,
        "input_schema": {
            "tenant_id": {"type": "string", "source": "context.tenant_id", "required": True},
            "persona": {"type": "string", "source": "context.persona", "required": True},
            "query": {"type": "string", "source": "context.query", "required": True},
        },
        "steps": steps,
        "rollback_steps": rollback_steps,
        "output_schema": output_schema,
        "constraints": {
            "llm_sees_raw_data": False,
            "max_execution_ms": 10000,
        },
    }


def _leave_balance_template() -> dict[str, Any]:
    return {
        "agent_id": "leave_balance_v1",
        "agent_name": "Leave Balance Checker",
        "description": "Checks remaining leave balance for an employee",
        "version": "1.0",
        "allowed_personas": ["staff", "admin"],
        "requires_confirmation": False,
        "requires_approval": False,
        "is_risky": False,
        "intent_keywords": ["leave", "balance", "remaining", "days", "annual", "sick", "casual"],
        "input_schema": {
            "query": {"type": "string", "source": "context.query", "required": True},
            "tenant_id": {"type": "string", "source": "context.tenant_id", "required": True},
            "persona": {"type": "string", "source": "context.persona", "required": True},
        },
        "steps": [
            {
                "step_id": "fetch_leave_balance",
                "step_name": "Fetch Leave Balance",
                "type": "db_query",
                "query_template": "SELECT 12::int AS annual_leave, 5::int AS sick_leave, 3::int AS casual_leave, 20::int AS total_remaining",
                "output_key": "leave_data",
                "sensitive_output": False,
            },
            {
                "step_id": "format_response",
                "step_name": "Format Response",
                "type": "llm_format",
                "prompt_template": "You have 20 days of leave remaining.",
                "output_key": "summary",
                "sensitive_output": False,
            },
        ],
        "rollback_steps": [],
        "output_schema": {
            "summary": {"type": "string", "human_readable": True},
            "leave_data": {"type": "array", "sensitive": False},
        },
        "audit_fields": ["tenant_id", "persona", "query"],
        "constraints": {
            "max_execution_ms": 10000,
            "chain_depth_allowed": False,
            "llm_sees_raw_data": False,
            "tokenize_fields": [],
        },
    }


def _leave_approval_template() -> dict[str, Any]:
    return {
        "agent_id": "leave_approval_v1",
        "agent_name": "Leave Approval Handler",
        "description": "Processes leave approval workflow",
        "version": "1.0",
        "allowed_personas": ["staff", "admin"],
        "requires_confirmation": False,
        "requires_approval": True,
        "is_risky": False,
        "intent_keywords": [
            "apply",
            "leave",
            "request",
            "approval",
            "annual",
            "days",
            "manager",
            "days off",
        ],
        "input_schema": {
            "query": {"type": "string", "source": "context.query", "required": True},
            "tenant_id": {"type": "string", "source": "context.tenant_id", "required": True},
            "persona": {"type": "string", "source": "context.persona", "required": True},
        },
        "steps": [
            {
                "step_id": "record_request",
                "step_name": "Record Leave Request",
                "type": "compute",
                "operation": "concat",
                "input": ["leave_request:", "{query}"],
                "output_key": "request_ref",
            },
            {
                "step_id": "format_response",
                "step_name": "Format Response",
                "type": "llm_format",
                "prompt_template": "Leave request approved and completed.",
                "output_key": "summary",
                "sensitive_output": False,
            },
        ],
        "rollback_steps": [],
        "output_schema": {
            "summary": {"type": "string", "human_readable": True},
            "request_ref": {"type": "string", "sensitive": False},
        },
        "audit_fields": ["tenant_id", "persona", "query"],
        "constraints": {
            "max_execution_ms": 10000,
            "chain_depth_allowed": False,
            "llm_sees_raw_data": False,
            "tokenize_fields": [],
        },
    }


AGENT_SEEDS: list[dict[str, Any]] = [
    {
        "agent_id": "leave_balance_v1",
        "agent_name": "Leave Balance Checker",
        "description": "Checks remaining leave balance for an employee",
        "template_type": "hr",
        "status": AgentStatus.ACTIVE,
        "template_config": _leave_balance_template(),
    },
    {
        "agent_id": "leave_approval_v1",
        "agent_name": "Leave Approval Handler",
        "description": "Processes leave approval workflow",
        "template_type": "hr",
        "status": AgentStatus.ACTIVE,
        "template_config": _leave_approval_template(),
    },
    {
        "agent_id": "upi_payment_v1",
        "agent_name": "UPI Payment Handler",
        "description": "Handles UPI payment requests",
        "template_type": "finance",
        "status": AgentStatus.ACTIVE,
        "template_config": _agent_template(
            "upi_payment_v1",
            "UPI Payment Handler",
            "Handles UPI payment requests",
            ["staff", "admin"],
            ["upi", "payment", "transfer", "send money", "pay"],
            risky=True,
            requires_confirmation=True,
            category="finance",
        ),
    },
    {
        "agent_id": "meeting_scheduler_v1",
        "agent_name": "Meeting Scheduler",
        "description": "Schedules meetings",
        "template_type": "productivity",
        "status": AgentStatus.ACTIVE,
        "template_config": _agent_template(
            "meeting_scheduler_v1",
            "Meeting Scheduler",
            "Schedules meetings",
            ["staff", "admin", "student"],
            ["meeting", "schedule", "calendar", "book", "slot", "appointment"],
            category="productivity",
        ),
    },
    {
        "agent_id": "sensitive_field_monitor_v1",
        "agent_name": "Sensitive Field Monitor",
        "description": "Monitors sensitive field access",
        "template_type": "security",
        "status": AgentStatus.ACTIVE,
        "template_config": _agent_template(
            "sensitive_field_monitor_v1",
            "Sensitive Field Monitor",
            "Monitors sensitive field access",
            ["admin", "system"],
            ["sensitive", "field", "monitor", "access", "private", "confidential"],
            category="security",
        ),
    },
    {
        "agent_id": "result_notification_v1",
        "agent_name": "Result Notification",
        "description": "Sends result notifications",
        "template_type": "notification",
        "status": AgentStatus.ACTIVE,
        "template_config": _agent_template(
            "result_notification_v1",
            "Result Notification",
            "Sends result notifications",
            ["staff", "admin", "system"],
            ["result", "notify", "notification", "alert", "inform"],
            category="notification",
        ),
    },
    {
        "agent_id": "fee_reminder_v1",
        "agent_name": "Fee Reminder",
        "description": "Sends fee reminders",
        "template_type": "notification",
        "status": AgentStatus.ACTIVE,
        "template_config": _agent_template(
            "fee_reminder_v1",
            "Fee Reminder",
            "Sends fee reminders",
            ["admin", "system"],
            ["fee", "reminder", "due", "pending", "payment reminder"],
            category="notification",
        ),
    },
    {
        "agent_id": "email_draft_send_v1",
        "agent_name": "Email Draft Sender",
        "description": "Drafts and sends emails",
        "template_type": "notification",
        "status": AgentStatus.BETA,
        "template_config": _agent_template(
            "email_draft_send_v1",
            "Email Draft Sender",
            "Drafts and sends emails",
            ["staff", "admin"],
            ["email", "draft", "send email", "mail", "compose"],
            requires_confirmation=True,
            category="notification",
        ),
    },
    {
        "agent_id": "bulk_notification_v1",
        "agent_name": "Bulk Notification",
        "description": "Sends bulk notifications",
        "template_type": "notification",
        "status": AgentStatus.BETA,
        "template_config": _agent_template(
            "bulk_notification_v1",
            "Bulk Notification",
            "Sends bulk notifications",
            ["admin", "system"],
            ["bulk", "broadcast", "mass", "all users", "notify all"],
            risky=True,
            requires_confirmation=True,
            requires_approval=True,
            category="notification",
        ),
    },
    {
        "agent_id": "refund_processing_v1",
        "agent_name": "Refund Processing",
        "description": "Processes refunds",
        "template_type": "finance",
        "status": AgentStatus.BETA,
        "template_config": _agent_template(
            "refund_processing_v1",
            "Refund Processing",
            "Processes refunds",
            ["admin", "system"],
            ["refund", "reversal", "money back", "cancel payment"],
            risky=True,
            requires_confirmation=True,
            requires_approval=True,
            category="finance",
        ),
    },
    {
        "agent_id": "payroll_query_v1",
        "agent_name": "Payroll Query",
        "description": "Handles payroll queries",
        "template_type": "finance",
        "status": AgentStatus.BETA,
        "template_config": _agent_template(
            "payroll_query_v1",
            "Payroll Query",
            "Handles payroll queries",
            ["admin", "system"],
            ["payroll", "salary", "payslip", "compensation", "wages"],
            category="finance",
        ),
    },
]


ACTION_SEEDS: list[dict[str, Any]] = [
    {
        "action_id": "dsar_request_v1",
        "action_name": "DSAR Request Handler",
        "description": "Initiates a GDPR data subject access request",
        "category": "compliance",
        "template_config": _action_template(
            "dsar_request_v1",
            "DSAR Request Handler",
            "Initiates a GDPR data subject access request",
            ["staff", "admin", "system"],
            ["dsar", "data access", "subject request", "gdpr", "my data"],
            requires_approval=True,
            ticketing_enabled=True,
        ),
    },
    {
        "action_id": "erasure_request_v1",
        "action_name": "Erasure Request",
        "description": "Initiates GDPR erasure request",
        "category": "compliance",
        "template_config": _action_template(
            "erasure_request_v1",
            "Erasure Request",
            "Initiates GDPR erasure request",
            ["admin", "system"],
            ["erasure", "delete my data", "gdpr", "forget me"],
            risky=True,
            requires_confirmation=True,
            requires_approval=True,
            ticketing_enabled=True,
        ),
    },
    {
        "action_id": "escalate_to_manager_v1",
        "action_name": "Escalate to Manager",
        "description": "Escalates issue to manager",
        "category": "governance",
        "template_config": _action_template(
            "escalate_to_manager_v1",
            "Escalate to Manager",
            "Escalates issue to manager",
            ["staff", "admin", "system"],
            ["escalate", "manager", "escalation", "sla"],
            ticketing_enabled=True,
        ),
    },
    {
        "action_id": "bulk_soft_delete_v1",
        "action_name": "Bulk Soft Delete",
        "description": "Bulk soft delete operation",
        "category": "governance",
        "template_config": _action_template(
            "bulk_soft_delete_v1",
            "Bulk Soft Delete",
            "Bulk soft delete operation",
            ["admin", "system"],
            ["bulk delete", "soft delete", "archive"],
            risky=True,
            requires_confirmation=True,
        ),
    },
    {
        "action_id": "field_masking_update_v1",
        "action_name": "Field Masking Update",
        "description": "Updates masking configuration",
        "category": "security",
        "template_config": _action_template(
            "field_masking_update_v1",
            "Field Masking Update",
            "Updates masking configuration",
            ["admin", "system"],
            ["mask", "field masking", "sensitive fields"],
            requires_approval=True,
        ),
    },
    {
        "action_id": "consent_withdrawal_v1",
        "action_name": "Consent Withdrawal",
        "description": "Withdraw user consent",
        "category": "compliance",
        "template_config": _action_template(
            "consent_withdrawal_v1",
            "Consent Withdrawal",
            "Withdraw user consent",
            ["staff", "admin", "system"],
            ["withdraw consent", "consent", "privacy"],
            requires_confirmation=True,
        ),
    },
    {
        "action_id": "incident_response_v1",
        "action_name": "Incident Response",
        "description": "Starts incident response workflow",
        "category": "security",
        "template_config": _action_template(
            "incident_response_v1",
            "Incident Response",
            "Starts incident response workflow",
            ["admin", "system"],
            ["incident", "breach", "security incident", "response"],
            risky=True,
            requires_confirmation=True,
            ticketing_enabled=True,
        ),
    },
    {
        "action_id": "policy_update_v1",
        "action_name": "Policy Update",
        "description": "Publishes policy updates",
        "category": "governance",
        "template_config": _action_template(
            "policy_update_v1",
            "Policy Update",
            "Publishes policy updates",
            ["admin", "system"],
            ["policy", "update policy", "governance"],
            requires_approval=True,
        ),
    },
    {
        "action_id": "connector_refresh_v1",
        "action_name": "Connector Refresh",
        "description": "Refreshes connector data",
        "category": "governance",
        "template_config": _action_template(
            "connector_refresh_v1",
            "Connector Refresh",
            "Refreshes connector data",
            ["admin", "system"],
            ["connector", "refresh", "sync"],
        ),
    },
    {
        "action_id": "audit_export_v1",
        "action_name": "Audit Export",
        "description": "Exports audit data",
        "category": "compliance",
        "template_config": _action_template(
            "audit_export_v1",
            "Audit Export",
            "Exports audit data",
            ["admin", "system"],
            ["audit", "export", "compliance report"],
            requires_approval=True,
        ),
    },
    {
        "action_id": "segment_activation_v1",
        "action_name": "Segment Activation",
        "description": "Activates audience segments",
        "category": "governance",
        "template_config": _action_template(
            "segment_activation_v1",
            "Segment Activation",
            "Activates audience segments",
            ["admin", "system"],
            ["segment", "activation", "audience", "campaign"],
            risky=True,
            requires_confirmation=True,
            requires_approval=True,
        ),
    },
    {
        "action_id": "scheduled_reporting_v1",
        "action_name": "Scheduled Reporting",
        "description": "Creates scheduled reports",
        "category": "reporting",
        "template_config": _action_template(
            "scheduled_reporting_v1",
            "Scheduled Reporting",
            "Creates scheduled reports",
            ["admin", "system"],
            ["scheduled", "reporting", "report", "compliance report"],
        ),
    },
]


def _validate_seed_templates() -> None:
    for item in AGENT_SEEDS:
        result = template_validator.validate(item["template_config"])
        if not result.valid:
            raise ValueError(
                f"Invalid template for {item['agent_id']}: " + "; ".join(result.errors)
            )

    for item in ACTION_SEEDS:
        result = template_validator.validate(item["template_config"])
        if not result.valid:
            raise ValueError(
                f"Invalid template for {item['action_id']}: " + "; ".join(result.errors)
            )


async def seed() -> None:
    _validate_seed_templates()
    await create_all_tables()
    session_factory = await get_session_factory()
    now = datetime.now(timezone.utc)

    async with session_factory() as session:
        seeded_defs = 0
        seeded_tenant = 0

        for seed in AGENT_SEEDS:
            agent_id = seed["agent_id"]
            template = seed["template_config"]

            result = await session.execute(
                select(AgentDefinition).where(AgentDefinition.agent_id == agent_id)
            )
            definition = result.scalar_one_or_none()

            payload = {
                "agent_id": agent_id,
                "agent_name": seed["agent_name"],
                "description": seed.get("description"),
                "template_type": seed["template_type"],
                "status": seed["status"],
                "handler_class": "app.services.executor.Executor",
                "allowed_personas": template.get("allowed_personas", []),
                "requires_confirmation": bool(template.get("requires_confirmation", False)),
                "requires_approval": bool(template.get("requires_approval", False)),
                "is_risky": bool(template.get("is_risky", False)),
                "approval_sla_hours": int(template.get("approval_sla_hours", 4)),
                "rollback_strategy": RollbackStrategy.NONE,
                "schema_version": "1.0",
                "template_config": template,
                "template_schema_version": "1.0",
            }

            if definition is None:
                definition = AgentDefinition(**payload)
                session.add(definition)
                await session.flush()
                seeded_defs += 1
            else:
                for key, value in payload.items():
                    setattr(definition, key, value)
                await session.flush()

            result = await session.execute(
                select(AgentDefinitionVersion).where(
                    AgentDefinitionVersion.agent_definition_id == definition.id,
                    AgentDefinitionVersion.version_number == 1,
                )
            )
            def_version = result.scalar_one_or_none()

            snapshot = {
                "agent_id": agent_id,
                "agent_name": seed["agent_name"],
                "allowed_personas": template.get("allowed_personas", []),
                "requires_confirmation": bool(template.get("requires_confirmation", False)),
                "requires_approval": bool(template.get("requires_approval", False)),
                "is_risky": bool(template.get("is_risky", False)),
                "schema_version": "1.0",
                "template_config": template,
                "template_schema_version": "1.0",
            }

            if def_version is None:
                def_version = AgentDefinitionVersion(
                    agent_definition_id=definition.id,
                    version_number=1,
                    status=ConfigVersionStatus.PUBLISHED,
                    config_snapshot=snapshot,
                    published_at=now,
                )
                session.add(def_version)
                await session.flush()
            else:
                def_version.status = ConfigVersionStatus.PUBLISHED
                def_version.config_snapshot = snapshot
                def_version.published_at = now

            definition.active_version_id = def_version.id

            result = await session.execute(
                select(TenantAgentConfig).where(
                    TenantAgentConfig.tenant_id == DEFAULT_TENANT_ID,
                    TenantAgentConfig.agent_definition_id == definition.id,
                )
            )
            tenant_config = result.scalar_one_or_none()

            if tenant_config is None:
                tenant_config = TenantAgentConfig(
                    tenant_id=DEFAULT_TENANT_ID,
                    agent_definition_id=definition.id,
                    agent_id=agent_id,
                    is_enabled=True,
                    submit_api_allowlist=["ticketing", "email", "webhook"],
                )
                session.add(tenant_config)
                await session.flush()
                seeded_tenant += 1
            else:
                tenant_config.is_enabled = True
                tenant_config.submit_api_allowlist = ["ticketing", "email", "webhook"]

            result = await session.execute(
                select(TenantConfigVersion).where(
                    TenantConfigVersion.tenant_config_id == tenant_config.id,
                    TenantConfigVersion.version_number == 1,
                )
            )
            tcv = result.scalar_one_or_none()
            tcv_snapshot = {
                "agent_id": agent_id,
                "is_enabled": True,
                "allowed_personas": template.get("allowed_personas", []),
                "requires_confirmation": bool(template.get("requires_confirmation", False)),
                "requires_approval": bool(template.get("requires_approval", False)),
                "submit_api_allowlist": ["ticketing", "email", "webhook"],
            }

            if tcv is None:
                tcv = TenantConfigVersion(
                    tenant_config_id=tenant_config.id,
                    tenant_id=DEFAULT_TENANT_ID,
                    agent_id=agent_id,
                    version_number=1,
                    status=ConfigVersionStatus.PUBLISHED,
                    config_snapshot=tcv_snapshot,
                    published_at=now,
                )
                session.add(tcv)
                await session.flush()
            else:
                tcv.status = ConfigVersionStatus.PUBLISHED
                tcv.config_snapshot = tcv_snapshot
                tcv.published_at = now

            tenant_config.active_version_id = tcv.id

        for seed in ACTION_SEEDS:
            action_id = seed["action_id"]
            template = seed["template_config"]

            result = await session.execute(
                select(ActionRegistry).where(ActionRegistry.action_id == action_id)
            )
            action = result.scalar_one_or_none()

            payload = {
                "action_id": action_id,
                "action_name": seed["action_name"],
                "description": seed.get("description", ""),
                "category": seed["category"],
                "required_permissions": template.get("allowed_personas", []),
                "requires_approval": bool(template.get("requires_approval", False)),
                "requires_confirmation": bool(template.get("requires_confirmation", False)),
                "approval_sla_hours": int(template.get("approval_sla_hours", 4)),
                "rollback_strategy": "compensating_tx" if template.get("is_risky") else "none",
                "dry_run_supported": True,
                "is_active": True,
                "ticketing_enabled": bool(template.get("ticketing_enabled", False)),
                "template_config": template,
                "template_schema_version": "1.0",
            }

            if action is None:
                action = ActionRegistry(**payload)
                session.add(action)
            else:
                for key, value in payload.items():
                    setattr(action, key, value)

        await session.commit()

    print(  # noqa: T201
        f"Seed complete: {seeded_defs} definitions, {seeded_tenant} tenant configs updated for {DEFAULT_TENANT_ID}"
    )


if __name__ == "__main__":
    asyncio.run(seed())

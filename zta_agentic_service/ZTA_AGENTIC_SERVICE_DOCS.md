# ZTA_AGENTIC_SERVICE_DOCS

## 1) WHAT IS ZTA_AGENTIC_SERVICE

ZTA Agentic Service is a multi-tenant, config-driven workflow execution service built on FastAPI, PostgreSQL, Redis, and Celery.

It is designed around zero-trust operational principles:
- Strong tenant isolation via required tenant headers and tenant-scoped DB access.
- Version-pinned execution against published configuration snapshots.
- Confirmation and approval gates for risky flows.
- Immutable audit logging with SHA-256 payload hashes.
- Sensitive-data controls for LLM-facing steps.

At runtime, the system maps a natural-language query to a registered agent/action template, enforces invariants, executes template steps through a generic step engine, and records execution/audit artifacts.

Primary use cases in this codebase:
- HR workflow examples (leave balance, leave approval, meeting scheduling).
- Finance/security examples (UPI payment, payroll query, incident response, refund, masking updates).
- Compliance/governance examples (DSAR, erasure, audit export, policy update, scheduled reporting).

Key properties:
- API-first service with a built-in web console at `/` and `/web`.
- Two-level registry model (global definition + tenant config override).
- 11 seeded agents and 12 seeded action templates.
- Deterministic template execution with optional LLM formatting/decision steps.

---

## 2) ARCHITECTURE

### 2.1 High-Level Components

- API Layer (FastAPI): request intake, dependency injection, routing, response contracts.
- Orchestration Layer: intent resolution, invariant checks, version pinning, lifecycle coordination.
- Template Runtime Layer: deterministic step execution engine supporting 8 step types.
- Registry Layer: definition/config lookup, versioning, publish/rollback, cache invalidation.
- Persistence Layer: PostgreSQL (12 tables) with SQLAlchemy async ORM.
- Cache Layer: Redis for registry caches, confirmation tokens, SLA timers.
- Worker Layer: Celery tasks for async notification/reporting/escalation workloads.
- Integration Layer: ticketing abstraction (Jira/ServiceNow/NoOp).
- Frontend Layer: single-page operations console in `app/web/index.html`.

### 2.2 Runtime Request Flow (`POST /execute`)

1. API receives request with mandatory `X-Tenant-ID`.
2. `orchestrator.execute` calls intent resolver.
3. Resolver fetches enabled tenant agents, scores by keyword/persona/context.
4. On confident match, orchestrator validates tenant invariant and resolves pinned versions.
5. Context manager creates `agent_executions` row and execution context.
6. State machine transitions to `validated` then `running`.
7. Executor loads and validates template, runs steps through `StepExecutor`.
8. Depending on template flags:
- pauses at `waiting_confirmation` with token, or
- pauses at `waiting_approval` with SLA key, or
- completes/fails.
9. State machine writes immutable audit rows for transitions.
10. API returns execution response plus trace ID.

### 2.3 Two Parallel Execution Styles

- Agent workflow path:
- Enter via `/execute`.
- Uses intent resolver + registry version pinning.
- Persists in `agent_executions`, `execution_steps`, `execution_audit_log`.

- Action template path:
- Enter via `/actions/{action_id}/execute`.
- Resolves template from `action_registry`.
- Supports dry-run preview mode.
- Persists in `action_executions`, `action_audit_log`.

### 2.4 State Model

Execution states (`ExecutionState`):
- `init`
- `validated`
- `running`
- `waiting_confirmation`
- `waiting_approval`
- `resumed`
- `completed`
- `failed`
- `rolled_back`

Valid transitions are explicitly enforced by `VALID_TRANSITIONS` in `state_machine.py`.

### 2.5 Security and Zero-Trust Controls

Invariant framework (`core/invariants.py`) enforces:
- `INVARIANT_TENANT_ISOLATION`
- `INVARIANT_FAIL_CLOSED`
- `INVARIANT_VERSION_PINNING`
- `INVARIANT_CHAIN_DEPTH`
- `INVARIANT_RISKY_ACTION_CONFIRMATION`
- `INVARIANT_LLM_NO_RAW_DATA`
- `INVARIANT_SUBMIT_API_ALLOWLIST`

Additional controls:
- Header-level tenant requirement (`X-Tenant-ID`).
- JSON structured logging with trace/tenant/execution context.
- Tokenized sensitive fields in handlers and LLM safety layer.

### 2.6 Observability

Every request includes:
- `trace_id` contextvar and response header `X-Trace-ID`.
- structured JSON logs for request entry/exit and errors.

Audit trails:
- Agent flow: `execution_audit_log` (immutable by DB rules).
- Action flow: `action_audit_log` (immutable by trigger).

---

## 3) DATABASE SCHEMA

The code currently models 12 operational tables.

### 3.1 Core Registry and Versioning

1. `agent_definitions`
- Global agent metadata and active definition pointer.
- Includes `template_config` JSONB and behavior flags.

2. `agent_definition_versions`
- Immutable definition version history.
- Tracks draft/published/rolled_back and snapshots.

3. `tenant_agent_configs`
- Per-tenant toggle and active tenant config pointer.
- Includes custom persona/SLA/allowlist overrides.

4. `tenant_config_versions`
- Immutable tenant version history snapshots.

### 3.2 Workflow Execution Tables

5. `agent_executions`
- One row per workflow execution.
- Stores query, persona, pinned version ids, state, output/error, timing.

6. `execution_steps`
- Per-step runtime records for workflow execution.

7. `execution_audit_log`
- Immutable workflow audit ledger with `payload_hash`.

8. `agent_trigger_rules`
- Trigger configuration scaffolding by tenant+agent.

9. `sensitive_access_events`
- Sensitive-field access telemetry and anomaly flags.

### 3.3 Action Execution Tables

10. `action_registry`
- Action template definitions and execution policy flags.

11. `action_executions`
- Runtime records for action invocations and previews.

12. `action_audit_log`
- Immutable action audit ledger with SHA-256 payload hash.

### 3.4 Enums Used

- `AgentStatus`: draft, active, beta, deprecated, disabled
- `ConfigVersionStatus`: draft, published, rolled_back
- `ExecutionState`: init, validated, running, waiting_confirmation, waiting_approval, resumed, completed, failed, rolled_back
- `PersonaType`: student, staff, admin, system, guest
- `RollbackStrategy`: soft_delete, compensating_tx, snapshot, none

### 3.5 Important Integrity/Index Characteristics

- Tenant and state indexes are present on high-traffic execution tables.
- Composite uniqueness:
- definition versions unique by `(agent_definition_id, version_number)`.
- tenant config versions unique by `(tenant_config_id, version_number)`.
- step rows unique by `(execution_id, step_index)`.
- Audit immutability:
- `execution_audit_log` protected by DB rules.
- `action_audit_log` protected by trigger+function.

---

## 4) THE 11 AGENTS

There are two representations in this repo:
- Runtime template agents seeded as `*_v1` IDs (used by resolver/executor).
- Legacy class handlers in `app/agents/handlers` (still tested and useful for reference behavior).

Canonical seeded runtime agent IDs:

1. `leave_balance_v1`
- Personas: staff, admin
- Risk: no
- Confirm: no
- Approval: no
- Purpose: return leave balances

2. `leave_approval_v1`
- Personas: staff, admin
- Risk: no
- Confirm: no
- Approval: yes
- Purpose: submit leave approval workflow

3. `upi_payment_v1`
- Personas: staff, admin
- Risk: yes
- Confirm: yes
- Approval: no
- Purpose: payment initiation flow

4. `meeting_scheduler_v1`
- Personas: staff, admin, student
- Risk: no
- Confirm: no
- Approval: no
- Purpose: meeting scheduling

5. `sensitive_field_monitor_v1`
- Personas: admin, system
- Risk: no
- Confirm: no
- Approval: no
- Purpose: monitor sensitive field access

6. `result_notification_v1`
- Personas: staff, admin, system
- Risk: no
- Confirm: no
- Approval: no
- Purpose: notifications

7. `fee_reminder_v1`
- Personas: admin, system
- Risk: no
- Confirm: no
- Approval: no
- Purpose: fee reminder dispatch

8. `email_draft_send_v1`
- Personas: staff, admin
- Risk: no
- Confirm: yes
- Approval: no
- Purpose: draft/send email behavior

9. `bulk_notification_v1`
- Personas: admin, system
- Risk: yes
- Confirm: yes
- Approval: yes
- Purpose: broad notification broadcast

10. `refund_processing_v1`
- Personas: admin, system
- Risk: yes
- Confirm: yes
- Approval: yes
- Purpose: refund workflow

11. `payroll_query_v1`
- Personas: admin, system
- Risk: no
- Confirm: no
- Approval: no
- Purpose: payroll retrieval with sensitive tokenization

### 4.1 Legacy Handler Behavior Highlights

The handler classes intentionally return tokenized/safe placeholders for sensitive fields:
- payroll values: `__SALARY_TOKEN__`, `__CTC_TOKEN__`, etc.
- payment fields: `__AMOUNT_TOKEN__`, `__UPI_TOKEN__`.
- recipient/email tokenization in messaging handlers.

---

## 5) THE 12 ACTION TEMPLATES

Seeded action IDs in `action_registry`:

1. `dsar_request_v1`
- Category: compliance
- Personas: staff/admin/system
- Approval: yes
- Confirm: no
- Ticketing: yes

2. `erasure_request_v1`
- Category: compliance
- Personas: admin/system
- Approval: yes
- Confirm: yes
- Risk: yes
- Ticketing: yes

3. `escalate_to_manager_v1`
- Category: governance
- Personas: staff/admin/system
- Ticketing: yes

4. `bulk_soft_delete_v1`
- Category: governance
- Personas: admin/system
- Confirm: yes
- Risk: yes

5. `field_masking_update_v1`
- Category: security
- Personas: admin/system
- Approval: yes

6. `consent_withdrawal_v1`
- Category: compliance
- Personas: staff/admin/system
- Confirm: yes

7. `incident_response_v1`
- Category: security
- Personas: admin/system
- Confirm: yes
- Risk: yes
- Ticketing: yes

8. `policy_update_v1`
- Category: governance
- Personas: admin/system
- Approval: yes

9. `connector_refresh_v1`
- Category: governance
- Personas: admin/system

10. `audit_export_v1`
- Category: compliance
- Personas: admin/system
- Approval: yes

11. `segment_activation_v1`
- Category: governance
- Personas: admin/system
- Confirm: yes
- Approval: yes
- Risk: yes

12. `scheduled_reporting_v1`
- Category: reporting
- Personas: admin/system

### 5.1 Action Runtime Contract

`POST /actions/{action_id}/execute` supports:
- `dry_run=true`: structural preview, no template steps executed.
- full run: template steps executed via step engine.

Action execution returns:
- `execution_id`
- `state`
- `output_summary`
- `data` payload
- `ticket_id` when produced
- `rollback_available`

Action audit entries are written on start, preview, completion/failure with hashed payload markers.

---

## 6) ROLES AND PERSONAS

System persona enum defines:
- `student`
- `staff`
- `admin`
- `system`
- `guest`

Current practical behavior:
- `guest` exists in enum but is not granted in seeded templates.
- persona gating is enforced by template `allowed_personas` and resolver filtering.
- request persona comes from payload (`ExecuteRequest.persona`), while tenant is enforced by header.

Permission examples:
- staff can execute user-facing HR/notification actions, but not payroll/admin-only actions.
- admin/system can execute sensitive/security/compliance actions.
- student has limited scope (primarily meeting scheduling and class-level legacy handler allowance).

---

## 7) JSON TEMPLATE SYSTEM

Templates are JSON objects stored in DB (`template_config`) and validated before publish/runtime.

### 7.1 Top-Level Template Shape

Required fields:
- `agent_id`
- `agent_name`
- `allowed_personas`
- `steps`

Common optional fields:
- `description`
- `intent_keywords`
- `input_schema`
- `output_schema`
- `rollback_steps`
- `constraints`
- `requires_confirmation`
- `requires_approval`
- `is_risky`

### 7.2 Step Types (8)

Supported step `type` values:
- `db_query`
- `db_write`
- `llm_format`
- `compute`
- `integration`
- `notify`
- `condition`
- `llm_decide`

Every step requires:
- `step_id`
- `type`
- `output_key`

### 7.3 Placeholder and Rendering Model

Placeholders use `{field}` syntax.

Used across:
- SQL templates
- prompt templates
- payload templates
- compute inputs
- conditions

Runtime builds a value map from:
- execution context (`tenant_id`, `persona`, `execution_id`, `query`)
- metadata
- prior step outputs

SQL rendering uses bound parameters and parenthesized replacement to preserve casts:
- template `{tenant_id}::text` becomes `(:tenant_id)::text`

### 7.4 Validation Rules

Validator checks:
- required top-level fields
- non-empty `steps`
- non-empty `intent_keywords`
- step-type-specific required fields
- duplicate `step_id`
- output schema keys produced by steps
- LLM sensitive-data safety constraints

Warnings include weak keyword lists and risky templates without rollback steps.

### 7.5 LLM Safety

For `llm_format` and `llm_decide`:
- if LLM disabled: deterministic fallback behavior.
- if enabled: input is validated by `LLMSafetyLayer`.
- raw sensitive patterns trigger invariant-style blocking.

Tokenization support exists for:
- key-name pattern detection (`email`, `phone`, `salary`, etc.)
- value pattern detection (email/phone/uuid/currency)

---

## 8) THE REGISTRY

Registry is the control plane for what can execute.

### 8.1 Two-Level Model

Level 1 (global):
- `agent_definitions`
- `agent_definition_versions`
- controlled via `/system/agents*` endpoints

Level 2 (tenant):
- `tenant_agent_configs`
- `tenant_config_versions`
- controlled via `/admin/agents*` endpoints

Execution pinning requires both active/published pointers:
- `tenant_agent_configs.active_version_id`
- `agent_definitions.active_version_id`

### 8.2 Core Registry Service Functions

Lookup path:
- `get_enabled_agents_for_tenant`
- `get_agent_by_id`
- `resolve_execution_versions`
- `get_template_config`

Lifecycle path:
- tenant draft/publish/rollback
- definition draft/publish/rollback
- status updates (draft/active/beta/etc.)

Stats and diagnostics:
- aggregated execution stats by state/agent
- definition version listing
- tenants-for-agent listing

### 8.3 Caching Strategy

Redis keys used by registry:
- `registry:enabled:{tenant}:{persona}`
- `registry:config:{tenant}:{agent}`
- `registry:definition:{agent}`
- `keywords:{tenant}`

Invalidation occurs on publish/rollback/enable/disable and template updates.

### 8.4 Fail-Closed Behavior

If published config/version resolution fails, orchestrator returns failed response and does not execute.

---

## 9) THE UI — COMPLETE GUIDE

The UI is a single-page console in `app/web/index.html`, served at `/` and mounted under `/web`.

### 9.1 Main Layout

- Top bar:
- persona tabs (`staff`, `admin`, `system`, `student`)
- connection status indicator
- editable tenant id

- Left sidebar sections:
- system checks
- 11 agents
- 12 actions
- registry editor entry

- Main panel modes:
- welcome
- runner
- system checks
- registry editor

- Bottom strip:
- run history pills with state icons and timing

### 9.2 Startup and Health

On init, UI:
- seeds editable query fields from defaults
- calls `/health`
- refreshes health every 60s

Connection states:
- Connected when health status is `ok`
- Offline otherwise

### 9.3 Runner Behavior

For agent/action execution:
- sends headers:
- `X-Tenant-ID`
- `X-Persona`
- sends body: persona, query, tenant_id

Modes:
- Run (normal)
- Dry Run (actions only)

Output cards handle:
- loading
- dry-run preview
- waiting confirmation
- waiting approval
- completed
- failed/error

### 9.4 Confirmation Flow

When backend returns `confirmation_token`:
- token is captured in UI state
- 15-minute countdown is shown
- confirm triggers `POST /confirm/{token}`
- cancel triggers `DELETE /confirm/{token}`

If countdown expires, UI auto-calls token cancel and marks run failed.

### 9.5 Approval Flow

For `waiting_approval`:
- UI exposes Approve and Reject buttons.
- requests:
- `POST /admin/actions/{execution_id}/approve`
- `POST /admin/actions/{execution_id}/reject`

### 9.6 Polling and Status Enrichment

UI polls every 2 seconds when run is active in waiting/running states.

Status fetch endpoints:
- workflow: `/executions/{execution_id}/status`
- action: `/actions/executions/{execution_id}` (fallback to workflow status endpoint)

### 9.7 System Checks Panel

Checks implemented:
1. Health Check (`GET /health`)
2. Agent Registry Integrity (`GET /system/agents`, expects 11)
3. Tenant Config Check (`GET /admin/agents`, enabled+published expectation)
4. Execution Stats (`GET /system/executions`)

### 9.8 Registry Editor

Capabilities:
- browse all agents/actions
- load agent template from `/system/agents/{agent_id}/template`
- edit metadata, personas, keywords, flags
- edit step list with modal for all 8 step types
- validate via `/registry/validate`
- save draft via `PUT /system/agents/{agent_id}/template`
- publish via `POST /system/agents/{agent_id}/publish`

Current limitation surfaced in UI:
- action template edit endpoint is not exposed like agent template editing.

---

## 10) API REFERENCE

All APIs require `X-Tenant-ID` unless explicitly system-level without tenant dependency.

### 10.1 Health

- `GET /health`
- returns `status`, `db`, `redis`, `version`

### 10.2 Workflow Execution

- `POST /execute`
- body: `tenant_id`, `persona`, `query`, `metadata`, `confirmed`
- `POST /confirm/{token}`
- resume pending confirmation
- `DELETE /confirm/{token}`
- cancel pending confirmation
- `GET /executions/{execution_id}/status`
- workflow status, step list, audit trail

### 10.3 Legacy Confirm Endpoint

- `POST /confirm`
- body: `confirmation_token`
- currently returns placeholder response from `confirm.py`

### 10.4 Admin (Tenant Config + Control)

- `GET /admin/agents`
- `GET /admin/agents/{agent_id}`
- `GET /admin/agents/{agent_id}/config`
- `PUT /admin/agents/{agent_id}/enable`
- `PUT /admin/agents/{agent_id}/disable`
- `PUT /admin/agents/{agent_id}/config`
- `GET /admin/agents/{agent_id}/versions`
- `POST /admin/agents/{agent_id}/publish`
- `POST /admin/agents/{agent_id}/rollback`
- `POST /admin/execute/by-agent/{agent_id}` diagnostic

Approval/audit admin endpoints:
- `POST /admin/actions/{execution_id}/approve`
- `POST /admin/actions/{execution_id}/reject`
- `GET /admin/actions/{execution_id}/audit`
- `GET /admin/actions/{execution_id}/status`

### 10.5 System Registry/Diagnostics

- `GET /system/config`
- `GET /system/handlers`
- `POST /registry/validate`
- `GET /registry/step-types`

Definition management:
- `GET /system/agents`
- `GET /system/agents/{agent_id}`
- `GET /system/agents/{agent_id}/template`
- `PUT /system/agents/{agent_id}/template`
- `POST /system/agents`
- `PUT /system/agents/{agent_id}`
- `PUT /system/agents/{agent_id}/status`
- `POST /system/agents/{agent_id}/publish`
- `POST /system/agents/{agent_id}/rollback`
- `GET /system/agents/{agent_id}/versions`
- `GET /system/agents/{agent_id}/tenants`

Execution stats:
- `GET /system/executions`

### 10.6 Action APIs

- `GET /actions`
- list active actions
- `GET /actions/{action_id}`
- action metadata + execution count
- `POST /actions/{action_id}/execute?dry_run=true|false`
- execute or preview action template
- `GET /actions/executions/{execution_id}`
- action execution detail + audit tail
- `POST /actions/executions/{execution_id}/approve`
- `POST /actions/executions/{execution_id}/reject`
- `GET /actions/executions/{execution_id}/audit`

---

## 11) INTEGRATION GUIDE

### 11.1 Local Runtime (Docker Compose)

Services:
- `api` (FastAPI)
- `postgres` (PostgreSQL 16)
- `redis` (Redis 7)
- `celery_worker`

Basic sequence:
1. Configure `.env` (or copy from `.env.example`).
2. `docker compose up --build`
3. Run seed script in container context to populate templates/config.
4. Open API at `http://localhost:8000`.
5. Open UI at `http://localhost:8000/`.

### 11.2 Python Environment and Dependencies

From `pyproject.toml`:
- Python >= 3.12
- FastAPI, SQLAlchemy async, asyncpg, Alembic
- Redis + Celery
- python-jose + passlib
- httpx, pydantic v2

### 11.3 Database Lifecycle

Two approaches present:
- Migrations via Alembic (`migrations/versions/0001`, `0002`).
- Bootstrap table creation via `create_all_tables()` in app startup.

Recommended operational pattern:
- Use Alembic for schema evolution.
- Use seed script for deterministic initial data and template publication.

### 11.4 Redis Integration

Used for:
- registry and keyword caching
- confirmation token storage (`confirm:{token}`)
- approval SLA keys (`sla:{execution_id}`)

### 11.5 Celery Integration

Configured in `app/workers/celery_app.py`.

Provided tasks include:
- email/bulk notifications
- workflow/action SLA escalation
- sensitive monitor compute
- scheduled reporting
- audit export delivery

### 11.6 Ticketing Integration

Provider selection via `TICKETING_PROVIDER`:
- `jira`
- `servicenow`
- `none` (NoOp)

Current providers are stubs but contract-ready (`create_ticket`, `update_ticket`).

### 11.7 LLM Integration

LLM controls in env:
- `LLM_ENABLED`
- `LLM_API_KEY`
- `LLM_MODEL`

Behavior:
- if disabled: LLM steps return deterministic rendered prompt/fallback option.
- if enabled: calls chat completions API with safety precheck.

### 11.8 Security Integration Notes

JWT/password utilities are implemented in `core/security.py`.
Route-level JWT enforcement is not currently wired into endpoint dependencies.

---

## 12) QUICK REFERENCE

### 12.1 Defaults

- Default tenant seed ID: `00000000-0000-0000-0000-000000000001`
- Default approval actor used in UI/admin flows: `11111111-1111-1111-1111-111111111111` or zero UUID fallbacks in some endpoints
- Confirmation token TTL: 15 minutes
- Default max chain depth: 3
- Default execution timeout: 30 seconds

### 12.2 Core Files by Responsibility

- App entry/lifecycle: `app/main.py`
- Invariants: `app/core/invariants.py`
- Runtime executor: `app/services/executor.py`
- Step engine: `app/services/step_executor.py`
- Orchestration: `app/services/orchestrator.py`
- Registry control plane: `app/services/registry_service.py`
- State machine/audit transitions: `app/services/state_machine.py`
- API routes: `app/api/routes/*`
- UI: `app/web/index.html`
- Seed definitions/actions: `seed_agent_templates.py`
- ORM schema: `app/db/models.py`

### 12.3 Most-Used Endpoints

- `GET /health`
- `POST /execute`
- `POST /confirm/{token}`
- `GET /executions/{id}/status`
- `GET /system/agents`
- `GET /admin/agents`
- `POST /actions/{action_id}/execute`
- `GET /actions/executions/{id}`

### 12.4 Execution Troubleshooting Checklist

1. Confirm `X-Tenant-ID` is set and valid UUID.
2. Confirm tenant agent is enabled and published.
3. Confirm definition has active published version.
4. Check resolver output for persona mismatch/no keyword confidence.
5. Check `/executions/{id}/status` for failing step and `error_detail`.
6. Inspect audit trail hashes for event sequence integrity.
7. Check Redis health and confirmation token/SLA key lifecycle.
8. If LLM enabled, validate tokenization/safety conditions.

### 12.5 Known Design Nuances

- Legacy handler classes and template runtime coexist; `/execute` path is template-driven.
- `POST /confirm` (without token path) is a placeholder compatibility endpoint.
- UI can fully edit/publish agent templates but not action templates through equivalent edit endpoints.
- JWT helpers exist, but endpoint authorization policy is not yet fully enforced.

---

End of documentation.
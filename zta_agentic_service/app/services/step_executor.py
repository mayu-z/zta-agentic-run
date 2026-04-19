"""Generic template step executor for registry-defined behavior."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.invariants import LLMRawDataViolation, UnauthorizedEndpointViolation
from app.core.logging import get_logger
from app.db.models import ActionExecution
from app.integrations.ticketing import get_ticketing_provider
from app.schemas.execution import ExecutionContext
from app.services.llm_safety import LLMSafetyLayer

logger = get_logger(__name__)

_PLACEHOLDER_RE = re.compile(r"{([a-zA-Z0-9_\.]+)}")
_SQL_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class UnknownStepTypeError(Exception):
    pass


def get_supported_step_types() -> list[dict[str, Any]]:
    return [
        {
            "type": "db_query",
            "description": "Query the database",
            "required_fields": ["step_id", "type", "output_key", "query_template"],
        },
        {
            "type": "db_write",
            "description": "Write to the database",
            "required_fields": ["step_id", "type", "output_key", "write_template"],
        },
        {
            "type": "llm_format",
            "description": "Format output using LLM",
            "required_fields": ["step_id", "type", "output_key", "prompt_template"],
        },
        {
            "type": "compute",
            "description": "Deterministic calculation",
            "required_fields": ["step_id", "type", "output_key", "operation"],
        },
        {
            "type": "integration",
            "description": "Call external service",
            "required_fields": ["step_id", "type", "output_key", "integration", "action"],
        },
        {
            "type": "notify",
            "description": "Send notification",
            "required_fields": ["step_id", "type", "output_key"],
        },
        {
            "type": "condition",
            "description": "Branch based on condition",
            "required_fields": ["step_id", "type", "output_key", "if_true", "if_false"],
        },
        {
            "type": "llm_decide",
            "description": "LLM-based decision routing",
            "required_fields": ["step_id", "type", "output_key", "prompt", "options"],
        },
    ]


class StepExecutor:
    """Execute a single step in a template-defined flow."""

    def __init__(
        self,
        db: AsyncSession,
        template: dict[str, Any] | None = None,
        llm_safety: LLMSafetyLayer | None = None,
        endpoint_allowlist: list[str] | None = None,
    ) -> None:
        self.db = db
        self.template = template or {}
        self.llm_safety = llm_safety or LLMSafetyLayer()
        self.endpoint_allowlist = endpoint_allowlist or []

    async def execute_step(
        self,
        step: dict[str, Any],
        context: ExecutionContext,
        step_outputs: dict[str, Any],
    ) -> dict[str, Any]:
        step_type = step["type"]
        if step_type == "db_query":
            return await self._run_db_query(step, context, step_outputs)
        if step_type == "db_write":
            return await self._run_db_write(step, context, step_outputs)
        if step_type == "llm_format":
            return await self._run_llm_format(step, context, step_outputs)
        if step_type == "compute":
            return await self._run_compute(step, context, step_outputs)
        if step_type == "integration":
            return await self._run_integration(step, context, step_outputs)
        if step_type == "notify":
            return await self._run_notify(step, context, step_outputs)
        if step_type == "condition":
            return await self._run_condition(step, context, step_outputs)
        if step_type == "llm_decide":
            return await self._run_llm_decide(step, context, step_outputs)
        raise UnknownStepTypeError(step_type)

    async def _run_db_query(
        self,
        step: dict[str, Any],
        context: ExecutionContext,
        outputs: dict[str, Any],
    ) -> dict[str, Any]:
        query_template = str(step.get("query_template", ""))
        sql_text, params = self._render_sql_template(query_template, context, outputs)

        result = await self.db.execute(text(sql_text), params)
        rows = [dict(r) for r in result.mappings().all()]

        return {step["output_key"]: rows}

    async def _run_db_write(
        self,
        step: dict[str, Any],
        context: ExecutionContext,
        outputs: dict[str, Any],
    ) -> dict[str, Any]:
        write_template = step.get("write_template", {})
        if not isinstance(write_template, dict):
            raise ValueError("write_template must be an object")

        table = str(write_template.get("table", "")).strip()
        operation = str(write_template.get("operation", "insert")).strip().lower()
        if not _SQL_IDENT_RE.match(table):
            raise ValueError("Unsafe table name in write_template")

        rendered_fields = self._render_object(
            write_template.get("fields", {}),
            context,
            outputs,
        )
        if not isinstance(rendered_fields, dict):
            raise ValueError("write_template.fields must be an object")

        for key in rendered_fields.keys():
            if not _SQL_IDENT_RE.match(str(key)):
                raise ValueError("Unsafe field name in write_template.fields")

        if operation == "update":
            where_obj = self._render_object(write_template.get("where", {}), context, outputs)
            if not isinstance(where_obj, dict) or not where_obj:
                raise ValueError("write_template.where is required for update")
            for key in where_obj.keys():
                if not _SQL_IDENT_RE.match(str(key)):
                    raise ValueError("Unsafe field in write_template.where")

            set_parts = []
            where_parts = []
            params: dict[str, Any] = {}
            for idx, (col, val) in enumerate(rendered_fields.items()):
                p = f"set_{idx}"
                set_parts.append(f"{col} = :{p}")
                params[p] = val
            for idx, (col, val) in enumerate(where_obj.items()):
                p = f"where_{idx}"
                where_parts.append(f"{col} = :{p}")
                params[p] = val

            sql_text = (
                f"UPDATE {table} SET " + ", ".join(set_parts) + " WHERE " + " AND ".join(where_parts)
            )
            result = await self.db.execute(text(sql_text), params)
            out_value: Any = result.rowcount
        else:
            cols = list(rendered_fields.keys())
            placeholders = [f":v_{idx}" for idx, _ in enumerate(cols)]
            params = {f"v_{idx}": rendered_fields[c] for idx, c in enumerate(cols)}
            sql_text = (
                f"INSERT INTO {table} (" + ", ".join(cols) + ") VALUES (" + ", ".join(placeholders) + ") RETURNING id"
            )
            result = await self.db.execute(text(sql_text), params)
            out_value = result.scalar_one_or_none()
            if out_value is None:
                out_value = result.rowcount

        return {step["output_key"]: out_value}

    async def _run_llm_format(
        self,
        step: dict[str, Any],
        context: ExecutionContext,
        outputs: dict[str, Any],
    ) -> dict[str, Any]:
        prompt_template = str(step.get("prompt_template", ""))
        rendered_prompt = self._render_template(prompt_template, context, outputs)

        settings = get_settings()
        if not settings.LLM_ENABLED:
            return {step["output_key"]: rendered_prompt}

        safe = self.llm_safety.validate_llm_input({"prompt": rendered_prompt})
        if not safe:
            raise LLMRawDataViolation(
                invariant_name="INVARIANT_LLM_NO_RAW_DATA",
                tenant_id=str(context.tenant_id),
                execution_id=str(context.execution_id),
                detail="LLM input contains raw sensitive data",
            )

        llm_output = await self._call_llm(rendered_prompt)
        return {step["output_key"]: llm_output}

    async def _run_compute(
        self,
        step: dict[str, Any],
        context: ExecutionContext,
        outputs: dict[str, Any],
    ) -> dict[str, Any]:
        operation = str(step.get("operation", "")).strip().lower()

        if operation == "date_add":
            raw_input = self._resolve_value(step.get("input", "now()"), context, outputs)
            days = int(step.get("days", 0))
            if str(raw_input).lower() in {"now()", "now"}:
                base = datetime.now(UTC)
            else:
                base = datetime.fromisoformat(str(raw_input).replace("Z", "+00:00"))
            value: Any = (base + timedelta(days=days)).isoformat()
        elif operation == "date_diff":
            date1 = self._resolve_value(step.get("date1"), context, outputs)
            date2 = self._resolve_value(step.get("date2"), context, outputs)
            d1 = datetime.fromisoformat(str(date1).replace("Z", "+00:00"))
            d2 = datetime.fromisoformat(str(date2).replace("Z", "+00:00"))
            value = (d1 - d2).days
        elif operation == "count":
            source = self._resolve_value(step.get("input", []), context, outputs)
            value = len(source) if isinstance(source, list) else 0
        elif operation == "sum":
            source = self._resolve_value(step.get("input", []), context, outputs)
            field = str(step.get("field", "")).strip()
            if not isinstance(source, list):
                value = 0
            elif field:
                value = sum(float(item.get(field, 0)) for item in source if isinstance(item, dict))
            else:
                value = sum(float(item) for item in source)
        elif operation == "sha256":
            source = self._resolve_value(step.get("value", step.get("input", "")), context, outputs)
            value = hashlib.sha256(str(source).encode("utf-8")).hexdigest()
        elif operation == "concat":
            source = self._resolve_value(step.get("input", []), context, outputs)
            if isinstance(source, list):
                value = "".join(str(x) for x in source)
            else:
                value = str(source)
        elif operation == "now":
            value = datetime.now(UTC).isoformat()
        else:
            raise ValueError(f"Unsupported compute operation: {operation}")

        return {step["output_key"]: value}

    async def _run_integration(
        self,
        step: dict[str, Any],
        context: ExecutionContext,
        outputs: dict[str, Any],
    ) -> dict[str, Any]:
        integration = str(step.get("integration", "")).strip().lower()
        action = str(step.get("action", "")).strip().lower()
        if integration not in {"ticketing", "email", "webhook"}:
            raise ValueError(f"Unsupported integration target: {integration}")

        allowlist = self.endpoint_allowlist or context.metadata.get("submit_api_allowlist", [])
        if allowlist and integration not in allowlist:
            raise UnauthorizedEndpointViolation(
                invariant_name="INVARIANT_SUBMIT_API_ALLOWLIST",
                tenant_id=str(context.tenant_id),
                execution_id=str(context.execution_id),
                detail=f"Integration '{integration}' not in submit_api_allowlist",
            )

        payload = self._render_object(step.get("payload_template", {}), context, outputs)

        if integration == "ticketing":
            provider = get_ticketing_provider()
            if action == "create_ticket":
                result: Any = await provider.create_ticket(
                    title=str(payload.get("title", "Template Request")),
                    description=str(payload.get("description", "")),
                    priority=str(payload.get("priority", "medium")),
                    metadata={"execution_id": str(context.execution_id), **payload},
                )
            else:
                result = {"status": "unsupported_action", "action": action}
        elif integration == "email":
            from app.workers.tasks import send_email_task

            task_res = send_email_task.delay(
                str(payload.get("to", "")),
                str(payload.get("subject", "")),
                str(payload.get("body", "")),
                str(context.execution_id),
            )
            result = {"queued": True, "task_id": str(task_res.id)}
        else:
            url = str(payload.get("url", "")).strip()
            body = payload.get("body", payload)
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.post(url, json=body)
            result = {"status_code": resp.status_code, "ok": resp.is_success}

        return {step["output_key"]: result}

    async def _run_notify(
        self,
        step: dict[str, Any],
        context: ExecutionContext,
        outputs: dict[str, Any],
    ) -> dict[str, Any]:
        payload = self._render_object(step.get("payload_template", {}), context, outputs)
        channel = str(step.get("channel", "email")).strip().lower()

        if channel == "email":
            from app.workers.tasks import send_email_task

            task_res = send_email_task.delay(
                str(payload.get("to", "")),
                str(payload.get("subject", "Notification")),
                str(payload.get("body", "")),
                str(context.execution_id),
            )
            result: Any = {"queued": True, "task_id": str(task_res.id)}
        else:
            from app.workers.tasks import bulk_notification_task

            task_res = bulk_notification_task.delay(
                str(payload.get("message", "")),
                str(payload.get("persona", context.persona.value)),
                str(context.tenant_id),
                str(context.execution_id),
            )
            result = {"queued": True, "task_id": str(task_res.id)}

        return {step["output_key"]: result}

    async def _run_condition(
        self,
        step: dict[str, Any],
        context: ExecutionContext,
        outputs: dict[str, Any],
    ) -> dict[str, Any]:
        condition_expr = str(step.get("condition", "")).strip()
        cond_result = False

        if condition_expr:
            cond_result = self._evaluate_condition_expression(condition_expr, context, outputs)
        else:
            left = self._resolve_value(step.get("left"), context, outputs)
            right = self._resolve_value(step.get("right"), context, outputs)
            operator = str(step.get("operator", "equals")).strip().lower()
            cond_result = self._evaluate_condition_operator(left, right, operator)

        next_step = step.get("if_true") if cond_result else step.get("if_false")
        return {
            step["output_key"]: cond_result,
            "next_step": str(next_step) if next_step else "",
        }

    async def _run_llm_decide(
        self,
        step: dict[str, Any],
        context: ExecutionContext,
        outputs: dict[str, Any],
    ) -> dict[str, Any]:
        prompt_template = str(step.get("prompt", ""))
        rendered_prompt = self._render_template(prompt_template, context, outputs)

        settings = get_settings()
        options = step.get("options", {})
        if not isinstance(options, dict) or not options:
            raise ValueError("llm_decide requires non-empty options")

        if not settings.LLM_ENABLED:
            decision = next(iter(options.keys()))
            return {
                step["output_key"]: decision,
                "next_step": str(options[decision]),
            }

        safe = self.llm_safety.validate_llm_input({"prompt": rendered_prompt})
        if not safe:
            raise LLMRawDataViolation(
                invariant_name="INVARIANT_LLM_NO_RAW_DATA",
                tenant_id=str(context.tenant_id),
                execution_id=str(context.execution_id),
                detail="LLM decision prompt contains raw sensitive data",
            )

        decision = (await self._call_llm(rendered_prompt)).strip().lower()

        if decision not in options:
            logger.warning(
                "llm_decide_invalid_option",
                extra={"detail": {"decision": decision, "options": list(options.keys())}},
            )
            decision = next(iter(options.keys()))

        return {
            step["output_key"]: decision,
            "next_step": str(options[decision]),
        }

    def _render_template(
        self,
        template_str: str,
        context: ExecutionContext,
        outputs: dict[str, Any],
    ) -> str:
        value_map = self._build_value_map(context, outputs)

        def _replace(match: re.Match[str]) -> str:
            full_key = match.group(1)
            leaf_key = full_key.split(".")[-1]
            value = value_map.get(full_key, value_map.get(leaf_key))
            if value is None:
                logger.warning(
                    "template_placeholder_missing",
                    extra={"detail": {"placeholder": full_key}},
                )
                return ""
            if isinstance(value, (dict, list)):
                return json.dumps(value, default=str)
            return str(value)

        return _PLACEHOLDER_RE.sub(_replace, template_str or "")

    def _resolve_value(
        self,
        value: Any,
        context: ExecutionContext,
        outputs: dict[str, Any],
    ) -> Any:
        if isinstance(value, str):
            token = value.strip()
            if token.startswith("{") and token.endswith("}") and _PLACEHOLDER_RE.fullmatch(token):
                key = token[1:-1]
                value_map = self._build_value_map(context, outputs)
                return value_map.get(key, value_map.get(key.split(".")[-1]))
            return self._render_template(value, context, outputs)
        if isinstance(value, dict):
            return {k: self._resolve_value(v, context, outputs) for k, v in value.items()}
        if isinstance(value, list):
            return [self._resolve_value(v, context, outputs) for v in value]
        return value

    def _render_object(
        self,
        obj: Any,
        context: ExecutionContext,
        outputs: dict[str, Any],
    ) -> Any:
        return self._resolve_value(obj, context, outputs)

    def _build_value_map(
        self,
        context: ExecutionContext,
        outputs: dict[str, Any],
    ) -> dict[str, Any]:
        value_map: dict[str, Any] = {
            "tenant_id": str(context.tenant_id),
            "persona": context.persona.value,
            "execution_id": str(context.execution_id),
            "query": context.query,
        }

        metadata = context.metadata or {}
        if isinstance(metadata, dict):
            value_map.update(metadata)
            for key, value in metadata.items():
                value_map[f"context.{key}"] = value

        value_map.update(outputs)
        return value_map

    def _render_sql_template(
        self,
        query_template: str,
        context: ExecutionContext,
        outputs: dict[str, Any],
    ) -> tuple[str, dict[str, Any]]:
        value_map = self._build_value_map(context, outputs)
        params: dict[str, Any] = {}

        def _replace(match: re.Match[str]) -> str:
            full_key = match.group(1)
            leaf_key = full_key.split(".")[-1]
            value = value_map.get(full_key, value_map.get(leaf_key))
            params[leaf_key] = value
            # Parenthesized bind keeps casts like "{tenant_id}::text" valid
            # after replacement: "(:tenant_id)::text".
            return f"(:{leaf_key})"

        sql_text = _PLACEHOLDER_RE.sub(_replace, query_template)
        return sql_text, params

    def _evaluate_condition_expression(
        self,
        condition_expr: str,
        context: ExecutionContext,
        outputs: dict[str, Any],
    ) -> bool:
        pattern = re.compile(r"^\s*(.+?)\s*(==|!=|>=|<=|>|<)\s*(.+?)\s*$")
        match = pattern.match(condition_expr)
        if not match:
            return False

        left_raw, op, right_raw = match.group(1), match.group(2), match.group(3)
        left = self._resolve_value(left_raw, context, outputs)
        right = self._resolve_value(right_raw, context, outputs)

        # Normalize simple literals.
        left = self._coerce_literal(left)
        right = self._coerce_literal(right)

        return self._evaluate_condition_operator(left, right, op)

    def _evaluate_condition_operator(self, left: Any, right: Any, operator: str) -> bool:
        op = operator.lower()
        if op in {"==", "equals"}:
            return left == right
        if op in {"!=", "ne"}:
            return left != right
        if op in {">", "gt"}:
            return left > right
        if op in {"<", "lt"}:
            return left < right
        if op in {">=", "gte"}:
            return left >= right
        if op in {"<=", "lte"}:
            return left <= right
        if op == "contains":
            if isinstance(left, (list, tuple, set, str)):
                return right in left
            return False
        if op == "is_empty":
            return left in (None, "", [], {}, ())
        return False

    def _coerce_literal(self, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        stripped = value.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            return stripped
        if stripped.startswith("\"") and stripped.endswith("\""):
            return stripped[1:-1]
        if stripped.startswith("'") and stripped.endswith("'"):
            return stripped[1:-1]
        if stripped.lower() in {"true", "false"}:
            return stripped.lower() == "true"
        try:
            if "." in stripped:
                return float(stripped)
            return int(stripped)
        except ValueError:
            return stripped

    async def _call_llm(self, prompt: str) -> str:
        settings = get_settings()
        if not settings.LLM_API_KEY or not settings.LLM_MODEL:
            return prompt

        headers = {
            "Authorization": f"Bearer {settings.LLM_API_KEY}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": settings.LLM_MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.1,
        }

        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers=headers,
                    json=payload,
                )
                resp.raise_for_status()
                data = resp.json()
                return (
                    data.get("choices", [{}])[0]
                    .get("message", {})
                    .get("content", "")
                    .strip()
                    or prompt
                )
        except Exception as exc:
            logger.warning(
                "llm_call_failed_fallback",
                extra={"detail": {"error": str(exc)}},
            )
            return prompt


async def run_template_steps_for_action(
    db: AsyncSession,
    action_execution: ActionExecution,
    template: dict[str, Any],
    context: ExecutionContext,
) -> dict[str, Any]:
    """Reusable helper for action routes to execute registry templates."""
    step_executor = StepExecutor(db=db, template=template)
    outputs: dict[str, Any] = {}
    steps = template.get("steps", []) or []
    step_idx_map = {
        str(step.get("step_id")): idx
        for idx, step in enumerate(steps)
        if isinstance(step, dict) and step.get("step_id")
    }

    idx = 0
    guard = max(1, len(steps) * 5)
    hops = 0
    while idx < len(steps):
        hops += 1
        if hops > guard:
            raise RuntimeError("Step graph exceeded max hops")

        step = steps[idx]
        result = await step_executor.execute_step(step, context, outputs)
        outputs.update(result)

        next_step = result.get("next_step")
        if isinstance(next_step, str) and next_step in step_idx_map:
            idx = step_idx_map[next_step]
        else:
            idx += 1

    return outputs

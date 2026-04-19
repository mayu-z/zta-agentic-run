"""Template validation for registry-defined agent/action behavior."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

SUPPORTED_STEP_TYPES = {
    "db_query",
    "db_write",
    "llm_format",
    "compute",
    "integration",
    "notify",
    "condition",
    "llm_decide",
}

_REQUIRED_TOP_LEVEL = {"agent_id", "agent_name", "allowed_personas", "steps"}
_STEP_REQUIRED_FIELDS = {"step_id", "type", "output_key"}
_PLACEHOLDER_RE = re.compile(r"{([a-zA-Z0-9_\.]+)}")


@dataclass(slots=True)
class ValidationResult:
    valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class TemplateValidator:
    """Validate template_config payloads before save/publish."""

    def validate(self, template: dict[str, Any]) -> ValidationResult:
        errors: list[str] = []
        warnings: list[str] = []

        missing_top = sorted(_REQUIRED_TOP_LEVEL - set(template.keys()))
        if missing_top:
            errors.append(f"Missing required top-level fields: {', '.join(missing_top)}")

        steps = template.get("steps")
        if not isinstance(steps, list) or not steps:
            errors.append("Template field 'steps' must be a non-empty list")
            return ValidationResult(valid=False, errors=errors, warnings=warnings)

        keywords = template.get("intent_keywords", [])
        if not isinstance(keywords, list) or not keywords:
            errors.append("Field 'intent_keywords' must be a non-empty list")
        elif len(keywords) < 3:
            warnings.append("intent_keywords list is short; intent matching may be weak")

        input_schema = template.get("input_schema", {})
        if input_schema and not isinstance(input_schema, dict):
            errors.append("Field 'input_schema' must be an object")

        output_schema = template.get("output_schema", {})
        if output_schema and not isinstance(output_schema, dict):
            errors.append("Field 'output_schema' must be an object")

        step_ids: set[str] = set()
        output_keys: list[str] = []
        for idx, step in enumerate(steps):
            if not isinstance(step, dict):
                errors.append(f"Step at index {idx} must be an object")
                continue

            step_errors = self.validate_step(step)
            errors.extend(step_errors)

            sid = str(step.get("step_id", "")).strip()
            if sid:
                if sid in step_ids:
                    errors.append(f"Duplicate step_id found: {sid}")
                step_ids.add(sid)

            out_key = str(step.get("output_key", "")).strip()
            if out_key:
                output_keys.append(out_key)

        referenced_inputs = self._extract_referenced_input_fields(template)
        for field_name, field_cfg in (input_schema or {}).items():
            if not isinstance(field_cfg, dict):
                errors.append(f"input_schema.{field_name} must be an object")
                continue

            required = bool(field_cfg.get("required", False))
            if required and field_name not in referenced_inputs:
                warnings.append(
                    f"Required input field '{field_name}' is not referenced in any step template"
                )

        errors.extend(self.check_llm_data_safety(template))

        is_risky = bool(template.get("is_risky", False))
        rollback_steps = template.get("rollback_steps", [])
        if is_risky and not isinstance(rollback_steps, list):
            errors.append("Field 'rollback_steps' must be a list when is_risky=true")
        if is_risky and not rollback_steps:
            warnings.append("Template marked is_risky=true but rollback_steps is empty")

        schema_keys = set((output_schema or {}).keys())
        produced_keys = set(output_keys)
        if output_schema:
            missing_output = sorted(schema_keys - produced_keys)
            if missing_output:
                errors.append(
                    "output_schema keys not produced by steps: " + ", ".join(missing_output)
                )

        return ValidationResult(valid=len(errors) == 0, errors=errors, warnings=warnings)

    def validate_step(self, step: dict[str, Any]) -> list[str]:
        errors: list[str] = []

        missing = sorted(_STEP_REQUIRED_FIELDS - set(step.keys()))
        if missing:
            errors.append(
                f"Step '{step.get('step_id', '<unknown>')}' missing fields: {', '.join(missing)}"
            )
            return errors

        step_type = str(step.get("type", "")).strip()
        if step_type not in SUPPORTED_STEP_TYPES:
            errors.append(
                f"Step '{step.get('step_id')}' has unsupported type '{step_type}'"
            )
            return errors

        if step_type == "db_query" and "query_template" not in step:
            errors.append(f"Step '{step.get('step_id')}' missing query_template")
        elif step_type == "db_write" and "write_template" not in step:
            errors.append(f"Step '{step.get('step_id')}' missing write_template")
        elif step_type == "llm_format" and "prompt_template" not in step:
            errors.append(f"Step '{step.get('step_id')}' missing prompt_template")
        elif step_type == "compute" and "operation" not in step:
            errors.append(f"Step '{step.get('step_id')}' missing operation")
        elif step_type == "integration":
            if "integration" not in step:
                errors.append(f"Step '{step.get('step_id')}' missing integration")
            if "action" not in step:
                errors.append(f"Step '{step.get('step_id')}' missing action")
        elif step_type == "condition":
            if "if_true" not in step or "if_false" not in step:
                errors.append(
                    f"Step '{step.get('step_id')}' condition requires if_true and if_false"
                )
        elif step_type == "llm_decide":
            options = step.get("options")
            if not isinstance(options, dict) or not options:
                errors.append(f"Step '{step.get('step_id')}' llm_decide requires options map")

        return errors

    def check_llm_data_safety(self, template: dict[str, Any]) -> list[str]:
        """Block sensitive fields from reaching LLM prompts without tokenization."""
        errors: list[str] = []

        input_schema = template.get("input_schema", {}) or {}
        constraints = template.get("constraints", {}) or {}
        tokenize_fields = set(constraints.get("tokenize_fields", []) or [])

        sensitive_sources: dict[str, bool] = {}
        for field_name, cfg in input_schema.items():
            if isinstance(cfg, dict) and cfg.get("sensitive", False):
                sensitive_sources[field_name] = True

        # tokenized_input is always considered safe for llm prompts.
        tokenized_keys: set[str] = {"tokenized_input", *tokenize_fields}

        for step in template.get("steps", []) or []:
            if not isinstance(step, dict):
                continue

            step_type = step.get("type")
            out_key = str(step.get("output_key", "")).strip()
            fields_to_scan: list[str] = []

            if step_type == "llm_format":
                fields_to_scan.append(str(step.get("prompt_template", "")))
            if step_type == "llm_decide":
                fields_to_scan.append(str(step.get("prompt", "")))

            for text in fields_to_scan:
                for var in self._extract_placeholders(text):
                    if var in tokenized_keys:
                        continue
                    if sensitive_sources.get(var, False):
                        errors.append(
                            "Sensitive field '"
                            + var
                            + "' cannot be used directly in LLM prompt; tokenize it first"
                        )

            # Track sensitivity propagation.
            if out_key:
                if bool(step.get("tokenizes", False)):
                    tokenized_keys.add(out_key)
                    sensitive_sources[out_key] = False
                    continue

                if step.get("sensitive_output", False):
                    sensitive_sources[out_key] = True
                    continue

                source_sensitive = False
                source_texts: list[str] = []
                for key in ("query_template", "prompt_template", "condition"):
                    if key in step:
                        source_texts.append(str(step.get(key, "")))
                if step_type == "compute":
                    source_texts.append(str(step.get("input", "")))
                    source_texts.append(str(step.get("value", "")))
                for st in source_texts:
                    for var in self._extract_placeholders(st):
                        if sensitive_sources.get(var, False):
                            source_sensitive = True
                            break
                sensitive_sources[out_key] = source_sensitive

                if step_type == "compute" and step.get("operation") == "sha256":
                    sensitive_sources[out_key] = False
                    tokenized_keys.add(out_key)

        return errors

    def _extract_referenced_input_fields(self, template: dict[str, Any]) -> set[str]:
        refs: set[str] = set()
        for step in template.get("steps", []) or []:
            if not isinstance(step, dict):
                continue

            text_fields = [
                "query_template",
                "prompt_template",
                "condition",
                "input",
                "value",
            ]
            for field in text_fields:
                if field in step and isinstance(step[field], str):
                    refs.update(self._extract_placeholders(step[field]))

            for field in ("write_template", "payload_template"):
                if field in step:
                    refs.update(self._extract_placeholders_from_obj(step[field]))

        return refs

    def _extract_placeholders_from_obj(self, obj: Any) -> set[str]:
        refs: set[str] = set()
        if isinstance(obj, dict):
            for value in obj.values():
                refs.update(self._extract_placeholders_from_obj(value))
        elif isinstance(obj, list):
            for value in obj:
                refs.update(self._extract_placeholders_from_obj(value))
        elif isinstance(obj, str):
            refs.update(self._extract_placeholders(obj))
        return refs

    def _extract_placeholders(self, text: str) -> set[str]:
        return {m.group(1).split(".")[-1] for m in _PLACEHOLDER_RE.finditer(text or "")}


template_validator = TemplateValidator()

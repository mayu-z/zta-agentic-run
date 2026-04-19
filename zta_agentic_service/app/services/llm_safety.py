"""
LLM Safety Layer — data protection for LLM interactions.

Runs BEFORE any LLM call to enforce INVARIANT_LLM_NO_RAW_DATA.
Tokenizes sensitive values, validates inputs/outputs, and
maintains a server-side token map that is never sent to the LLM.

Sensitive field patterns:
  name, email, phone, salary, amount, account, id, address,
  medical, personal

Value patterns detected:
  email addresses, phone numbers, UUIDs, currency amounts
"""

from __future__ import annotations

import re
from typing import Any

from app.core.logging import get_logger

logger = get_logger(__name__)


# ═══════════════════════════════════════════════════════════════════════
# Sensitive field patterns
# ═══════════════════════════════════════════════════════════════════════

SENSITIVE_KEY_PATTERNS = re.compile(
    r"(name|email|phone|salary|amount|account|id|address|medical|personal)",
    re.IGNORECASE,
)

# Value-level detection patterns
EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b")
PHONE_PATTERN = re.compile(r"\b(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b")
UUID_PATTERN = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)
CURRENCY_PATTERN = re.compile(r"(?:[$₹€£¥])\s?\d[\d,]*\.?\d*|\d[\d,]*\.?\d*\s?(?:USD|INR|EUR|GBP)")
# Generic amounts like "50000", "1,00,000"
AMOUNT_PATTERN = re.compile(r"\b\d{1,3}(?:[,]\d{2,3})*(?:\.\d{1,2})?\b")

VALUE_PATTERNS = [
    ("email", EMAIL_PATTERN),
    ("phone", PHONE_PATTERN),
    ("uuid", UUID_PATTERN),
    ("currency", CURRENCY_PATTERN),
]


class LLMSafetyLayer:
    """Tokenization and validation for LLM interactions."""

    def __init__(self) -> None:
        self._token_counter = 0

    def _next_token(self) -> str:
        """Generate the next token placeholder."""
        self._token_counter += 1
        return f"__TOKEN_{self._token_counter}__"

    def tokenize_payload(self, data: dict) -> tuple[dict, dict]:
        """
        Replace sensitive values with tokens.
        Returns (tokenized_data, token_map).

        token_map is stored server-side only, never sent to LLM.

        Fields to tokenize:
        - Any key containing sensitive patterns
        - Any value that looks like email, phone, UUID, or currency
        """
        self._token_counter = 0
        token_map: dict[str, str] = {}
        tokenized = self._tokenize_recursive(data, token_map)

        if token_map:
            logger.debug(
                "llm_payload_tokenized",
                extra={"detail": {"token_count": len(token_map)}},
            )

        return tokenized, token_map

    def _tokenize_recursive(self, obj: Any, token_map: dict[str, str]) -> Any:
        """Recursively tokenize a nested dict/list."""
        if isinstance(obj, dict):
            result = {}
            for key, value in obj.items():
                if isinstance(value, str) and SENSITIVE_KEY_PATTERNS.search(key):
                    # Key matches sensitive pattern — tokenize value
                    token = self._next_token()
                    token_map[token] = value
                    result[key] = token
                elif isinstance(value, str):
                    # Check value for sensitive patterns
                    result[key] = self._tokenize_string(value, token_map)
                elif isinstance(value, (dict, list)):
                    result[key] = self._tokenize_recursive(value, token_map)
                else:
                    result[key] = value
            return result
        elif isinstance(obj, list):
            return [self._tokenize_recursive(item, token_map) for item in obj]
        elif isinstance(obj, str):
            return self._tokenize_string(obj, token_map)
        return obj

    def _tokenize_string(self, text: str, token_map: dict[str, str]) -> str:
        """Replace sensitive value patterns within a string."""
        result = text
        for pattern_name, pattern in VALUE_PATTERNS:
            for match in pattern.finditer(result):
                matched_value = match.group()
                if matched_value not in token_map.values():
                    token = self._next_token()
                    token_map[token] = matched_value
                    result = result.replace(matched_value, token, 1)
        return result

    def detokenize_payload(
        self, tokenized: dict, token_map: dict[str, str]
    ) -> dict:
        """Reverse tokenization for response processing."""
        return self._detokenize_recursive(tokenized, token_map)

    def _detokenize_recursive(self, obj: Any, token_map: dict[str, str]) -> Any:
        """Recursively detokenize a nested dict/list."""
        if isinstance(obj, dict):
            return {
                key: self._detokenize_recursive(value, token_map)
                for key, value in obj.items()
            }
        elif isinstance(obj, list):
            return [self._detokenize_recursive(item, token_map) for item in obj]
        elif isinstance(obj, str):
            result = obj
            for token, original in token_map.items():
                result = result.replace(token, original)
            return result
        return obj

    def validate_llm_input(self, payload: dict) -> bool:
        """
        Scan payload for raw sensitive values before LLM call.
        Returns False and logs CRITICAL if any found.
        This is INVARIANT_LLM_NO_RAW_DATA enforcement.
        """
        text = _flatten_to_text(payload)
        violations = []

        for pattern_name, pattern in VALUE_PATTERNS:
            matches = pattern.findall(text)
            if matches:
                violations.append(
                    {"type": pattern_name, "count": len(matches)}
                )

        if violations:
            logger.critical(
                "INVARIANT_LLM_NO_RAW_DATA_VIOLATION",
                extra={
                    "detail": {
                        "violations": violations,
                        "action": "llm_call_blocked",
                    }
                },
            )
            return False

        logger.debug("llm_input_validated_clean")
        return True

    def validate_llm_output(self, response: str) -> bool:
        """
        Scan LLM response for anything that looks like
        sensitive data leakage. Log WARNING if suspicious.
        """
        suspicious = []
        for pattern_name, pattern in VALUE_PATTERNS:
            matches = pattern.findall(response)
            if matches:
                suspicious.append(
                    {"type": pattern_name, "count": len(matches)}
                )

        if suspicious:
            logger.warning(
                "llm_output_suspicious_data",
                extra={
                    "detail": {
                        "suspicious": suspicious,
                        "response_length": len(response),
                    }
                },
            )
            return False

        return True


def _flatten_to_text(data: Any) -> str:
    """Flatten a dict/list to a single string for pattern scanning."""
    if isinstance(data, dict):
        parts = []
        for key, value in data.items():
            parts.append(str(key))
            parts.append(_flatten_to_text(value))
        return " ".join(parts)
    elif isinstance(data, list):
        return " ".join(_flatten_to_text(item) for item in data)
    return str(data)


# ── Backward-compat function aliases (Phase 1 used these) ────────────

_default_safety = LLMSafetyLayer()


def tokenize_for_llm(raw_text: str, field_map: dict[str, str] | None = None) -> str:
    """Replace raw field values with tokenized placeholders."""
    if not field_map:
        return raw_text
    tokenized = raw_text
    for raw_value, token in field_map.items():
        tokenized = tokenized.replace(raw_value, token)
    logger.debug(
        "llm_input_tokenized",
        extra={"detail": {"token_count": len(field_map)}},
    )
    return tokenized


def detokenize_from_llm(tokenized_text: str, field_map: dict[str, str] | None = None) -> str:
    """Reverse the tokenisation."""
    if not field_map:
        return tokenized_text
    result = tokenized_text
    for raw_value, token in field_map.items():
        result = result.replace(token, raw_value)
    return result


def contains_raw_data(text: str, sensitive_patterns: list[str] | None = None) -> bool:
    """Heuristic check for un-tokenized sensitive data."""
    if not sensitive_patterns:
        return False
    for pattern in sensitive_patterns:
        if re.search(pattern, text, re.IGNORECASE):
            logger.warning(
                "raw_data_detected_in_llm_input",
                extra={"detail": {"pattern": pattern}},
            )
            return True
    return False

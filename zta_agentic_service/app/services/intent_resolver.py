"""
Intent Resolver — the dispatcher of the ZTA Agentic Service.

Maps (persona, query, tenant_id) → best matching agent.

Scoring system:
  1. KEYWORD SCORE   (weight 0.5) — token match against per-agent keyword sets
  2. PERSONA SCORE   (weight 0.3) — 1.0 if persona allowed, EXCLUDE if not
  3. CONTEXT SCORE   (weight 0.2) — query-specific boosts

Rules-based first. LLM only activates if config.LLM_ENABLED = true
AND keyword scoring returns no_match.
"""

from __future__ import annotations

import re
import time
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.enums import PersonaType
from app.db.models import AgentDefinition
from app.schemas.intent import CandidateAgent, IntentResolutionResult
from app.services import registry_service

logger = get_logger(__name__)


# ═══════════════════════════════════════════════════════════════════════
# Keyword Map cache (DB/template-config driven)
# ═══════════════════════════════════════════════════════════════════════

KEYWORD_MAP: dict[str, list[str]] = {}


# ═══════════════════════════════════════════════════════════════════════
# Scoring constants
# ═══════════════════════════════════════════════════════════════════════

WEIGHT_KEYWORD = 0.5
WEIGHT_PERSONA = 0.3
WEIGHT_CONTEXT = 0.2

CONFIDENT_THRESHOLD = 0.3
AMBIGUOUS_THRESHOLD = 0.15


async def _get_keyword_map(
    db: AsyncSession,
    tenant_id: UUID,
    candidates: list[AgentDefinition],
) -> dict[str, list[str]]:
    """Read intent keywords from template_config and cache by tenant."""
    from app.services import cache as cache_svc

    cache_key = f"keywords:{tenant_id}"
    cached = await cache_svc.get(cache_key)
    if isinstance(cached, dict):
        normalized: dict[str, list[str]] = {}
        for key, value in cached.items():
            if isinstance(value, list):
                normalized[key] = [str(v).lower().strip() for v in value if str(v).strip()]
        if normalized:
            return normalized

    keyword_map: dict[str, list[str]] = {}
    for agent in candidates:
        template = getattr(agent, "template_config", None) or {}
        raw_keywords = template.get("intent_keywords", []) if isinstance(template, dict) else []
        if isinstance(raw_keywords, list):
            keywords = [str(k).lower().strip() for k in raw_keywords if str(k).strip()]
        else:
            keywords = []

        if not keywords:
            # Fallback from agent_id words when template is incomplete.
            keywords = [w for w in agent.agent_id.replace("_v1", "").split("_") if w]

        keyword_map[agent.agent_id] = keywords

    await cache_svc.set(cache_key, keyword_map, ttl_seconds=300)
    return keyword_map


# ═══════════════════════════════════════════════════════════════════════
# Scoring functions
# ═══════════════════════════════════════════════════════════════════════


def _compute_keyword_score(
    query: str,
    agent_id: str,
    keyword_map: dict[str, list[str]] | None = None,
) -> float:
    """
    Score = matched_keywords / total_keywords.
    Multi-word keywords matched as substrings; single-word as token match.
    """
    active_map = keyword_map if keyword_map is not None else KEYWORD_MAP
    keywords = active_map.get(agent_id, [])
    if not keywords:
        keywords = [w for w in agent_id.replace("_v1", "").split("_") if w]
        if not keywords:
            return 0.0

    query_lower = query.lower().strip()
    query_tokens = set(re.findall(r"\w+", query_lower))
    matches = 0

    for kw in keywords:
        kw_lower = kw.lower()
        if " " in kw_lower:
            # Multi-word keyword: substring match
            if kw_lower in query_lower:
                matches += 1
        else:
            # Single-word keyword: token match
            if kw_lower in query_tokens:
                matches += 1

    return matches / len(keywords) if keywords else 0.0


def _compute_persona_score(persona: PersonaType, agent: AgentDefinition) -> float:
    """
    Score = 1.0 if persona is in agent's allowed_personas.
    Score = 0.0 if not — candidate will be EXCLUDED.
    """
    template = getattr(agent, "template_config", {}) or {}
    allowed = template.get("allowed_personas") if isinstance(template, dict) else None
    if not isinstance(allowed, list):
        allowed = agent.allowed_personas or []
    # allowed_personas is stored as list of strings
    if persona.value in allowed:
        return 1.0
    return 0.0


def _compute_context_score(query: str, agent_id: str) -> float:
    """
    Boost score based on query characteristics:
      - Query length > 5 words: +0.1
      - Query contains agent_id substring: +0.3
      - Query contains question mark: +0.05
    Cap at 1.0.
    """
    score = 0.0
    words = query.split()

    if len(words) > 5:
        score += 0.1

    # Check if agent_id base (without _v1 suffix) appears in query
    agent_base = agent_id.replace("_v1", "").replace("_", " ")
    if agent_base in query.lower():
        score += 0.3

    if "?" in query:
        score += 0.05

    return min(score, 1.0)


def _score_candidate(
    query: str,
    persona: PersonaType,
    agent: AgentDefinition,
    keyword_map: dict[str, list[str]] | None = None,
) -> CandidateAgent | None:
    """
    Score a single candidate agent.
    Returns None if persona is not allowed (excluded).
    """
    persona_score = _compute_persona_score(persona, agent)
    if persona_score == 0.0:
        # CRITICAL: Exclude candidates the persona cannot access
        return None

    keyword_score = _compute_keyword_score(query, agent.agent_id, keyword_map)
    if keyword_score <= 0.0:
        # Do not let persona score alone produce false-positive matches.
        return None

    context_score = _compute_context_score(query, agent.agent_id)

    total = (
        keyword_score * WEIGHT_KEYWORD
        + persona_score * WEIGHT_PERSONA
        + context_score * WEIGHT_CONTEXT
    )

    return CandidateAgent(
        agent_id=agent.agent_id,
        score=round(min(total, 1.0), 4),
        score_breakdown={
            "keyword": round(keyword_score, 4),
            "persona": round(persona_score, 4),
            "context": round(context_score, 4),
            "weights": {
                "keyword": WEIGHT_KEYWORD,
                "persona": WEIGHT_PERSONA,
                "context": WEIGHT_CONTEXT,
            },
        },
    )


# ═══════════════════════════════════════════════════════════════════════
# Main resolve method
# ═══════════════════════════════════════════════════════════════════════


async def resolve(
    db: AsyncSession,
    tenant_id: UUID,
    persona: PersonaType,
    query: str,
) -> IntentResolutionResult:
    """
    1. Get candidates from registry_service
       (already filtered by tenant + enabled + published)
    2. Score each candidate (keyword + persona + context)
    3. Apply threshold logic (confident / ambiguous / no_match)
    4. If LLM_ENABLED and no match: try LLM fallback
    5. Return IntentResolutionResult

    Logs at every decision point. Never raises — returns no_match on error.
    """
    start_time = time.perf_counter()

    try:
        # 1. Get candidates from registry
        agents = await registry_service.get_enabled_agents_for_tenant(
            db, tenant_id, persona
        )

        logger.debug(
            "resolver_candidates_fetched",
            extra={
                "detail": {
                    "tenant_id": str(tenant_id),
                    "persona": persona.value,
                    "candidate_count": len(agents),
                }
            },
        )

        if not agents:
            duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
            logger.info(
                "resolver_no_candidates",
                extra={
                    "detail": {
                        "tenant_id": str(tenant_id),
                        "persona": persona.value,
                        "duration_ms": duration_ms,
                    }
                },
            )
            return IntentResolutionResult(
                agent_id="",
                confidence=0.0,
                resolution_method="no_match",
                candidates=[],
                metadata={"reason": "no_enabled_agents_for_tenant_persona"},
            )

        # 2. Score each candidate
        keyword_map = await _get_keyword_map(db, tenant_id, agents)
        scored: list[CandidateAgent] = []
        for agent in agents:
            candidate = _score_candidate(query, persona, agent, keyword_map)
            if candidate is not None:
                scored.append(candidate)

        # Sort by score descending
        scored.sort(key=lambda c: c.score, reverse=True)

        # Log scores
        logger.debug(
            "resolver_scores_computed",
            extra={
                "detail": {
                    "scores": [
                        {"agent_id": c.agent_id, "score": c.score}
                        for c in scored[:5]  # top 5
                    ],
                }
            },
        )

        if not scored:
            duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
            return IntentResolutionResult(
                agent_id="",
                confidence=0.0,
                resolution_method="no_match",
                candidates=[],
                metadata={"reason": "no_keyword_match_or_persona_not_allowed"},
            )

        best = scored[0]

        # 3. Apply threshold logic
        if best.score >= CONFIDENT_THRESHOLD:
            resolution_method = "keyword_match"
            selected_agent_id = best.agent_id
            confidence = best.score
        elif best.score >= AMBIGUOUS_THRESHOLD:
            resolution_method = "ambiguous"
            selected_agent_id = best.agent_id
            confidence = best.score
        else:
            resolution_method = "no_match"
            selected_agent_id = ""
            confidence = 0.0

        # 4. LLM fallback (only if enabled AND no keyword match)
        if resolution_method == "no_match":
            settings = get_settings()
            if settings.LLM_ENABLED:
                llm_result = await _try_llm_fallback(query, scored, agents)
                if llm_result is not None:
                    selected_agent_id = llm_result
                    confidence = 0.6
                    resolution_method = "llm_match"

        duration_ms = round((time.perf_counter() - start_time) * 1000, 2)

        logger.info(
            "resolver_completed",
            extra={
                "detail": {
                    "selected_agent_id": selected_agent_id or "none",
                    "confidence": confidence,
                    "resolution_method": resolution_method,
                    "candidate_count": len(scored),
                    "duration_ms": duration_ms,
                    "tenant_id": str(tenant_id),
                }
            },
        )

        return IntentResolutionResult(
            agent_id=selected_agent_id,
            confidence=round(confidence, 4),
            resolution_method=resolution_method,
            candidates=scored[:5],  # Return top 5 candidates
            metadata={
                "query_length": len(query.split()),
                "duration_ms": duration_ms,
            },
        )

    except Exception as exc:
        duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
        logger.error(
            "resolver_error",
            extra={
                "detail": {
                    "tenant_id": str(tenant_id),
                    "error": str(exc),
                    "duration_ms": duration_ms,
                }
            },
        )
        return IntentResolutionResult(
            agent_id="",
            confidence=0.0,
            resolution_method="no_match",
            candidates=[],
            metadata={"error": "resolver_internal_error"},
        )


# ═══════════════════════════════════════════════════════════════════════
# LLM Fallback
# ═══════════════════════════════════════════════════════════════════════


async def _try_llm_fallback(
    query: str,
    scored: list[CandidateAgent],
    agents: list[AgentDefinition],
) -> str | None:
    """
    LLM fallback — only called if LLM_ENABLED and keyword scoring
    returned no_match. Must complete within 3 seconds.
    Returns agent_id if valid match, None otherwise.
    """
    try:
        import asyncio

        from app.services.llm_safety import LLMSafetyLayer

        safety = LLMSafetyLayer()

        # Build agent summaries
        agent_summaries = [
            f"- {a.agent_id}: {a.description or a.agent_name}"
            for a in agents
        ]
        agent_list = "\n".join(agent_summaries)
        valid_ids = {a.agent_id for a in agents}

        # Tokenize query
        tokenized, _ = safety.tokenize_payload({"query": query})
        safe_query = tokenized.get("query", query)

        # Validate no raw data
        if not safety.validate_llm_input({"query": safe_query}):
            logger.warning("llm_fallback_blocked_raw_data")
            return None

        prompt = (
            f"Given these agents:\n{agent_list}\n\n"
            f"Which one best matches this request: {safe_query}?\n"
            f"Reply with just the agent_id or 'none'."
        )

        # Placeholder: actual LLM call would go here with 3s timeout
        # For now, return None (LLM integration in Phase 5)
        logger.debug("llm_fallback_attempted", extra={"detail": {"prompt_len": len(prompt)}})
        return None

    except Exception as exc:
        logger.warning(
            "llm_fallback_error",
            extra={"detail": {"error": str(exc)}},
        )
        return None


# ═══════════════════════════════════════════════════════════════════════
# Clarification helper
# ═══════════════════════════════════════════════════════════════════════


async def get_clarification_question(
    candidates: list[CandidateAgent],
    query: str,
) -> str:
    """
    When resolution_method = "ambiguous", return a question
    to help user clarify. Built from candidate agent names — no LLM.
    """
    if len(candidates) < 2:
        return "Could you please be more specific about what you need?"

    # Build human-readable names from agent_ids
    names = []
    for c in candidates[:3]:
        readable = c.agent_id.replace("_v1", "").replace("_", " ").title()
        names.append(readable)

    if len(names) == 2:
        return f'Did you mean "{names[0]}" or "{names[1]}"?'
    else:
        options = '", "'.join(names[:-1])
        return f'Did you mean "{options}", or "{names[-1]}"?'


# ── Backward-compat alias (Phase 1 used this signature) ──────────────

async def resolve_intent(request: "IntentRequest") -> IntentResolutionResult:  # noqa: F821
    """
    Backward-compatible wrapper. Phase 1 routes called this.
    This does NOT have a DB session — returns a placeholder.
    Use resolve() instead with a DB session.
    """
    from app.schemas.intent import IntentRequest as _IntentRequest

    return IntentResolutionResult(
        agent_id="",
        confidence=0.0,
        resolution_method="no_match",
        candidates=[],
        metadata={"note": "Use resolve() with a DB session for full resolution."},
    )

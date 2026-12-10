"""Lightweight deterministic retrieval for metric semantics and historical experiment cases."""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from open_ab_agent.schemas.semantics import DomainPack, MetricSpec, load_domain_pack


class HistoricalCase(BaseModel):
    """Stored historical experiment takeaway with optional high-sensitivity audience rule."""

    experiment_id: str
    title: str
    tags: list[str] = Field(default_factory=list)
    metrics: list[str] = Field(default_factory=list)
    audience_rule: str | None = None
    finding_summary: str


class RetrievedCase(BaseModel):
    """Ranked retrieval hit with explicit relevance score."""

    case: HistoricalCase
    score: float
    matched_signals: list[str] = Field(default_factory=list)


def retrieve_metrics(query: str, domain_pack: DomainPack | None = None) -> list[MetricSpec]:
    """Deterministically recall matching MetricSpecs from colloquial/alias query text."""
    pack = domain_pack or load_domain_pack("iaa_game")
    q_lower = query.lower()
    matched: list[MetricSpec] = []
    seen: set[str] = set()

    for spec in pack.metrics:
        candidates = [spec.metric_id, spec.display_name, *spec.aliases]
        for cand in candidates:
            c_low = cand.lower()
            if not c_low:
                continue
            # Avoid accidental short ASCII substring match (e.g. 'd1' inside 'd10')
            if c_low.isascii() and len(c_low) <= 3:
                hit = re.search(rf"(?<![a-z0-9_]){re.escape(c_low)}(?![a-z0-9_])", q_lower) is not None
            else:
                hit = c_low in q_lower
            if hit and spec.metric_id not in seen:
                matched.append(spec)
                seen.add(spec.metric_id)
                break
    return matched


def _char_bigrams(text: str) -> set[str]:
    cleaned = re.sub(r"\s+", "", text.lower())
    if len(cleaned) < 2:
        return {cleaned} if cleaned else set()
    return {cleaned[i : i + 2] for i in range(len(cleaned) - 1)}


def retrieve_historical_cases(
    canonical_query: str,
    metric_names: list[str],
    cases: list[HistoricalCase],
    top_k: int = 3,
    min_score: float = 0.25,
) -> list[RetrievedCase]:
    """Score and recall relevant historical cases; return [] when below min_score."""
    q_lower = canonical_query.lower()
    q_bigrams = _char_bigrams(canonical_query)
    metric_set = {m.lower() for m in metric_names}

    scored: list[RetrievedCase] = []
    for case in cases:
        signals: list[str] = []

        # 1. Tag / title lexical match
        tag_hits = [t for t in case.tags if t.lower() in q_lower]
        if tag_hits:
            signals.extend(f"tag:{t}" for t in tag_hits)
        tag_score = min(1.0, len(tag_hits) / max(1, min(3, len(case.tags)))) if case.tags else 0.0

        # 2. Metric overlap
        case_metrics = {m.lower() for m in case.metrics}
        shared_metrics = sorted(metric_set & case_metrics)
        if shared_metrics:
            signals.extend(f"metric:{m}" for m in shared_metrics)
        metric_score = (
            len(shared_metrics) / max(1, len(metric_set | case_metrics))
            if (metric_set and case_metrics)
            else 0.0
        )

        # 3. Title bigram Jaccard similarity
        t_bigrams = _char_bigrams(case.title)
        bigram_score = (
            len(q_bigrams & t_bigrams) / len(q_bigrams | t_bigrams)
            if (q_bigrams and t_bigrams)
            else 0.0
        )

        # Weighted score: require real topical/metric signal, never force weak matches
        total_score = 0.55 * tag_score + 0.30 * metric_score + 0.15 * bigram_score
        if total_score >= min_score and signals:
            scored.append(
                RetrievedCase(case=case, score=round(total_score, 4), matched_signals=signals)
            )

    scored.sort(key=lambda item: (-item.score, item.case.experiment_id))
    return scored[:top_k]

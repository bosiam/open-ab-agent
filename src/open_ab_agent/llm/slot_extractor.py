"""Slot extraction with standalone_query, canonical_query, zero-fabrication, and escape hatch."""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from open_ab_agent.core.retriever import retrieve_metrics
from open_ab_agent.schemas.semantics import DomainPack, load_domain_pack


class SlotExtractionResult(BaseModel):
    """Structured output contract produced by entry slot extraction."""

    standalone_query: str
    canonical_query: str
    intent_hint: str = "UNCLEAR"  # STAT_CALC | DIAGNOSE | OUT_OF_SCOPE | UNCLEAR
    metric_names: list[str] = Field(default_factory=list)
    calc_scope: list[str] | None = None
    extracted_numbers: dict[str, float | None] = Field(default_factory=dict)
    is_new_topic: bool = False
    cannot_extract_reason: str | None = None


_OOS_PATTERNS = (
    "写一份",
    "接入代码",
    "unity",
    "写代码",
    "天气",
    "翻译",
    "菜谱",
)

_NEW_TOPIC_MARKERS = (
    "换个新实验",
    "新实验",
    "另一个实验",
    "重新算一个",
    "新建",
)

_FOLLOW_UP_MARKERS = (
    "换成",
    "再算一次",
    "改成",
    "只看",
    "刚才",
    "这个实验",
)

_DIAGNOSE_MARKERS = (
    "推全",
    "诊断",
    "排查",
    "原因",
    "能不能上",
    "srm",
    "回滚",
    "分析一下",
)

_STAT_MARKERS = (
    "p值",
    "p 值",
    "置信区间",
    "ci",
    "计算",
    "算一下",
    "样本量",
    "跑几天",
    "cuped",
    "显著",
)


def _canonicalize_query(text: str, domain_pack: DomainPack) -> str:
    """Replace known colloquial metric aliases with canonical metric IDs (longest-first)."""
    replacements: list[tuple[str, str]] = []
    for spec in domain_pack.metrics:
        for alias in spec.aliases:
            if alias.lower() != spec.metric_id.lower():
                replacements.append((alias, spec.metric_id))
    replacements.sort(key=lambda pair: len(pair[0]), reverse=True)

    result = text
    for alias, metric_id in replacements:
        if alias.isascii() and len(alias) <= 3:
            pattern = re.compile(
                rf"(?<![a-z0-9_]){re.escape(alias)}(?![a-z0-9_])", flags=re.IGNORECASE
            )
        else:
            pattern = re.compile(re.escape(alias), flags=re.IGNORECASE)
        result = pattern.sub(metric_id, result)
    return result


def extract_slots_deterministic(
    user_text: str,
    prior_context: dict[str, object] | None = None,
    domain_pack: DomainPack | None = None,
) -> SlotExtractionResult:
    """Zero-LLM deterministic slot extractor guaranteeing 0% numeric fabrication."""
    pack = domain_pack or load_domain_pack("iaa_game")
    raw = user_text.strip()
    low = raw.lower()

    # 1. Explicit Out-of-Scope escape hatch
    has_ab_signal = any(
        kw in low
        for kw in ("实验", "a/b", "ab", "p值", "p 值", "置信区间", "ci", "样本量", "留存", "arpdau", "ecpm", "千展", "次留", "srm", "推全", "诊断")
    )
    if (not raw) or (any(p in low for p in _OOS_PATTERNS) and not has_ab_signal):
        return SlotExtractionResult(
            standalone_query=raw,
            canonical_query=raw,
            intent_hint="OUT_OF_SCOPE",
            is_new_topic=True,
            cannot_extract_reason="请求与 A/B 实验设计、统计计算或诊断无关，触发领域外退出通道。",
        )

    # 2. Multi-turn topic isolation & standalone_query rewriting
    recalled_specs = retrieve_metrics(raw, domain_pack=pack)
    explicit_metrics = [s.metric_id for s in recalled_specs]

    is_new_topic = True
    standalone_query = raw
    if prior_context:
        explicit_new = any(m in raw for m in _NEW_TOPIC_MARKERS)
        is_follow_up = any(m in raw for m in _FOLLOW_UP_MARKERS) and not explicit_new
        if is_follow_up:
            is_new_topic = False
            prior_exp = prior_context.get("experiment_id")
            prior_metrics = prior_context.get("metrics") or []
            prefix_parts: list[str] = []
            if prior_exp:
                prefix_parts.append(f"针对实验 {prior_exp}")
            if prior_metrics and not explicit_metrics:
                metric_str = ", ".join(str(m) for m in prior_metrics)
                prefix_parts.append(f"指标 {metric_str}")
                explicit_metrics = [str(m) for m in prior_metrics]
            if prefix_parts:
                standalone_query = f"{'，'.join(prefix_parts)}：{raw}"

    # 3. Canonicalize colloquial aliases into canonical_query
    canonical_query = _canonicalize_query(standalone_query, pack)

    # 4. Intent hint
    if any(m in low for m in _DIAGNOSE_MARKERS):
        intent_hint = "DIAGNOSE"
    elif any(m in low for m in _STAT_MARKERS) or explicit_metrics:
        intent_hint = "STAT_CALC"
    else:
        intent_hint = "UNCLEAR"

    # 5. Strictly zero-fabrication numeric slots (never invent variance or sample_size)
    extracted_numbers: dict[str, float | None] = {
        "variance": None,
        "sample_size": None,
        "confidence_level": None,
    }
    ci_match = re.search(r"(\d{2}(?:\.\d+)?)\s*%\s*(?:置信区间|ci)", low)
    if ci_match:
        extracted_numbers["confidence_level"] = float(ci_match.group(1)) / 100.0

    # 6. Explicit calc_scope only if explicitly requested
    scope: list[str] = []
    if "p值" in low or "p 值" in low:
        scope.append("p_value")
    if "置信区间" in low or re.search(r"(?<![a-z])ci(?![a-z])", low):
        scope.append("ci")
    if "srm" in low:
        scope.append("srm")

    return SlotExtractionResult(
        standalone_query=standalone_query,
        canonical_query=canonical_query,
        intent_hint=intent_hint,
        metric_names=explicit_metrics,
        calc_scope=scope if scope else None,
        extracted_numbers=extracted_numbers,
        is_new_topic=is_new_topic,
        cannot_extract_reason=None if intent_hint != "UNCLEAR" else "未能识别明确实验诉求。",
    )

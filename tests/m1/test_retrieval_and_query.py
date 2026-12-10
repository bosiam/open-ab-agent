"""M1 Red-First tests for standalone_query, canonical_query, and retrieval recall (T15 - T17)."""

from __future__ import annotations

from open_ab_agent.core.retriever import (
    HistoricalCase,
    retrieve_historical_cases,
    retrieve_metrics,
)
from open_ab_agent.llm.slot_extractor import extract_slots_deterministic


def _sample_historical_cases() -> list[HistoricalCase]:
    return [
        HistoricalCase(
            experiment_id="exp_088",
            title="插屏广告冷却时间调优（30s vs 90s）",
            tags=["插屏", "冷却", "广告变现", "arpdau", "ecpm"],
            metrics=["arpdau", "ecpm", "d1_retention"],
            audience_rule="reg_days >= 7",
            finding_summary="老客（注册>=7天）对插屏冷却加密敏感度显著高于新客且无D1留存损伤。",
        ),
        HistoricalCase(
            experiment_id="exp_105",
            title="第10关失败复活激励按钮改版",
            tags=["复活", "激励视频", "第10关", "rv_penetration"],
            metrics=["arpdau", "rv_penetration"],
            audience_rule="reached_level >= 10",
            finding_summary="仅第10关触发人群（8% DAU）效应显著，全量评估存在严重稀释。",
        ),
    ]


def test_t15_standalone_and_canonical_query_with_topic_isolation() -> None:
    """T15: Multi-turn coreference builds standalone_query; new topic does NOT inherit old context."""
    prior_ctx = {"experiment_id": "exp_101", "metrics": ["arpdau"]}

    # Follow-up turn inherits prior experiment & metric
    follow_up = extract_slots_deterministic(
        "换成 99% 置信区间再算一次", prior_context=prior_ctx
    )
    assert follow_up.is_new_topic is False
    assert "exp_101" in follow_up.standalone_query
    assert "arpdau" in follow_up.standalone_query.lower()

    # New topic must NOT inherit exp_101 or arpdau
    new_topic = extract_slots_deterministic(
        "换个新实验，帮我算一下次留的样本量", prior_context=prior_ctx
    )
    assert new_topic.is_new_topic is True
    assert "exp_101" not in new_topic.standalone_query
    assert "arpdau" not in new_topic.standalone_query.lower()
    assert "d1_retention" in new_topic.canonical_query

    # Colloquial aliases normalize into canonical_query
    alias_res = extract_slots_deterministic("看看人均广告收入和千展以及次留表现")
    assert "arpdau" in alias_res.canonical_query
    assert "ecpm" in alias_res.canonical_query
    assert "d1_retention" in alias_res.canonical_query


def test_t16_positive_metric_and_historical_audience_recall() -> None:
    """T16: Colloquial query recalls exact MetricSpecs (arpdau, ecpm) and Top-1 historical audience case."""
    query = "插屏冷却调优看人均广告收入和千展"
    recalled_metrics = retrieve_metrics(query)
    recalled_ids = {m.metric_id for m in recalled_metrics}
    assert {"arpdau", "ecpm"}.issubset(recalled_ids)

    extracted = extract_slots_deterministic(query)
    recalled_cases = retrieve_historical_cases(
        canonical_query=extracted.canonical_query,
        metric_names=extracted.metric_names,
        cases=_sample_historical_cases(),
        top_k=3,
    )
    assert len(recalled_cases) >= 1
    assert recalled_cases[0].case.experiment_id == "exp_088"
    assert recalled_cases[0].case.audience_rule == "reg_days >= 7"


def test_t17_irrelevant_query_returns_empty_recall_no_false_positive() -> None:
    """T17: Unrelated query falls below relevance threshold and returns empty list (zero false recall)."""
    query = "公会语音聊天延迟 P95 优化"
    extracted = extract_slots_deterministic(query)
    recalled_cases = retrieve_historical_cases(
        canonical_query=extracted.canonical_query,
        metric_names=extracted.metric_names,
        cases=_sample_historical_cases(),
        top_k=3,
    )
    assert recalled_cases == []

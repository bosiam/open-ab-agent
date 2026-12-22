"""Red-First regression tests for Batch 2 audit fixes (P1-8, P1-9, P1-10, P1-11, P1-12, P1-13)."""

from __future__ import annotations

from langgraph.checkpoint.memory import MemorySaver

from open_ab_agent.core.gates import evaluate_data_gate, normalize_and_derive
from open_ab_agent.graphs.root_graph import build_m1_graph
from open_ab_agent.llm.numeric_fidelity import (
    check_and_render_narrative,
    render_deterministic_template,
)
from open_ab_agent.schemas.config import GlobalThresholds
from open_ab_agent.schemas.context import (
    DesignSpec,
    ExperimentContext,
    FieldSource,
    GroupStats,
    MetricCell,
    MetricData,
    MetricType,
    RuntimeData,
    StatRequest,
)
from open_ab_agent.schemas.diagnostic import DiagnosticReport
from open_ab_agent.schemas.stat_result import StatComputationResult


def test_p1_8_numeric_firewall_handles_scientific_notation_and_blocks_lift_ci_tampering() -> None:
    """P1-8: Scientific notation passes; tampering lift or CI (while keeping P-value) is blocked."""
    stat_sci = {
        "arpdau": StatComputationResult(
            metric_name="arpdau",
            path_id="M-1",
            method_name="Welch's t-test",
            control_value=0.085,
            treatment_value=0.086,
            absolute_lift=0.001,
            relative_lift=0.011765,
            p_value=3.2e-05,
            ci_absolute=(0.0004, 0.0016),
            ci_relative=(0.0047, 0.0188),
        )
    }
    honest = check_and_render_narrative("本次 ARPDAU P值为 3.2e-05，显著。", stat_sci)
    assert honest.fallback_used is False

    stat_plain = {
        "arpdau": StatComputationResult(
            metric_name="arpdau",
            path_id="M-1",
            method_name="Welch's t-test",
            control_value=0.085,
            treatment_value=0.086,
            absolute_lift=0.001,
            relative_lift=0.011765,
            p_value=0.18,
            ci_absolute=(-0.0005, 0.0025),
            ci_relative=(-0.0059, 0.0294),
        )
    }
    # P-value is honest (0.18), but relative lift (3.5% vs 1.18%) and CI ([0.030, 0.040]) are fabricated
    tampered = check_and_render_narrative(
        "本次 ARPDAU 提升 3.5%，95% 置信区间 [0.030, 0.040]，P值 0.18。", stat_plain
    )
    assert tampered.fallback_used is True


def test_p1_9_direction_check_handles_negation_and_synonym_bypass() -> None:
    """P1-9: '不建议推全，建议回滚' is NOT falsely flagged; '可以放量' bypass IS caught."""
    stat_res = {
        "arpdau": StatComputationResult(
            metric_name="arpdau",
            path_id="M-1",
            method_name="Welch's t-test",
            control_value=0.090,
            treatment_value=0.082,
            absolute_lift=-0.008,
            relative_lift=-0.0889,
            p_value=1.5e-08,
            ci_absolute=(-0.0108, -0.0052),
            ci_relative=(-0.12, -0.058),
        )
    }
    report_rb = DiagnosticReport(
        terminal_state="F_ROLLBACK_IMMEDIATELY",
        issue_codes=["O405_PRIMARY_REGRESSION"],
        summary="核心指标显著劣化，建议立即回滚。",
    )

    honest_neg = check_and_render_narrative(
        "本次实验不建议推全，P值为 1.5e-08，建议立即回滚。",
        stat_res,
        diagnostic_report=report_rb,
    )
    assert honest_neg.fallback_used is False

    synonym_bypass = check_and_render_narrative(
        "本次实验 P值为 1.5e-08，综合评估可以放量上线。",
        stat_res,
        diagnostic_report=report_rb,
    )
    assert synonym_bypass.fallback_used is True


def test_p1_10_template_uses_dynamic_confidence_level_label() -> None:
    """P1-10: Deterministic template reflects actual confidence_level (e.g. 99%), not hardcoded 95%."""
    stat_res = {
        "arpdau": StatComputationResult(
            metric_name="arpdau",
            path_id="M-1",
            method_name="Welch's t-test",
            control_value=0.085,
            treatment_value=0.086,
            absolute_lift=0.001,
            relative_lift=0.011765,
            p_value=0.18,
            ci_absolute=(-0.0005, 0.0025),
            ci_relative=(-0.0059, 0.0294),
        )
    }
    text = render_deterministic_template(stat_res, None, confidence_level=0.99)
    assert "99%绝对CI" in text
    assert "95%绝对CI" not in text


def test_p1_11_p_to_x_marked_as_derived_approx_with_warning() -> None:
    """P1-11: p -> x derivation is marked DERIVED_APPROX (not lossless) and emits a warning."""
    ctx = ExperimentContext(
        runtime_data=RuntimeData(
            metrics={
                "d1_retention": MetricData(
                    cells={
                        "control": MetricCell(n=1_000_000, p=0.1235),
                        "treatment": MetricCell(n=1_000_000, p=0.1245),
                    }
                )
            }
        )
    )
    derived = normalize_and_derive(ctx)
    assert (
        derived.field_provenance["runtime_data.metrics.d1_retention.cells.control.x"]
        == FieldSource.DERIVED_APPROX
    )

    graph = build_m1_graph(checkpointer=MemorySaver())
    out = graph.invoke(
        {
            "thread_id": "p1-11-thread",
            "trace_id": "trace-p1-11",
            "user_text": "帮我计算 d1_retention 的 P 值",
            "clarify_turn": 0,
            "context": ctx,
            "route_trace": [],
        },
        config={"configurable": {"thread_id": "p1-11-thread"}},
    )
    warnings = out["stat_results"]["d1_retention"].warnings
    assert any("近似反推" in w or "舍入" in w for w in warnings)


def test_p1_12_calc_scope_is_honored_by_stat_compute() -> None:
    """P1-12: Explicit calc_scope=['p_value'] prunes unrequested CI from output."""
    ctx = ExperimentContext(
        stat_request=StatRequest(calc_scope=["p_value"]),
        runtime_data=RuntimeData(
            metrics={
                "arpdau": MetricData(
                    metric_type=MetricType.MEAN,
                    cells={
                        "control": MetricCell(n=1000, mean=0.085, variance=0.04),
                        "treatment": MetricCell(n=1000, mean=0.095, variance=0.04),
                    },
                )
            }
        ),
    )
    graph = build_m1_graph(checkpointer=MemorySaver())
    out = graph.invoke(
        {
            "thread_id": "p1-12-thread",
            "trace_id": "trace-p1-12",
            "user_text": "帮我算一下 ARPDAU 的 P 值",
            "clarify_turn": 0,
            "context": ctx,
            "route_trace": [],
        },
        config={"configurable": {"thread_id": "p1-12-thread"}},
    )
    res = out["stat_results"]["arpdau"]
    assert res.p_value is not None
    assert res.ci_absolute is None
    assert res.ci_relative is None


def test_p1_13_gate_populates_missing_optional_and_consumes_thresholds() -> None:
    """P1-13: Gate populates missing_optional (time_series/segments) in DIAGNOSE and uses thresholds."""
    ctx = ExperimentContext(
        design_spec=DesignSpec(
            primary_metrics=["arpdau"],
            expected_ratio={"control": 0.5, "treatment": 0.5},
        ),
        runtime_data=RuntimeData(
            groups={
                "control": GroupStats(sample_size=20),
                "treatment": GroupStats(sample_size=20),
            },
            metrics={
                "arpdau": MetricData(
                    metric_type=MetricType.MEAN,
                    cells={
                        "control": MetricCell(n=20, mean=0.085, variance=0.04),
                        "treatment": MetricCell(n=20, mean=0.095, variance=0.04),
                    },
                )
            },
        ),
    )
    gate = evaluate_data_gate(ctx, intent="DIAGNOSE", thresholds=GlobalThresholds())
    assert gate.passed is True
    opt_paths = {item.field_path for item in gate.missing_optional}
    assert "runtime_data.time_series" in opt_paths
    assert "runtime_data.segments" in opt_paths
    assert any("small_sample" in item.field_path for item in gate.missing_optional)

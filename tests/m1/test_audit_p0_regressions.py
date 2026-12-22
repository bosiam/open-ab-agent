"""Red-First regression tests for Batch 1 audit fixes (P0-1..P0-6, P1-7, P1-14)."""

from __future__ import annotations

import math

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from open_ab_agent.core.diagnostics import run_minimal_diagnostics
from open_ab_agent.core.gates import apply_context_patch, evaluate_data_gate, normalize_and_derive
from open_ab_agent.graphs.root_graph import build_m1_graph
from open_ab_agent.schemas.context import (
    DesignSpec,
    ExperimentContext,
    GroupStats,
    MetricCell,
    MetricData,
    MetricType,
    RuntimeData,
    StatRequest,
)
from open_ab_agent.stats import mean, proportion, ratio


def test_p0_1_lower_is_better_direction_respected_in_diagnostics() -> None:
    """P0-1: crash_rate drop (lower_is_better) is positive win; crash_rate rise is rollback."""
    ctx_improve = ExperimentContext(
        experiment_id="exp-crash-improve",
        design_spec=DesignSpec(primary_metrics=["crash_rate"]),
        runtime_data=RuntimeData(
            metrics={
                "crash_rate": MetricData(
                    metric_type=MetricType.PROPORTION,
                    cells={
                        "control": MetricCell(n=100_000, x=800),
                        "treatment": MetricCell(n=100_000, x=600),
                    },
                )
            }
        ),
    )
    res_improve = proportion.two_sample_proportion_test(
        100_000, 800, 100_000, 600, metric_name="crash_rate"
    )
    report_improve = run_minimal_diagnostics(ctx_improve, {"crash_rate": res_improve}, None)
    assert report_improve.terminal_state == "F_SHIP_RECOMMENDED"
    assert "O401_CLEAR_WIN" in report_improve.issue_codes

    res_regress = proportion.two_sample_proportion_test(
        100_000, 600, 100_000, 800, metric_name="crash_rate"
    )
    report_regress = run_minimal_diagnostics(ctx_improve, {"crash_rate": res_regress}, None)
    assert report_regress.terminal_state == "F_ROLLBACK_IMMEDIATELY"
    assert "O405_PRIMARY_REGRESSION" in report_regress.issue_codes


def test_p0_2_alpha_single_source_of_truth_for_99_ci() -> None:
    """P0-2: With 99% confidence_level (alpha=0.01), p~0.03 must NOT be diagnosed as significant."""
    graph = build_m1_graph(checkpointer=MemorySaver())
    # mean_c=0.100, mean_t=0.110, var=0.05, n=2000 -> SE=sqrt(0.10/2000)=0.007071, t=1.414?
    # Choose mean_t=0.1155 -> t = 0.0155 / 0.007071 = 2.192 -> two-sided p ≈ 0.0284 (0.01 < p < 0.05)
    ctx = ExperimentContext(
        experiment_id="exp-alpha-99",
        design_spec=DesignSpec(
            primary_metrics=["arpdau"],
            expected_ratio={"control": 0.5, "treatment": 0.5},
        ),
        stat_request=StatRequest(confidence_level=0.99),
        runtime_data=RuntimeData(
            groups={
                "control": GroupStats(sample_size=2000),
                "treatment": GroupStats(sample_size=2000),
            },
            metrics={
                "arpdau": MetricData(
                    metric_type=MetricType.MEAN,
                    cells={
                        "control": MetricCell(n=2000, mean=0.100, variance=0.05),
                        "treatment": MetricCell(n=2000, mean=0.1155, variance=0.05),
                    },
                )
            },
        ),
    )
    out = graph.invoke(
        {
            "thread_id": "p0-2-thread",
            "trace_id": "trace-p0-2",
            "user_text": "换成 99% 置信区间帮我诊断这个实验能不能推全",
            "clarify_turn": 0,
            "context": ctx,
            "route_trace": [],
        },
        config={"configurable": {"thread_id": "p0-2-thread"}},
    )
    stat_res = out["stat_results"]["arpdau"]
    assert 0.01 < stat_res.p_value < 0.05
    assert stat_res.ci_absolute[0] < 0 < stat_res.ci_absolute[1]
    # Single source of truth: alpha=0.01 -> NOT significant
    assert out["diagnostic_report"].terminal_state == "F_ITERATE_OR_CLOSE"


def test_p0_3_one_sided_ci_consistency_and_invalid_alternative_rejected() -> None:
    """P0-3: One-sided greater/less CI matches one-sided p-value; invalid alternative raises ValueError."""
    res_greater = mean.welch_t_test(
        n_c=1000,
        mean_c=0.10,
        var_c=0.05,
        n_t=1000,
        mean_t=0.117,
        var_t=0.05,
        alpha=0.05,
        alternative="greater",
    )
    assert res_greater.p_value < 0.05
    assert res_greater.ci_absolute[0] > 0.0
    assert math.isinf(res_greater.ci_absolute[1]) and res_greater.ci_absolute[1] > 0

    res_less = proportion.two_sample_proportion_test(
        n_c=1000, x_c=520, n_t=1000, x_t=480, alpha=0.05, alternative="less"
    )
    assert res_less.p_value < 0.05
    assert math.isinf(res_less.ci_absolute[0]) and res_less.ci_absolute[0] < 0
    assert res_less.ci_absolute[1] < 0.0

    with pytest.raises(ValueError, match="alternative"):
        mean.welch_t_test(100, 1.0, 1.0, 100, 1.1, 1.0, alternative="typo_side")
    with pytest.raises(ValueError, match="alternative"):
        proportion.two_sample_proportion_test(100, 10, 100, 15, alternative="typo_side")
    with pytest.raises(ValueError, match="alternative"):
        ratio.delta_method_ratio_test(
            100, 1.0, 0.5, 10.0, 2.0, 0.1, 100, 1.1, 0.5, 10.0, 2.0, 0.1, alternative="typo_side"
        )


def test_p0_4_quantile_metric_explicitly_rejected_at_gate() -> None:
    """P0-4: QUANTILE metric must NOT silently pass gate and vanish from stat_results."""
    ctx = ExperimentContext(
        runtime_data=RuntimeData(
            metrics={
                "ad_load_p95_ms": MetricData(
                    metric_type=MetricType.QUANTILE,
                    cells={"control": MetricCell(n=10_000), "treatment": MetricCell(n=10_000)},
                )
            }
        )
    )
    gate = evaluate_data_gate(ctx, intent="STAT_CALC")
    assert gate.passed is False
    assert gate.math_invalid is True
    assert any("quantile" in err.lower() or "分位数" in err for err in gate.math_errors)


def test_p0_5_multi_arm_blocked_unless_compare_arm_specified() -> None:
    """P0-5: >2 arms must NOT be silently truncated; require explicit compare_arm."""
    ctx_multi = ExperimentContext(
        runtime_data=RuntimeData(
            metrics={
                "arpdau": MetricData(
                    metric_type=MetricType.MEAN,
                    cells={
                        "control": MetricCell(n=1000, mean=0.085, variance=0.04),
                        "exp_a": MetricCell(n=1000, mean=0.090, variance=0.04),
                        "exp_b": MetricCell(n=1000, mean=0.095, variance=0.04),
                    },
                )
            }
        )
    )
    gate_blocked = evaluate_data_gate(ctx_multi, intent="STAT_CALC")
    assert gate_blocked.passed is False
    assert any("compare_arm" in item.field_path for item in gate_blocked.missing_required)

    # When compare_arm is explicitly set to exp_b, gate passes and computes control vs exp_b
    ctx_multi.design_spec.compare_arm = "exp_b"
    gate_ok = evaluate_data_gate(ctx_multi, intent="STAT_CALC")
    assert gate_ok.passed is True

    graph = build_m1_graph(checkpointer=MemorySaver())
    out = graph.invoke(
        {
            "thread_id": "p0-5-thread",
            "trace_id": "trace-p0-5",
            "user_text": "帮我计算 ARPDAU 的 P 值",
            "clarify_turn": 0,
            "context": ctx_multi,
            "route_trace": [],
        },
        config={"configurable": {"thread_id": "p0-5-thread"}},
    )
    assert out["stat_results"]["arpdau"].treatment_value == pytest.approx(0.095, rel=1e-9)


def test_p0_6_negative_delta_variance_raises_and_blocks() -> None:
    """P0-6: Dimension-broken cov_xy yielding negative Delta variance must raise ValueError, not clamp to 0."""
    with pytest.raises(ValueError, match="方差"):
        ratio.delta_method_ratio_test(
            n_c=1000,
            num_mean_c=1.0,
            num_var_c=0.5,
            den_mean_c=100.0,
            den_var_c=1.0,
            cov_c=100.0,
            n_t=1000,
            num_mean_t=1.0,
            num_var_t=0.5,
            den_mean_t=100.0,
            den_var_t=1.0,
            cov_t=100.0,
        )

    ctx_bad_cov = ExperimentContext(
        runtime_data=RuntimeData(
            metrics={
                "ecpm": MetricData(
                    metric_type=MetricType.RATIO,
                    cells={
                        "control": MetricCell(
                            n=1000,
                            numerator_mean=1.0,
                            numerator_var=0.5,
                            denominator_mean=100.0,
                            denominator_var=1.0,
                            cov_xy=100.0,
                        ),
                        "treatment": MetricCell(
                            n=1000,
                            numerator_mean=1.0,
                            numerator_var=0.5,
                            denominator_mean=100.0,
                            denominator_var=1.0,
                            cov_xy=100.0,
                        ),
                    },
                )
            }
        )
    )
    gate = evaluate_data_gate(ctx_bad_cov, intent="STAT_CALC")
    assert gate.passed is False
    assert gate.math_invalid is True


def test_p1_7_patch_supports_metric_type_and_rejects_unknown_paths() -> None:
    """P1-7: 4-segment metric_type patch works end-to-end; unrecognized patch path raises ValueError."""
    ctx = ExperimentContext(
        runtime_data=RuntimeData(
            metrics={
                "custom_metric": MetricData(
                    cells={
                        "control": MetricCell(n=1000, x=100),
                        "treatment": MetricCell(n=1000, x=140),
                    }
                )
            }
        )
    )
    graph = build_m1_graph(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "p1-7-thread"}}
    turn1 = graph.invoke(
        {
            "thread_id": "p1-7-thread",
            "trace_id": "trace-p1-7",
            "user_text": "帮我计算 custom_metric 的 P 值",
            "clarify_turn": 0,
            "context": ctx,
            "route_trace": [],
        },
        config=config,
    )
    assert "__interrupt__" in turn1
    missing_paths = [m["field_path"] for m in turn1["__interrupt__"][0].value["missing_required"]]
    assert "runtime_data.metrics.custom_metric.metric_type" in missing_paths

    turn2 = graph.invoke(
        Command(resume={"patch": {"runtime_data.metrics.custom_metric.metric_type": "proportion"}}),
        config=config,
    )
    assert "__interrupt__" not in turn2
    assert "custom_metric" in turn2["stat_results"]
    assert turn2["stat_results"]["custom_metric"].path_id == "P-1"

    with pytest.raises(ValueError, match="不支持的补丁路径"):
        apply_context_patch(ctx, {"nonexistent.unknown.path": 123})


def test_p1_14_srm_does_not_backfill_group_exposure_from_metric_cell() -> None:
    """P1-14: normalize_and_derive must NOT backfill groups.sample_size from metric cell.n."""
    ctx = ExperimentContext(
        design_spec=DesignSpec(expected_ratio={"control": 0.5, "treatment": 0.5}),
        runtime_data=RuntimeData(
            metrics={
                "ecpm": MetricData(
                    metric_type=MetricType.RATIO,
                    cells={
                        "control": MetricCell(
                            n=10_000,
                            numerator_mean=0.08,
                            numerator_var=0.04,
                            denominator_mean=6.0,
                            denominator_var=30.0,
                            cov_xy=0.8,
                        ),
                        "treatment": MetricCell(
                            n=10_000,
                            numerator_mean=0.09,
                            numerator_var=0.04,
                            denominator_mean=6.0,
                            denominator_var=30.0,
                            cov_xy=0.8,
                        ),
                    },
                )
            }
        ),
    )
    derived = normalize_and_derive(ctx)
    assert derived.runtime_data.groups == {}

    # In DIAGNOSE mode, missing explicit groups exposure counts must be flagged by gate
    gate = evaluate_data_gate(derived, intent="DIAGNOSE")
    assert gate.passed is False
    assert any("runtime_data.groups" in item.field_path for item in gate.missing_required)

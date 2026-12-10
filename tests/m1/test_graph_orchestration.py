"""M1 Red-First tests for LangGraph orchestration, interrupt/resume, SRM short-circuit, and invariants (T05, T06, T07, T09, T12)."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from open_ab_agent.graphs.root_graph import build_m1_graph
from open_ab_agent.schemas.context import (
    DesignSpec,
    ExperimentContext,
    GroupStats,
    MetricCell,
    MetricData,
    MetricType,
    RuntimeData,
)


def _complete_arpdau_context(
    n_c: int = 40_000,
    n_t: int = 40_000,
    mean_c: float = 0.085,
    mean_t: float = 0.092,
) -> ExperimentContext:
    return ExperimentContext(
        experiment_id="exp_iaa_001",
        design_spec=DesignSpec(
            primary_metrics=["arpdau"],
            expected_ratio={"control": 0.5, "treatment": 0.5},
        ),
        runtime_data=RuntimeData(
            groups={
                "control": GroupStats(sample_size=n_c),
                "treatment": GroupStats(sample_size=n_t),
            },
            metrics={
                "arpdau": MetricData(
                    metric_type=MetricType.MEAN,
                    cells={
                        "control": MetricCell(n=n_c, mean=mean_c, variance=0.0441),
                        "treatment": MetricCell(n=n_t, mean=mean_t, variance=0.0450),
                    },
                )
            },
        ),
    )


def test_t05_complete_data_defaults_scope_and_completes() -> None:
    """T05: Complete ARPDAU data with no explicit calc_scope runs end-to-end using default scope."""
    graph = build_m1_graph(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "t05-thread"}}

    result = graph.invoke(
        {
            "thread_id": "t05-thread",
            "trace_id": "trace-t05",
            "user_text": "帮我分析一下这个实验能不能推全",
            "clarify_turn": 0,
            "context": _complete_arpdau_context(),
            "route_trace": [],
        },
        config=config,
    )

    assert result["diagnostic_report"] is not None
    assert result["diagnostic_report"].terminal_state == "F_SHIP_RECOMMENDED"
    assert "arpdau" in result["stat_results"]
    assert result["final_narrative"] is not None and len(result["final_narrative"]) > 0
    assert "normalize_and_derive" in result["route_trace"]
    assert "data_gate" in result["route_trace"]


def test_t06_missing_cov_xy_interrupts_then_resumes_without_rerunning_entry() -> None:
    """T06: Missing cov_xy interrupts before compute; resuming with cov_xy skips entry extraction."""
    graph = build_m1_graph(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "t06-thread"}}

    ctx_missing_cov = ExperimentContext(
        experiment_id="exp_ecpm_001",
        runtime_data=RuntimeData(
            metrics={
                "ecpm": MetricData(
                    metric_type=MetricType.RATIO,
                    cells={
                        "control": MetricCell(
                            n=50_000,
                            numerator_mean=0.085,
                            numerator_var=0.044,
                            denominator_mean=6.8,
                            denominator_var=32.1,
                        ),
                        "treatment": MetricCell(
                            n=50_120,
                            numerator_mean=0.089,
                            numerator_var=0.046,
                            denominator_mean=6.9,
                            denominator_var=33.0,
                        ),
                    },
                )
            }
        ),
    )

    with patch("open_ab_agent.stats.ratio.delta_method_ratio_test") as mock_delta:
        out_turn1 = graph.invoke(
            {
                "thread_id": "t06-thread",
                "trace_id": "trace-t06",
                "user_text": "帮我计算这批广告数据的 eCPM 的 P 值和 95% 置信区间",
                "clarify_turn": 0,
                "context": ctx_missing_cov,
                "route_trace": [],
            },
            config=config,
        )
        # Must interrupt before calling stat compute
        assert mock_delta.call_count == 0
        assert "__interrupt__" in out_turn1
        payload = out_turn1["__interrupt__"][0].value
        missing_paths = [item["field_path"] for item in payload["missing_required"]]
        assert "runtime_data.metrics.ecpm.cells.control.cov_xy" in missing_paths
        assert "runtime_data.metrics.ecpm.cells.treatment.cov_xy" in missing_paths

    # Turn 2: resume with cov_xy provided
    out_turn2 = graph.invoke(
        Command(
            resume={
                "patch": {
                    "runtime_data.metrics.ecpm.cells.control.cov_xy": 0.92,
                    "runtime_data.metrics.ecpm.cells.treatment.cov_xy": 0.96,
                }
            }
        ),
        config=config,
    )

    assert "__interrupt__" not in out_turn2
    assert "ecpm" in out_turn2["stat_results"]
    assert out_turn2["stat_results"]["ecpm"].path_id == "R-1"
    # Entry extraction ran only once (in turn 1), NOT re-executed on resume
    assert out_turn2["route_trace"].count("entry_extract") == 1


def test_t07_exceeding_max_clarify_turns_aborts_safely() -> None:
    """T07: Failing to provide required data > 3 turns terminates safely with F_ABORT_INCOMPLETE_INPUT."""
    graph = build_m1_graph(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "t07-thread"}}

    empty_ctx = ExperimentContext(experiment_id="exp_empty")
    out = graph.invoke(
        {
            "thread_id": "t07-thread",
            "trace_id": "trace-t07",
            "user_text": "帮我算一下 ARPDAU 的 P 值",
            "clarify_turn": 0,
            "context": empty_ctx,
            "route_trace": [],
        },
        config=config,
    )
    assert "__interrupt__" in out

    # Resume 3 times with empty patch -> should hit max_clarify_turns=3 and abort safely
    for _ in range(3):
        if "__interrupt__" not in out:
            break
        out = graph.invoke(Command(resume={"patch": {}}), config=config)

    assert "__interrupt__" not in out
    assert out["terminal_state"] == "F_ABORT_INCOMPLETE_INPUT"


def test_t09_severe_srm_short_circuits_diagnosis() -> None:
    """T09: Severe SRM (p < 0.001) short-circuits diagnosis to F_INVALID_FIX_REQUIRED."""
    graph = build_m1_graph(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "t09-thread"}}

    ctx_srm = _complete_arpdau_context(n_c=50_000, n_t=48_200, mean_c=0.085, mean_t=0.095)
    result = graph.invoke(
        {
            "thread_id": "t09-thread",
            "trace_id": "trace-t09",
            "user_text": "帮我诊断这个实验能不能推全",
            "clarify_turn": 0,
            "context": ctx_srm,
            "route_trace": [],
        },
        config=config,
    )

    assert result["diagnostic_report"] is not None
    assert result["diagnostic_report"].terminal_state == "F_INVALID_FIX_REQUIRED"
    assert "E101_SRM_DETECTED" in result["diagnostic_report"].issue_codes


def test_t12_determinism_idempotency_and_ab_symmetry() -> None:
    """T12: 10 repeated runs are bit-level identical; swapping A/B negates lift and preserves two-sided p."""
    ctx = _complete_arpdau_context()
    outputs = []
    for i in range(10):
        graph = build_m1_graph(checkpointer=MemorySaver())
        res = graph.invoke(
            {
                "thread_id": f"t12-run-{i}",
                "trace_id": "trace-t12",
                "user_text": "帮我诊断这个实验能不能推全",
                "clarify_turn": 0,
                "context": ctx.model_copy(deep=True),
                "route_trace": [],
            },
            config={"configurable": {"thread_id": f"t12-run-{i}"}},
        )
        outputs.append(
            (
                res["diagnostic_report"].terminal_state,
                res["stat_results"]["arpdau"].p_value,
                res["stat_results"]["arpdau"].absolute_lift,
                tuple(res["route_trace"]),
            )
        )
    assert len(set(outputs)) == 1

    # Symmetry check: swap control and treatment
    ctx_swapped = _complete_arpdau_context(mean_c=0.092, mean_t=0.085)
    ctx_swapped.runtime_data.metrics["arpdau"].cells["control"].variance = 0.0450
    ctx_swapped.runtime_data.metrics["arpdau"].cells["treatment"].variance = 0.0441

    graph_s = build_m1_graph(checkpointer=MemorySaver())
    res_s = graph_s.invoke(
        {
            "thread_id": "t12-swap",
            "trace_id": "trace-t12-swap",
            "user_text": "帮我计算 ARPDAU 的 P 值",
            "clarify_turn": 0,
            "context": ctx_swapped,
            "route_trace": [],
        },
        config={"configurable": {"thread_id": "t12-swap"}},
    )
    orig_p = outputs[0][1]
    orig_lift = outputs[0][2]
    assert res_s["stat_results"]["arpdau"].p_value == pytest.approx(orig_p, abs=1e-12)
    assert res_s["stat_results"]["arpdau"].absolute_lift == pytest.approx(-orig_lift, abs=1e-12)

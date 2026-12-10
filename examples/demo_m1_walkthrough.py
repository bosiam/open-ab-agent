"""One-command offline deterministic walkthrough of open-ab-agent M1 vertical slice.

Uses structured ExperimentContext inputs to verify the deterministic core locally
(free-text slot extraction and report narration in production use an OpenAI-compatible LLM):
1. Ratio metric (eCPM) missing cov_xy -> Mandatory Data Gate interrupt -> resume without re-running entry -> Delta Method.
2. Severe Sample Ratio Mismatch (SRM) -> automatic short-circuit to F_INVALID_FIX_REQUIRED.
3. Simulated LLM narrative tampering with P-value -> NumericFidelityChecker blocks & falls back to Jinja2 template.
"""

from __future__ import annotations

from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.types import Command

from open_ab_agent.graphs.root_graph import build_m1_graph
from open_ab_agent.llm.numeric_fidelity import check_and_render_narrative
from open_ab_agent.schemas.context import (
    DesignSpec,
    ExperimentContext,
    GroupStats,
    MetricCell,
    MetricData,
    MetricType,
    RuntimeData,
)


def _clean_memory_saver() -> MemorySaver:
    serde = JsonPlusSerializer(
        allowed_msgpack_modules=[
            ("open_ab_agent.schemas.context", "DataGranularity"),
            ("open_ab_agent.schemas.context", "MetricType"),
            ("open_ab_agent.schemas.context", "FieldSource"),
            ("open_ab_agent.schemas.context", "ExperimentContext"),
            ("open_ab_agent.schemas.context", "DesignSpec"),
            ("open_ab_agent.schemas.context", "StatRequest"),
            ("open_ab_agent.schemas.context", "RuntimeData"),
            ("open_ab_agent.schemas.context", "GroupStats"),
            ("open_ab_agent.schemas.context", "MetricData"),
            ("open_ab_agent.schemas.context", "MetricCell"),
            ("open_ab_agent.schemas.feedback", "MissingFieldItem"),
            ("open_ab_agent.schemas.feedback", "MissingDataFeedback"),
            ("open_ab_agent.schemas.stat_result", "StatComputationResult"),
            ("open_ab_agent.schemas.stat_result", "SRMResult"),
            ("open_ab_agent.schemas.diagnostic", "ActionProposal"),
            ("open_ab_agent.schemas.diagnostic", "DiagnosticReport"),
        ]
    )
    return MemorySaver(serde=serde)


def demo_1_data_gate_and_resume() -> None:
    print("=" * 72)
    print("场景 1：比率指标 eCPM 缺协方差 -> 强制门禁挂起 -> 补数恢复 -> Delta Method")
    print("=" * 72)

    graph = build_m1_graph(checkpointer=_clean_memory_saver())
    config = {"configurable": {"thread_id": "demo-ecpm"}}
    ctx = ExperimentContext(
        experiment_id="exp_iaa_ecpm_demo",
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

    turn1 = graph.invoke(
        {
            "thread_id": "demo-ecpm",
            "trace_id": "trace-demo-1",
            "user_text": "帮我计算这批广告数据的千展（eCPM）的 P 值和 95% 置信区间",
            "clarify_turn": 0,
            "context": ctx,
            "route_trace": [],
        },
        config=config,
    )
    interrupt_payload = turn1["__interrupt__"][0].value
    missing = [item["field_path"] for item in interrupt_payload["missing_required"]]
    print(f"[轮次 1] 门禁拦截挂起，缺失字段: {missing}")

    turn2 = graph.invoke(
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
    res = turn2["stat_results"]["ecpm"]
    print(f"[轮次 2] 补数恢复轨迹: {' -> '.join(turn2['route_trace'])}")
    print(f"         入口抽取执行次数: {turn2['route_trace'].count('entry_extract')} (恢复不重跑)")
    print(
        f"         计算结果: path={res.path_id}, abs_lift={res.absolute_lift:.6f}, "
        f"rel_lift={res.relative_lift:.4%}, p={res.p_value:.6g}"
    )


def demo_2_srm_short_circuit() -> None:
    print("\n" + "=" * 72)
    print("场景 2：严重分流比例不匹配（SRM）-> 自动短路拦截错误推全")
    print("=" * 72)

    graph = build_m1_graph(checkpointer=_clean_memory_saver())
    ctx = ExperimentContext(
        experiment_id="exp_iaa_srm_demo",
        design_spec=DesignSpec(
            primary_metrics=["arpdau"],
            expected_ratio={"control": 0.5, "treatment": 0.5},
        ),
        runtime_data=RuntimeData(
            groups={
                "control": GroupStats(sample_size=50_000),
                "treatment": GroupStats(sample_size=48_200),
            },
            metrics={
                "arpdau": MetricData(
                    metric_type=MetricType.MEAN,
                    cells={
                        "control": MetricCell(n=50_000, mean=0.085, std=0.21),
                        "treatment": MetricCell(n=48_200, mean=0.095, std=0.21),
                    },
                )
            },
        ),
    )

    out = graph.invoke(
        {
            "thread_id": "demo-srm",
            "trace_id": "trace-demo-2",
            "user_text": "帮我诊断这个插屏实验能不能推全",
            "clarify_turn": 0,
            "context": ctx,
            "route_trace": [],
        },
        config={"configurable": {"thread_id": "demo-srm"}},
    )
    report = out["diagnostic_report"]
    print(f"终态结论: {report.terminal_state} | 命中问题码: {report.issue_codes}")
    print(f"结论摘要: {report.summary}")


def demo_3_numeric_fidelity_firewall() -> None:
    print("\n" + "=" * 72)
    print("场景 3：模拟出口 LLM 篡改 P 值与结论方向 -> 防火墙拦截并回退纯模板")
    print("=" * 72)

    graph = build_m1_graph(checkpointer=_clean_memory_saver())
    ctx = ExperimentContext(
        experiment_id="exp_iaa_regression_demo",
        design_spec=DesignSpec(
            primary_metrics=["arpdau"],
            expected_ratio={"control": 0.5, "treatment": 0.5},
        ),
        runtime_data=RuntimeData(
            groups={
                "control": GroupStats(sample_size=40_000),
                "treatment": GroupStats(sample_size=40_000),
            },
            metrics={
                "arpdau": MetricData(
                    metric_type=MetricType.MEAN,
                    cells={
                        "control": MetricCell(n=40_000, mean=0.090, std=0.20),
                        "treatment": MetricCell(n=40_000, mean=0.082, std=0.20),
                    },
                )
            },
        ),
    )
    out = graph.invoke(
        {
            "thread_id": "demo-firewall",
            "trace_id": "trace-demo-3",
            "user_text": "帮我诊断这个实验能不能推全",
            "clarify_turn": 0,
            "context": ctx,
            "route_trace": [],
        },
        config={"configurable": {"thread_id": "demo-firewall"}},
    )
    tampered_llm_text = "本次实验 ARPDAU 的 P 值为 0.4200，无显著差异，综合建议推全上线。"
    checked = check_and_render_narrative(
        llm_text=tampered_llm_text,
        stat_results=out["stat_results"],
        diagnostic_report=out["diagnostic_report"],
    )
    print(f"模拟篡改文本: {tampered_llm_text}")
    print(f"防火墙拦截状态: fallback_used={checked.fallback_used} | 检出违规: {checked.violations}")
    print("回退确定性模板输出:")
    print(checked.narrative)


if __name__ == "__main__":
    demo_1_data_gate_and_resume()
    demo_2_srm_short_circuit()
    demo_3_numeric_fidelity_firewall()

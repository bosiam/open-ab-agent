"""审计探针：复现 docs/design/code-audit-2026-12-11.md 中列出的 P0/P1 缺陷。

只读脚本，不修改仓库状态。运行方式：

    cd ~/bigdata-agent/open-ab-agent
    PYTHONPATH=src .venv-wsl/bin/python scripts/audit_findings_probe.py

每条输出以 [编号] 打头，与审计报告条目一一对应。
"""

from __future__ import annotations

from open_ab_agent.core.diagnostics import run_minimal_diagnostics
from open_ab_agent.core.gates import apply_context_patch, evaluate_data_gate, normalize_and_derive
from open_ab_agent.llm.numeric_fidelity import (
    check_and_render_narrative,
    render_deterministic_template,
)
from open_ab_agent.schemas.context import (
    DesignSpec,
    ExperimentContext,
    MetricCell,
    MetricData,
    MetricType,
    RuntimeData,
)
from open_ab_agent.schemas.stat_result import StatComputationResult
from open_ab_agent.stats import mean, proportion, ratio


def probe_direction() -> None:
    """P0-1: lower_is_better 指标显著改善被判为回滚，direction 字段从未被读取。"""
    print("=" * 78)
    print("[P0-1] direction 语义缺失：crash_rate 下降 25% 被判 F_ROLLBACK_IMMEDIATELY")
    ctx = ExperimentContext(
        experiment_id="exp-crash",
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
    res = proportion.two_sample_proportion_test(100_000, 800, 100_000, 600, metric_name="crash_rate")
    report = run_minimal_diagnostics(ctx, {"crash_rate": res}, None)
    print(f"  对照=0.008 实验=0.006, p={res.p_value:.3e}, lift={res.absolute_lift:+.5f}")
    print(f"  实际终态 = {report.terminal_state}（崩溃率下降 25%，应为正向）")


def probe_alpha_split() -> None:
    """P0-2: 统计用 1-confidence_level，诊断用 design_spec.alpha，两个真源。"""
    print("=" * 78)
    print("[P0-2] alpha 双轨")
    print("  graphs/root_graph.py:159  alpha = 1 - stat_request.confidence_level")
    print("  core/diagnostics.py:46    alpha = design_spec.alpha or 0.05")
    print("  -> 99% 置信请求下，CI 用 0.01、显著性判定用 0.05，可能出现 CI 跨 0 却判显著")


def probe_one_sided_ci() -> None:
    """P0-3: 单侧 p 值 + 双侧 CI 临界值，口径冲突。"""
    print("=" * 78)
    print("[P0-3] 单侧检验的 p 与 CI 口径不一致")
    for n in (1000, 2000):
        res = mean.welch_t_test(
            n_c=n,
            mean_c=0.10,
            var_c=0.05,
            n_t=n,
            mean_t=0.117,
            var_t=0.05,
            alpha=0.05,
            alternative="greater",
        )
        lo, hi = res.ci_absolute
        print(
            f"  n={n:>5} 单侧p={res.p_value:.4f} CI=[{lo:.5f}, {hi:.5f}] CI含0={lo <= 0 <= hi}"
        )
    print("  -> n=1000: p<0.05 判显著，但同一结果的 95% CI 包含 0")


def probe_quantile() -> None:
    """P0-4: QUANTILE 门禁放行、计算无分支、静默丢失。"""
    print("=" * 78)
    print("[P0-4] quantile 指标静默丢失")
    ctx = ExperimentContext(
        runtime_data=RuntimeData(
            metrics={
                "session_duration_p90": MetricData(
                    metric_type=MetricType.QUANTILE,
                    cells={"control": MetricCell(n=10_000), "treatment": MetricCell(n=10_000)},
                )
            }
        )
    )
    gate = evaluate_data_gate(ctx)
    print(f"  门禁 passed={gate.passed}, missing_required={len(gate.missing_required)}（仅凭 n 即放行）")
    print("  stat_compute_node 无 QUANTILE 分支 -> stat_results 中不会出现该指标，且无任何提示")


def probe_multi_arm() -> None:
    """P0-5: 多臂静默截断。"""
    print("=" * 78)
    print("[P0-5] 多臂实验静默截断")
    from open_ab_agent.graphs.root_graph import _pick_two_arms

    cells = {"control": MetricCell(), "exp_a": MetricCell(), "exp_b": MetricCell()}
    ctrl, treat = _pick_two_arms(cells)
    print(f"  三臂 {list(cells)} -> 只比较 {ctrl} vs {treat}，exp_b 被丢弃且无告警")


def probe_negative_variance() -> None:
    """P0-6: 负方差被 max(var, 0) 抹平。"""
    print("=" * 78)
    print("[P0-6] 负方差被静默修正为 0")
    res = ratio.delta_method_ratio_test(
        n_c=1000,
        num_mean_c=1.0,
        num_var_c=0.5,
        den_mean_c=100.0,
        den_var_c=1.0,
        cov_c=100.0,  # 量纲错误：远超合理范围，使 Delta 方差项为负
        n_t=1000,
        num_mean_t=1.0,
        num_var_t=0.5,
        den_mean_t=100.0,
        den_var_t=1.0,
        cov_t=100.0,
    )
    print(f"  cov_xy 量纲错误 -> p={res.p_value}, CI={res.ci_absolute}")
    print("  -> 输出“完全无差异”，而非报错")


def probe_patch_gap() -> None:
    """P1-7: 4 段 patch 路径被静默丢弃，补数流程走死。"""
    print("=" * 78)
    print("[P1-7] resume patch 无法补齐 metric_type")
    ctx = ExperimentContext(
        runtime_data=RuntimeData(
            metrics={
                "custom_metric": MetricData(
                    cells={"control": MetricCell(n=100), "treatment": MetricCell(n=100)}
                )
            }
        )
    )
    gate = evaluate_data_gate(ctx)
    print(f"  门禁要求: {[m.field_path for m in gate.missing_required]}")
    patched = apply_context_patch(
        ctx, {"runtime_data.metrics.custom_metric.metric_type": "proportion"}
    )
    print(f"  打补丁后 metric_type = {patched.runtime_data.metrics['custom_metric'].metric_type}")
    gate2 = evaluate_data_gate(patched)
    print(f"  再次门禁仍缺: {[m.field_path for m in gate2.missing_required]} -> 三轮后 F_ABORT")


def probe_numeric_firewall() -> None:
    """P1-8: 只校验 P 值与方向；科学计数法误判。"""
    print("=" * 78)
    print("[P1-8] 数值防火墙覆盖不足 + 科学计数法误判")
    stat_res = {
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
    honest = check_and_render_narrative("本次 ARPDAU P值为 3.2e-05，显著。", stat_res)
    print(f"  诚实文本（科学计数法） -> fallback_used={honest.fallback_used} {honest.violations}")

    stat_res_plain = {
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
    tampered = check_and_render_narrative(
        "本次 ARPDAU 提升 3.5%，95% 置信区间 [0.030, 0.040]，P值 0.18。", stat_res_plain
    )
    print(f"  篡改提升率与 CI（真值 1.18%、CI 跨 0） -> fallback_used={tampered.fallback_used}")


def probe_template_ci_label() -> None:
    """P1-10: 模板硬编码 95%。"""
    print("=" * 78)
    print("[P1-10] 模板硬编码 95% 置信区间标签")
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
    line = render_deterministic_template(stat_res, None).splitlines()[-1]
    print(f"  {line}")
    print("  -> confidence_level=0.99 时标签仍为“95%”")


def probe_p_to_x() -> None:
    """P1-11: p -> x 反推非无损。"""
    print("=" * 78)
    print("[P1-11] p -> x 反推精度损失")
    n = 1_000_000
    true_x = 123_451
    p_reported = round(true_x / n, 4)
    cell = MetricCell(n=n, p=p_reported)
    derived = normalize_and_derive(
        ExperimentContext(
            runtime_data=RuntimeData(
                metrics={"d1_retention": MetricData(cells={"control": cell})}
            )
        )
    )
    x_derived = derived.runtime_data.metrics["d1_retention"].cells["control"].x
    print(f"  真实 x={true_x}, 平台回传 p={p_reported} -> 派生 x={x_derived}（偏差 {x_derived - true_x}）")


def main() -> None:
    probe_direction()
    probe_alpha_split()
    probe_one_sided_ci()
    probe_quantile()
    probe_multi_arm()
    probe_negative_variance()
    probe_patch_gap()
    probe_numeric_firewall()
    probe_template_ci_label()
    probe_p_to_x()
    print("=" * 78)
    print("全部探针执行完毕。逐条解读见 docs/design/code-audit-2026-12-11.md")


if __name__ == "__main__":
    main()
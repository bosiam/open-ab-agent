"""Minimal deterministic layered diagnostics engine for M1 vertical slice."""

from __future__ import annotations

import hashlib

from open_ab_agent.schemas.config import GlobalThresholds
from open_ab_agent.schemas.context import ExperimentContext
from open_ab_agent.schemas.diagnostic import ActionProposal, DiagnosticReport
from open_ab_agent.schemas.stat_result import SRMResult, StatComputationResult


def run_minimal_diagnostics(
    ctx: ExperimentContext,
    stat_results: dict[str, StatComputationResult],
    srm_result: SRMResult | None,
    thresholds: GlobalThresholds | None = None,
) -> DiagnosticReport:
    """Evaluate SRM short-circuit and primary metric significance into a unique terminal state."""
    cfg = thresholds or GlobalThresholds()
    issue_codes: list[str] = []

    # 1. Severe SRM short-circuit
    if srm_result is not None and srm_result.is_srm:
        issue_codes.append("E101_SRM_DETECTED")
        return DiagnosticReport(
            terminal_state="F_INVALID_FIX_REQUIRED",
            issue_codes=issue_codes,
            summary=(
                f"检测到严重分流比例不匹配（SRM，p={srm_result.p_value:.6g} < {cfg.srm_alpha}），"
                "实验结果不可信，已短路拦截，请优先排查分流配置或埋点丢失。"
            ),
            reliability="COMPROMISED",
        )

    # 2. Primary metric evaluation
    primary_names = ctx.design_spec.primary_metrics or list(stat_results.keys())
    primary_results = [stat_results[m] for m in primary_names if m in stat_results]
    if not primary_results:
        return DiagnosticReport(
            terminal_state="F_INVALID_FIX_REQUIRED",
            issue_codes=["E002_MISSING_KEY_FIELDS"],
            summary="缺少可评估的核心指标统计结果。",
        )

    alpha = ctx.design_spec.alpha or cfg.default_alpha
    any_sig_neg = any(r.p_value < alpha and r.absolute_lift < 0 for r in primary_results)
    any_sig_pos = any(r.p_value < alpha and r.absolute_lift > 0 for r in primary_results)
    exp_id = ctx.experiment_id or "unknown_exp"
    idem_seed = f"{exp_id}:{','.join(sorted(primary_names))}"
    idem_key = hashlib.sha256(idem_seed.encode("utf-8")).hexdigest()[:16]

    if any_sig_neg:
        issue_codes.append("O405_PRIMARY_REGRESSION")
        return DiagnosticReport(
            terminal_state="F_ROLLBACK_IMMEDIATELY",
            issue_codes=issue_codes,
            summary="核心指标出现统计显著负向退化，建议立即终止或回滚实验。",
            action_proposal=ActionProposal(
                action_type="PAUSE_OR_ROLLBACK",
                experiment_id=ctx.experiment_id,
                risk_level="HIGH",
                requires_human_confirm=True,
                idempotency_key=f"rb-{idem_key}",
                rationale_summary="核心指标显著劣化，触发回滚提案（需人工确认）",
            ),
        )

    if any_sig_pos:
        issue_codes.append("O401_CLEAR_WIN")
        return DiagnosticReport(
            terminal_state="F_SHIP_RECOMMENDED",
            issue_codes=issue_codes,
            summary="分流均匀性正常且核心指标显著正向提升，建议推全上线。",
            action_proposal=ActionProposal(
                action_type="SHIP_OR_RAMP_TRAFFIC",
                experiment_id=ctx.experiment_id,
                risk_level="HIGH",
                requires_human_confirm=True,
                idempotency_key=f"ship-{idem_key}",
                rationale_summary="核心指标显著正向且无分流异常，生成推全提案（需人工确认）",
            ),
        )

    issue_codes.append("O403_NO_EFFECT")
    return DiagnosticReport(
        terminal_state="F_ITERATE_OR_CLOSE",
        issue_codes=issue_codes,
        summary="核心指标未见统计显著差异，建议关闭实验并迭代方案。",
    )

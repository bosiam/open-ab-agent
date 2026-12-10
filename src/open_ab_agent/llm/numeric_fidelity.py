"""Numeric fidelity & decision-direction firewall with deterministic Jinja2 fallback."""

from __future__ import annotations

import re

from jinja2 import Template
from pydantic import BaseModel

from open_ab_agent.schemas.diagnostic import DiagnosticReport
from open_ab_agent.schemas.stat_result import StatComputationResult


class NarrativeCheckResult(BaseModel):
    narrative: str
    fallback_used: bool
    violations: list[str] = []


_TERMINAL_ZH_MAP = {
    "F_SHIP_RECOMMENDED": "建议推全上线",
    "F_ROLLBACK_IMMEDIATELY": "建议立即终止/回滚",
    "F_INVALID_FIX_REQUIRED": "实验无效需修复，禁止采信决策",
    "F_ITERATE_OR_CLOSE": "无显著收益，建议关闭并迭代",
    "F_ABORT_INCOMPLETE_INPUT": "连续缺数超限，已安全终止",
    "F_CALC_INVALID": "输入数据违背数学前提，拒绝计算",
}

_DETERMINISTIC_TEMPLATE = Template(
    """{% if diagnostic_report %}【诊断结论】{{ terminal_zh }}（{{ diagnostic_report.terminal_state }}）
{{ diagnostic_report.summary }}
{% if diagnostic_report.issue_codes %}命中规则：{{ diagnostic_report.issue_codes | join(", ") }}
{% endif %}{% else %}【统计计算结果】
{% endif %}{% for name, res in stat_results.items() %}- 指标 {{ name }}（{{ res.method_name }}，路径 {{ res.path_id }}）：对照={{ "%.6g"|format(res.control_value) }}，实验={{ "%.6g"|format(res.treatment_value) }}，绝对提升={{ "%.6g"|format(res.absolute_lift) }}，P值={{ "%.6g"|format(res.p_value) }}，95%绝对CI=[{{ "%.6g"|format(res.ci_absolute[0]) }}, {{ "%.6g"|format(res.ci_absolute[1]) }}]
{% endfor %}"""
)


def render_deterministic_template(
    stat_results: dict[str, StatComputationResult],
    diagnostic_report: DiagnosticReport | None,
) -> str:
    """Render a 100% deterministic Jinja2 summary directly from structured FSM outputs."""
    terminal_zh = (
        _TERMINAL_ZH_MAP.get(diagnostic_report.terminal_state, diagnostic_report.terminal_state)
        if diagnostic_report
        else ""
    )
    return _DETERMINISTIC_TEMPLATE.render(
        stat_results=stat_results,
        diagnostic_report=diagnostic_report,
        terminal_zh=terminal_zh,
    ).strip()


def check_and_render_narrative(
    llm_text: str | None,
    stat_results: dict[str, StatComputationResult],
    diagnostic_report: DiagnosticReport | None = None,
    tol: float = 1e-3,
) -> NarrativeCheckResult:
    """Verify LLM narrative numeric fidelity and decision direction; fallback to Jinja2 on mismatch."""
    deterministic_text = render_deterministic_template(stat_results, diagnostic_report)
    if llm_text is None or not llm_text.strip():
        return NarrativeCheckResult(narrative=deterministic_text, fallback_used=False)

    violations: list[str] = []

    # 1. Check P-value numeric fidelity mentioned in LLM text
    expected_pvals = [res.p_value for res in stat_results.values()]
    p_matches = re.findall(r"(?:p\s*值|p)\s*(?:为|=|约|≈|:)?\s*([0-9]+(?:\.[0-9]+)?)", llm_text, flags=re.IGNORECASE)
    for raw_p in p_matches:
        try:
            mentioned_p = float(raw_p)
        except ValueError:
            continue
        if expected_pvals and not any(abs(mentioned_p - ep) <= tol for ep in expected_pvals):
            violations.append(f"P值篡改: 文本={mentioned_p}, 实际={expected_pvals}")

    # 2. Check terminal decision direction consistency
    if diagnostic_report is not None:
        state = diagnostic_report.terminal_state
        if state in {"F_ROLLBACK_IMMEDIATELY", "F_INVALID_FIX_REQUIRED", "F_ITERATE_OR_CLOSE"} and any(
            bad in llm_text for bad in ("建议推全", "可以推全", "推全上线")
        ):
            violations.append(f"结论方向反转: 实际={state} 但文本包含推全建议")
        elif state == "F_SHIP_RECOMMENDED" and any(
            bad in llm_text for bad in ("建议回滚", "立即回滚", "建议终止")
        ):
            violations.append(f"结论方向反转: 实际={state} 但文本包含回滚建议")

    if violations:
        return NarrativeCheckResult(
            narrative=deterministic_text,
            fallback_used=True,
            violations=violations,
        )

    return NarrativeCheckResult(narrative=llm_text, fallback_used=False)

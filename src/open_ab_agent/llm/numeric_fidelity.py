"""Numeric fidelity & decision-direction firewall with deterministic Jinja2 fallback."""

from __future__ import annotations

import math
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
    "F_STAT_RESULT": "统计学计算完成",
}

_REQUIRED_PHRASES: dict[str, tuple[str, ...]] = {
    "F_ROLLBACK_IMMEDIATELY": ("回滚", "终止"),
    "F_INVALID_FIX_REQUIRED": ("无效", "修复", "不可信", "拦截"),
    "F_SHIP_RECOMMENDED": ("推全", "上线", "放量"),
    "F_ITERATE_OR_CLOSE": ("关闭", "迭代", "无显著"),
}

_UNNEGATED_SHIP_RE = re.compile(r"(?<![不勿别未])(?<!暂缓)(?:建议推全|可以推全|推全上线|可以放量|可全量)")
_UNNEGATED_ROLLBACK_RE = re.compile(r"(?<![不勿别未])(?:建议回滚|立即回滚|建议终止|立即终止)")

# Matches signed numbers including scientific notation and optional trailing '%'
# Excludes digits embedded directly inside ASCII identifiers like D1, P95, M-1, R-1
_NUM_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)(%?)(?![A-Za-z0-9_])"
)

_DETERMINISTIC_TEMPLATE = Template(
    """{% if diagnostic_report %}【诊断结论】{{ terminal_zh }}（{{ diagnostic_report.terminal_state }}）
{{ diagnostic_report.summary }}
{% if diagnostic_report.issue_codes %}命中规则：{{ diagnostic_report.issue_codes | join(", ") }}
{% endif %}{% else %}【统计计算结果】
{% endif %}{% for name, res in stat_results.items() %}- 指标 {{ name }}（{{ res.method_name }}，路径 {{ res.path_id }}）：对照={{ "%.6g"|format(res.control_value) }}，实验={{ "%.6g"|format(res.treatment_value) }}，绝对提升={{ "%.6g"|format(res.absolute_lift) }}，P值={{ "%.6g"|format(res.p_value) }}{% if res.ci_absolute is not none %}，{{ ci_pct }}%绝对CI=[{{ "%.6g"|format(res.ci_absolute[0]) }}, {{ "%.6g"|format(res.ci_absolute[1]) }}]{% endif %}{% if res.warnings %}（提示：{{ res.warnings | join("；") }}）{% endif %}
{% endfor %}"""
)


def render_deterministic_template(
    stat_results: dict[str, StatComputationResult],
    diagnostic_report: DiagnosticReport | None,
    confidence_level: float = 0.95,
) -> str:
    """Render a 100% deterministic Jinja2 summary directly from structured FSM outputs."""
    terminal_zh = (
        _TERMINAL_ZH_MAP.get(diagnostic_report.terminal_state, diagnostic_report.terminal_state)
        if diagnostic_report
        else ""
    )
    ci_pct = f"{confidence_level * 100:g}"
    return _DETERMINISTIC_TEMPLATE.render(
        stat_results=stat_results,
        diagnostic_report=diagnostic_report,
        terminal_zh=terminal_zh,
        ci_pct=ci_pct,
    ).strip()


def _build_numeric_whitelist(
    stat_results: dict[str, StatComputationResult], confidence_level: float
) -> tuple[list[float], list[float]]:
    """Collect valid raw numbers and percentage numbers directly from FSM results."""
    raw_vals: list[float] = [0.0, confidence_level, round(1.0 - confidence_level, 12)]
    pct_vals: list[float] = [confidence_level * 100.0, (1.0 - confidence_level) * 100.0]

    for res in stat_results.values():
        for v in (
            res.control_value,
            res.treatment_value,
            res.absolute_lift,
            res.relative_lift,
            res.statistic,
            res.degrees_of_freedom,
            res.p_value,
        ):
            if v is not None and math.isfinite(v):
                raw_vals.append(v)
                pct_vals.append(v * 100.0)
        if res.ci_absolute is not None:
            for bound in res.ci_absolute:
                if math.isfinite(bound):
                    raw_vals.append(bound)
                    pct_vals.append(bound * 100.0)
        if res.ci_relative is not None:
            for bound in res.ci_relative:
                if math.isfinite(bound):
                    raw_vals.append(bound)
                    pct_vals.append(bound * 100.0)

    return raw_vals, pct_vals


def _matches_whitelist(val: float, candidates: list[float], tol: float) -> bool:
    for cand in candidates:
        allowed = max(tol, abs(cand) * 0.02)
        if abs(val - cand) <= allowed:
            return True
    return False


def check_and_render_narrative(
    llm_text: str | None,
    stat_results: dict[str, StatComputationResult],
    diagnostic_report: DiagnosticReport | None = None,
    tol: float = 1e-3,
    confidence_level: float = 0.95,
) -> NarrativeCheckResult:
    """Verify full numeric whitelist (incl. scientific notation) and positive decision direction."""
    deterministic_text = render_deterministic_template(
        stat_results, diagnostic_report, confidence_level=confidence_level
    )
    if llm_text is None or not llm_text.strip():
        return NarrativeCheckResult(narrative=deterministic_text, fallback_used=False)

    violations: list[str] = []

    # 1. Full structured numeric whitelist check (supports scientific notation & %)
    raw_whitelist, pct_whitelist = _build_numeric_whitelist(stat_results, confidence_level)
    for num_str, pct_sign in _NUM_TOKEN_RE.findall(llm_text):
        try:
            mentioned = float(num_str)
        except ValueError:
            continue
        if pct_sign == "%":
            if not _matches_whitelist(mentioned, pct_whitelist, tol=max(0.05, tol * 100.0)):
                violations.append(f"百分比数值未命中白名单: {num_str}%")
        elif not _matches_whitelist(mentioned, raw_whitelist, tol=tol):
            violations.append(f"数值未命中白名单: {num_str}")

    # 2. Negation-aware contradiction check + positive canonical phrase check
    if diagnostic_report is not None:
        state = diagnostic_report.terminal_state
        if state in {"F_ROLLBACK_IMMEDIATELY", "F_INVALID_FIX_REQUIRED", "F_ITERATE_OR_CLOSE"}:
            if _UNNEGATED_SHIP_RE.search(llm_text):
                violations.append(f"结论方向反转: 实际={state} 但文本包含未否定推全/放量建议")
        elif state == "F_SHIP_RECOMMENDED" and _UNNEGATED_ROLLBACK_RE.search(llm_text):
            violations.append(f"结论方向反转: 实际={state} 但文本包含回滚/终止建议")

        required = _REQUIRED_PHRASES.get(state)
        if required and not any(phrase in llm_text for phrase in required):
            violations.append(f"缺少规范终态短语: 实际={state} 需包含 {required} 之一")

    if violations:
        return NarrativeCheckResult(
            narrative=deterministic_text,
            fallback_used=True,
            violations=violations,
        )

    return NarrativeCheckResult(narrative=llm_text, fallback_used=False)

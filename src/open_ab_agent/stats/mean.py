"""Two-sample Welch's t-test for continuous mean metrics (M-1, no Levene pre-test)."""

from __future__ import annotations

import math

from scipy import stats as scipy_stats

from open_ab_agent.schemas.stat_result import StatComputationResult
from open_ab_agent.stats.relative_ci import delta_relative_ci

_ALT_TO_SCIPY = {"two_sided": "two-sided", "greater": "greater", "less": "less"}


def welch_t_test(
    n_c: int,
    mean_c: float,
    var_c: float,
    n_t: int,
    mean_t: float,
    var_t: float,
    alpha: float = 0.05,
    alternative: str = "two_sided",
    metric_name: str = "mean",
) -> StatComputationResult:
    """Unconditional Welch's t-test with Welch-Satterthwaite df and consistent CI."""
    if alternative not in _ALT_TO_SCIPY:
        raise ValueError(f"Unsupported alternative: {alternative!r}")
    if n_c < 2 or n_t < 2:
        raise ValueError("Sample sizes must be >= 2 for Welch's t-test")
    if var_c < 0 or var_t < 0:
        raise ValueError("Variance cannot be negative")

    scipy_alt = _ALT_TO_SCIPY[alternative]
    se_c_sq = var_c / n_c
    se_t_sq = var_t / n_t
    se_sq = se_c_sq + se_t_sq
    abs_lift = mean_t - mean_c

    if se_sq == 0.0:
        t_stat = 0.0
        p_val = 1.0
        df = float(n_c + n_t - 2)
        ci_abs = (abs_lift, abs_lift)
    else:
        t_stat_raw, p_val_raw = scipy_stats.ttest_ind_from_stats(
            mean1=mean_t,
            std1=math.sqrt(var_t),
            nobs1=n_t,
            mean2=mean_c,
            std2=math.sqrt(var_c),
            nobs2=n_c,
            equal_var=False,
            alternative=scipy_alt,
        )
        t_stat = float(t_stat_raw)
        p_val = float(p_val_raw)
        denom = (se_c_sq**2) / (n_c - 1) + (se_t_sq**2) / (n_t - 1)
        df = (se_sq**2) / denom if denom > 0 else float(n_c + n_t - 2)
        se = math.sqrt(se_sq)
        if alternative == "greater":
            t_crit = float(scipy_stats.t.ppf(1.0 - alpha, df=df))
            ci_abs = (abs_lift - t_crit * se, math.inf)
        elif alternative == "less":
            t_crit = float(scipy_stats.t.ppf(1.0 - alpha, df=df))
            ci_abs = (-math.inf, abs_lift + t_crit * se)
        else:
            t_crit = float(scipy_stats.t.ppf(1.0 - alpha / 2.0, df=df))
            ci_abs = (abs_lift - t_crit * se, abs_lift + t_crit * se)

    rel_lift, ci_rel = delta_relative_ci(
        mean_c, se_c_sq, mean_t, se_t_sq, alpha=alpha, alternative=alternative
    )

    return StatComputationResult(
        metric_name=metric_name,
        path_id="M-1",
        method_name="Welch's t-test",
        control_value=mean_c,
        treatment_value=mean_t,
        absolute_lift=abs_lift,
        relative_lift=rel_lift,
        statistic=t_stat,
        degrees_of_freedom=df,
        p_value=p_val,
        ci_absolute=ci_abs,
        ci_relative=ci_rel,
    )

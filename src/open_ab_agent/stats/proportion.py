"""Two-sample proportion tests (P-1 Pooled Z, P-2 Newcombe-Wilson, P-3 Fisher exact)."""

from __future__ import annotations

import math

from scipy import stats as scipy_stats
from statsmodels.stats.proportion import confint_proportions_2indep, proportions_ztest

from open_ab_agent.schemas.stat_result import StatComputationResult
from open_ab_agent.stats.relative_ci import delta_relative_ci

_ALT_TO_SM = {"two_sided": "two-sided", "greater": "larger", "less": "smaller"}
_ALT_TO_FISHER = {"two_sided": "two-sided", "greater": "greater", "less": "less"}


def two_sample_proportion_test(
    n_c: int,
    x_c: int,
    n_t: int,
    x_t: int,
    alpha: float = 0.05,
    alternative: str = "two_sided",
    metric_name: str = "proportion",
) -> StatComputationResult:
    """Deterministic proportion test routing across P-1 / P-2 / P-3 with consistent CI."""
    if alternative not in _ALT_TO_SM:
        raise ValueError(f"Unsupported alternative: {alternative!r}")
    if n_c <= 0 or n_t <= 0:
        raise ValueError("Sample sizes must be positive")
    if not (0 <= x_c <= n_c and 0 <= x_t <= n_t):
        raise ValueError("Success counts must lie within [0, n]")

    p_c = x_c / n_c
    p_t = x_t / n_t
    p_pool = (x_c + x_t) / (n_c + n_t)
    e_min = min(n_c * p_pool, n_c * (1.0 - p_pool), n_t * p_pool, n_t * (1.0 - p_pool))
    abs_lift = p_t - p_c

    var_c = p_c * (1.0 - p_c) / n_c
    var_t = p_t * (1.0 - p_t) / n_t
    rel_lift, ci_rel = delta_relative_ci(
        p_c, var_c, p_t, var_t, alpha=alpha, alternative=alternative
    )

    sm_alt = _ALT_TO_SM[alternative]
    ci_alpha = alpha if alternative == "two_sided" else min(2.0 * alpha, 0.999999)

    if min(n_c, n_t) < 30 or e_min < 5.0:
        path_id = "P-3"
        method_name = "Fisher's Exact Test + Newcombe-Wilson CI"
        stat, p_val = scipy_stats.fisher_exact(
            [[x_t, n_t - x_t], [x_c, n_c - x_c]], alternative=_ALT_TO_FISHER[alternative]
        )
        ci_low, ci_high = confint_proportions_2indep(
            x_t, n_t, x_c, n_c, method="newcombe", alpha=ci_alpha
        )
        if alternative == "greater":
            ci_abs = (float(ci_low), math.inf)
        elif alternative == "less":
            ci_abs = (-math.inf, float(ci_high))
        else:
            ci_abs = (float(ci_low), float(ci_high))
    elif p_c < 0.01 or p_c > 0.99 or p_t < 0.01 or p_t > 0.99:
        path_id = "P-2"
        method_name = "Two-Sample Proportion Z-test + Newcombe-Wilson CI"
        stat, p_val = proportions_ztest([x_t, x_c], [n_t, n_c], alternative=sm_alt)
        ci_low, ci_high = confint_proportions_2indep(
            x_t, n_t, x_c, n_c, method="newcombe", alpha=ci_alpha
        )
        if alternative == "greater":
            ci_abs = (float(ci_low), math.inf)
        elif alternative == "less":
            ci_abs = (-math.inf, float(ci_high))
        else:
            ci_abs = (float(ci_low), float(ci_high))
    else:
        path_id = "P-1"
        method_name = "Two-Sample Proportion Z-test (Pooled SE) + Wald CI"
        stat, p_val = proportions_ztest([x_t, x_c], [n_t, n_c], alternative=sm_alt)
        se_unpooled = math.sqrt(var_c + var_t)
        if alternative == "greater":
            z_crit = float(scipy_stats.norm.ppf(1.0 - alpha))
            ci_abs = (abs_lift - z_crit * se_unpooled, math.inf)
        elif alternative == "less":
            z_crit = float(scipy_stats.norm.ppf(1.0 - alpha))
            ci_abs = (-math.inf, abs_lift + z_crit * se_unpooled)
        else:
            z_crit = float(scipy_stats.norm.ppf(1.0 - alpha / 2.0))
            ci_abs = (abs_lift - z_crit * se_unpooled, abs_lift + z_crit * se_unpooled)

    return StatComputationResult(
        metric_name=metric_name,
        path_id=path_id,
        method_name=method_name,
        control_value=p_c,
        treatment_value=p_t,
        absolute_lift=abs_lift,
        relative_lift=rel_lift,
        statistic=float(stat) if stat is not None and not math.isnan(float(stat)) else None,
        p_value=float(p_val),
        ci_absolute=ci_abs,
        ci_relative=ci_rel,
    )

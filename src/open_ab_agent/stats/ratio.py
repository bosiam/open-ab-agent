"""Delta Method statistical test for ratio metrics (R-1)."""

from __future__ import annotations

import math

from scipy import stats as scipy_stats

from open_ab_agent.schemas.stat_result import StatComputationResult
from open_ab_agent.stats.relative_ci import delta_relative_ci

_VALID_ALTERNATIVES = {"two_sided", "greater", "less"}
_NEG_VAR_EPS = 1e-12


def delta_method_ratio_test(
    n_c: int,
    num_mean_c: float,
    num_var_c: float,
    den_mean_c: float,
    den_var_c: float,
    cov_c: float,
    n_t: int,
    num_mean_t: float,
    num_var_t: float,
    den_mean_t: float,
    den_var_t: float,
    cov_t: float,
    alpha: float = 0.05,
    alternative: str = "two_sided",
    metric_name: str = "ratio",
) -> StatComputationResult:
    """Delta Method two-sample Z-test for ratio metrics (e.g. eCPM, CTR, fill rate)."""
    if alternative not in _VALID_ALTERNATIVES:
        raise ValueError(f"Unsupported alternative: {alternative!r}")
    if n_c <= 0 or n_t <= 0:
        raise ValueError("Sample sizes must be positive")
    if abs(den_mean_c) < 1e-12 or abs(den_mean_t) < 1e-12:
        raise ValueError("Denominator mean cannot be zero")
    if num_var_c < 0 or den_var_c < 0 or num_var_t < 0 or den_var_t < 0:
        raise ValueError("Variances cannot be negative")

    r_c = num_mean_c / den_mean_c
    r_t = num_mean_t / den_mean_t
    var_rc = (
        num_var_c / n_c + (r_c**2) * den_var_c / n_c - 2.0 * r_c * cov_c / n_c
    ) / (den_mean_c**2)
    var_rt = (
        num_var_t / n_t + (r_t**2) * den_var_t / n_t - 2.0 * r_t * cov_t / n_t
    ) / (den_mean_t**2)

    if var_rc < -_NEG_VAR_EPS or var_rt < -_NEG_VAR_EPS:
        raise ValueError(
            f"Delta Method 算得负方差 (var_rc={var_rc:.6g}, var_rt={var_rt:.6g})，"
            "请检查 cov_xy 量纲或分子分母统计量是否一致"
        )

    var_rc = max(var_rc, 0.0)
    var_rt = max(var_rt, 0.0)
    se = math.sqrt(var_rc + var_rt)
    abs_lift = r_t - r_c

    if se == 0.0:
        z_stat = 0.0
        p_val = 1.0
        ci_abs = (abs_lift, abs_lift)
    else:
        z_stat = abs_lift / se
        if alternative == "greater":
            p_val = float(1.0 - scipy_stats.norm.cdf(z_stat))
            z_crit = float(scipy_stats.norm.ppf(1.0 - alpha))
            ci_abs = (abs_lift - z_crit * se, math.inf)
        elif alternative == "less":
            p_val = float(scipy_stats.norm.cdf(z_stat))
            z_crit = float(scipy_stats.norm.ppf(1.0 - alpha))
            ci_abs = (-math.inf, abs_lift + z_crit * se)
        else:
            p_val = float(2.0 * (1.0 - scipy_stats.norm.cdf(abs(z_stat))))
            z_crit = float(scipy_stats.norm.ppf(1.0 - alpha / 2.0))
            ci_abs = (abs_lift - z_crit * se, abs_lift + z_crit * se)

    rel_lift, ci_rel = delta_relative_ci(
        r_c, var_rc, r_t, var_rt, alpha=alpha, alternative=alternative
    )

    return StatComputationResult(
        metric_name=metric_name,
        path_id="R-1",
        method_name="Delta Method + Two-Sample Z-test",
        control_value=r_c,
        treatment_value=r_t,
        absolute_lift=abs_lift,
        relative_lift=rel_lift,
        statistic=z_stat,
        p_value=p_val,
        ci_absolute=ci_abs,
        ci_relative=ci_rel,
    )

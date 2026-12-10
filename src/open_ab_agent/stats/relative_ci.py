"""Delta Method relative lift confidence interval."""

from __future__ import annotations

import math

from scipy import stats as scipy_stats


def delta_relative_ci(
    mean_c: float,
    var_mean_c: float,
    mean_t: float,
    var_mean_t: float,
    alpha: float = 0.05,
) -> tuple[float | None, tuple[float, float] | None]:
    """Compute relative lift and Delta Method CI accounting for denominator variance."""
    if abs(mean_c) < 1e-12:
        return None, None
    rel_lift = (mean_t - mean_c) / mean_c
    rel_var = var_mean_t / (mean_c**2) + (mean_t**2) * var_mean_c / (mean_c**4)
    rel_se = math.sqrt(max(rel_var, 0.0))
    z_crit = float(scipy_stats.norm.ppf(1.0 - alpha / 2.0))
    return rel_lift, (rel_lift - z_crit * rel_se, rel_lift + z_crit * rel_se)

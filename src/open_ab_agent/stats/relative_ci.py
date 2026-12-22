"""Delta Method relative lift confidence interval (two-sided and one-sided)."""

from __future__ import annotations

import math

from scipy import stats as scipy_stats

_VALID_ALTERNATIVES = {"two_sided", "greater", "less"}


def delta_relative_ci(
    mean_c: float,
    var_mean_c: float,
    mean_t: float,
    var_mean_t: float,
    alpha: float = 0.05,
    alternative: str = "two_sided",
) -> tuple[float | None, tuple[float, float] | None]:
    """Compute relative lift and Delta Method CI accounting for denominator variance."""
    if alternative not in _VALID_ALTERNATIVES:
        raise ValueError(f"Unsupported alternative: {alternative!r}")
    if abs(mean_c) < 1e-12:
        return None, None
    rel_lift = (mean_t - mean_c) / mean_c
    rel_var = var_mean_t / (mean_c**2) + (mean_t**2) * var_mean_c / (mean_c**4)
    if rel_var < -1e-12:
        raise ValueError("Relative lift Delta Method variance is negative")
    rel_se = math.sqrt(max(rel_var, 0.0))

    if alternative == "greater":
        z_crit = float(scipy_stats.norm.ppf(1.0 - alpha))
        return rel_lift, (rel_lift - z_crit * rel_se, math.inf)
    if alternative == "less":
        z_crit = float(scipy_stats.norm.ppf(1.0 - alpha))
        return rel_lift, (-math.inf, rel_lift + z_crit * rel_se)

    z_crit = float(scipy_stats.norm.ppf(1.0 - alpha / 2.0))
    return rel_lift, (rel_lift - z_crit * rel_se, rel_lift + z_crit * rel_se)

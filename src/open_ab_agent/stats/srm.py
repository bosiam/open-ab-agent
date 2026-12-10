"""Sample Ratio Mismatch (SRM) chi-square goodness-of-fit test."""

from __future__ import annotations

from scipy import stats as scipy_stats

from open_ab_agent.schemas.stat_result import SRMResult


def srm_chi_square_test(
    observed: dict[str, int],
    expected_ratio: dict[str, float],
    srm_alpha: float = 0.001,
) -> SRMResult:
    """Chi-square goodness-of-fit test comparing observed group counts to expected split."""
    groups = sorted(expected_ratio.keys())
    if len(groups) < 2:
        raise ValueError("SRM test requires at least 2 groups")

    ratio_sum = sum(expected_ratio[g] for g in groups)
    if ratio_sum <= 0:
        raise ValueError("Expected ratio sum must be positive")

    obs_counts = [int(observed.get(g, 0)) for g in groups]
    total = sum(obs_counts)
    if total <= 0:
        raise ValueError("Total observed sample size must be positive")

    exp_counts = [total * (expected_ratio[g] / ratio_sum) for g in groups]
    chi2_stat, p_val = scipy_stats.chisquare(f_obs=obs_counts, f_exp=exp_counts)

    return SRMResult(
        observed={g: int(observed.get(g, 0)) for g in groups},
        expected_ratio={g: expected_ratio[g] / ratio_sum for g in groups},
        statistic=float(chi2_stat),
        p_value=float(p_val),
        is_srm=bool(float(p_val) < srm_alpha),
        srm_alpha=srm_alpha,
    )

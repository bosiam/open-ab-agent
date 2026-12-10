"""M1 Red-First L1 Golden Oracle tests (T01 - T04)."""

from __future__ import annotations

import math

import pytest
from scipy import stats as scipy_stats
from statsmodels.stats.proportion import proportions_ztest

from open_ab_agent.stats.mean import welch_t_test
from open_ab_agent.stats.proportion import two_sample_proportion_test
from open_ab_agent.stats.ratio import delta_method_ratio_test
from open_ab_agent.stats.srm import srm_chi_square_test


def test_t01_proportion_z_and_delta_relative_ci() -> None:
    """T01: Large-sample proportion Z-test + Delta relative CI aligns with Statsmodels (< 1e-6)."""
    n_c, x_c = 50_000, 19_000
    n_t, x_t = 50_000, 19_500

    res = two_sample_proportion_test(
        n_c=n_c, x_c=x_c, n_t=n_t, x_t=x_t, alpha=0.05, alternative="two_sided"
    )

    _, expected_p = proportions_ztest([x_t, x_c], [n_t, n_c], alternative="two-sided")
    p_c, p_t = x_c / n_c, x_t / n_t
    expected_abs_lift = p_t - p_c
    expected_rel_lift = (p_t - p_c) / p_c

    # Golden Delta Method relative variance: Var(p_t)/p_c^2 + p_t^2 * Var(p_c)/p_c^4
    var_c = p_c * (1.0 - p_c) / n_c
    var_t = p_t * (1.0 - p_t) / n_t
    rel_se = math.sqrt(var_t / (p_c**2) + (p_t**2) * var_c / (p_c**4))
    z_crit = scipy_stats.norm.ppf(0.975)
    expected_rel_ci = (expected_rel_lift - z_crit * rel_se, expected_rel_lift + z_crit * rel_se)

    assert res.path_id == "P-1"
    assert res.absolute_lift == pytest.approx(expected_abs_lift, rel=1e-6)
    assert res.relative_lift == pytest.approx(expected_rel_lift, rel=1e-6)
    assert res.p_value == pytest.approx(float(expected_p), rel=1e-6)
    assert res.ci_relative[0] == pytest.approx(expected_rel_ci[0], rel=1e-6)
    assert res.ci_relative[1] == pytest.approx(expected_rel_ci[1], rel=1e-6)


def test_t02_mean_welch_t_test_golden() -> None:
    """T02: Large-sample mean Welch's t-test aligns with SciPy (< 1e-6)."""
    n_c, mean_c, var_c = 40_000, 0.085, 0.0441
    n_t, mean_t, var_t = 40_200, 0.089, 0.0484

    res = welch_t_test(
        n_c=n_c,
        mean_c=mean_c,
        var_c=var_c,
        n_t=n_t,
        mean_t=mean_t,
        var_t=var_t,
        alpha=0.05,
        alternative="two_sided",
    )

    t_stat, expected_p = scipy_stats.ttest_ind_from_stats(
        mean1=mean_t,
        std1=math.sqrt(var_t),
        nobs1=n_t,
        mean2=mean_c,
        std2=math.sqrt(var_c),
        nobs2=n_c,
        equal_var=False,
    )

    assert res.path_id == "M-1"
    assert res.p_value == pytest.approx(float(expected_p), rel=1e-6)
    assert res.statistic == pytest.approx(float(t_stat), rel=1e-6)
    assert res.degrees_of_freedom is not None and res.degrees_of_freedom > 0
    assert res.absolute_lift == pytest.approx(mean_t - mean_c, rel=1e-6)


def test_t03_ratio_delta_method_golden() -> None:
    """T03: Ratio metric eCPM Delta Method aligns with golden formula (< 1e-6)."""
    n_c, num_mean_c, num_var_c, den_mean_c, den_var_c, cov_c = (
        50_000,
        0.085,
        0.044,
        6.8,
        32.1,
        0.92,
    )
    n_t, num_mean_t, num_var_t, den_mean_t, den_var_t, cov_t = (
        50_120,
        0.089,
        0.046,
        6.9,
        33.0,
        0.96,
    )

    res = delta_method_ratio_test(
        n_c=n_c,
        num_mean_c=num_mean_c,
        num_var_c=num_var_c,
        den_mean_c=den_mean_c,
        den_var_c=den_var_c,
        cov_c=cov_c,
        n_t=n_t,
        num_mean_t=num_mean_t,
        num_var_t=num_var_t,
        den_mean_t=den_mean_t,
        den_var_t=den_var_t,
        cov_t=cov_t,
        alpha=0.05,
        alternative="two_sided",
    )

    r_c = num_mean_c / den_mean_c
    r_t = num_mean_t / den_mean_t
    var_rc = (
        num_var_c / n_c + (r_c**2) * den_var_c / n_c - 2.0 * r_c * cov_c / n_c
    ) / (den_mean_c**2)
    var_rt = (
        num_var_t / n_t + (r_t**2) * den_var_t / n_t - 2.0 * r_t * cov_t / n_t
    ) / (den_mean_t**2)
    se = math.sqrt(var_rc + var_rt)
    z_stat = (r_t - r_c) / se
    expected_p = float(2.0 * (1.0 - scipy_stats.norm.cdf(abs(z_stat))))

    assert res.path_id == "R-1"
    assert res.absolute_lift == pytest.approx(r_t - r_c, rel=1e-6)
    assert res.relative_lift == pytest.approx((r_t - r_c) / r_c, rel=1e-6)
    assert res.p_value == pytest.approx(expected_p, rel=1e-6)


def test_t04_srm_chi_square_golden() -> None:
    """T04: SRM chi-square test aligns with scipy.stats.chisquare (< 1e-6)."""
    observed = {"control": 50_000, "treatment": 48_200}
    expected_ratio = {"control": 0.5, "treatment": 0.5}

    res = srm_chi_square_test(observed=observed, expected_ratio=expected_ratio, srm_alpha=0.001)

    total = 50_000 + 48_200
    chi2_stat, expected_p = scipy_stats.chisquare(
        f_obs=[50_000, 48_200], f_exp=[total * 0.5, total * 0.5]
    )

    assert res.is_srm is True
    assert res.statistic == pytest.approx(float(chi2_stat), rel=1e-6)
    assert res.p_value == pytest.approx(float(expected_p), rel=1e-6)

"""L4 Hypothesis property-based invariant tests for statistical kernel (P2-16)."""

from __future__ import annotations

import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from open_ab_agent.stats import mean, proportion, ratio


@settings(max_examples=40, deadline=None)
@given(
    n_c=st.integers(min_value=50, max_value=50_000),
    n_t=st.integers(min_value=50, max_value=50_000),
    mean_c=st.floats(min_value=0.05, max_value=100.0, allow_nan=False, allow_infinity=False),
    mean_t=st.floats(min_value=0.05, max_value=100.0, allow_nan=False, allow_infinity=False),
    var_c=st.floats(min_value=0.001, max_value=50.0, allow_nan=False, allow_infinity=False),
    var_t=st.floats(min_value=0.001, max_value=50.0, allow_nan=False, allow_infinity=False),
)
def test_property_welch_ab_symmetry(
    n_c: int, n_t: int, mean_c: float, mean_t: float, var_c: float, var_t: float
) -> None:
    """Swapping control and treatment negates absolute_lift, mirrors CI, and preserves two-sided p."""
    r1 = mean.welch_t_test(n_c, mean_c, var_c, n_t, mean_t, var_t, alternative="two_sided")
    r2 = mean.welch_t_test(n_t, mean_t, var_t, n_c, mean_c, var_c, alternative="two_sided")

    assert r1.p_value == pytest.approx(r2.p_value, abs=1e-11)
    assert r1.absolute_lift == pytest.approx(-r2.absolute_lift, abs=1e-11)
    assert r1.ci_absolute is not None and r2.ci_absolute is not None
    assert r1.ci_absolute[0] == pytest.approx(-r2.ci_absolute[1], abs=1e-10)
    assert r1.ci_absolute[1] == pytest.approx(-r2.ci_absolute[0], abs=1e-10)


@settings(max_examples=40, deadline=None)
@given(
    n_c=st.integers(min_value=100, max_value=20_000),
    n_t=st.integers(min_value=100, max_value=20_000),
    p_c=st.floats(min_value=0.05, max_value=0.95, allow_nan=False, allow_infinity=False),
    p_t=st.floats(min_value=0.05, max_value=0.95, allow_nan=False, allow_infinity=False),
)
def test_property_proportion_ab_symmetry(n_c: int, n_t: int, p_c: float, p_t: float) -> None:
    """Swapping control and treatment in two-sample proportion test preserves two-sided p."""
    x_c = max(1, min(n_c - 1, round(n_c * p_c)))
    x_t = max(1, min(n_t - 1, round(n_t * p_t)))

    r1 = proportion.two_sample_proportion_test(n_c, x_c, n_t, x_t, alternative="two_sided")
    r2 = proportion.two_sample_proportion_test(n_t, x_t, n_c, x_c, alternative="two_sided")

    assert 0.0 <= r1.p_value <= 1.0
    assert r1.p_value == pytest.approx(r2.p_value, abs=1e-10)
    assert r1.absolute_lift == pytest.approx(-r2.absolute_lift, abs=1e-12)


@settings(max_examples=30, deadline=None)
@given(
    scale=st.floats(min_value=0.1, max_value=1000.0, allow_nan=False, allow_infinity=False),
)
def test_property_ratio_delta_scale_invariance(scale: float) -> None:
    """Scaling numerator by positive constant c preserves p-value and relative_lift (e.g. $ -> cents)."""
    r_base = ratio.delta_method_ratio_test(
        n_c=10_000,
        num_mean_c=0.085,
        num_var_c=0.044,
        den_mean_c=6.8,
        den_var_c=32.1,
        cov_c=0.92,
        n_t=10_000,
        num_mean_t=0.090,
        num_var_t=0.046,
        den_mean_t=6.9,
        den_var_t=33.0,
        cov_t=0.96,
    )
    r_scaled = ratio.delta_method_ratio_test(
        n_c=10_000,
        num_mean_c=0.085 * scale,
        num_var_c=0.044 * (scale**2),
        den_mean_c=6.8,
        den_var_c=32.1,
        cov_c=0.92 * scale,
        n_t=10_000,
        num_mean_t=0.090 * scale,
        num_var_t=0.046 * (scale**2),
        den_mean_t=6.9,
        den_var_t=33.0,
        cov_t=0.96 * scale,
    )

    assert math.isfinite(r_scaled.p_value)
    assert r_scaled.p_value == pytest.approx(r_base.p_value, rel=1e-9, abs=1e-12)
    assert r_scaled.relative_lift == pytest.approx(r_base.relative_lift, rel=1e-9)

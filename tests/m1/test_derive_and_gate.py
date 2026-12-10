"""M1 Red-First tests for Derive-Before-Gate and math validity guards (T08, T13)."""

from __future__ import annotations

import math

import pytest

from open_ab_agent.core.gates import evaluate_data_gate, normalize_and_derive
from open_ab_agent.schemas.context import (
    DataGranularity,
    ExperimentContext,
    FieldSource,
    MetricCell,
    MetricData,
    MetricType,
    RuntimeData,
)


def test_t13_derive_before_gate_avoids_false_blocking() -> None:
    """T13: Standalone normalize_and_derive derives variance from std, x from p+n, and cov_xy from row-level."""
    # Case 1: mean metric given only std (no variance)
    ctx_mean = ExperimentContext(
        runtime_data=RuntimeData(
            metrics={
                "arpdau": MetricData(
                    cells={
                        "control": MetricCell(n=1000, mean=0.085, std=0.21),
                        "treatment": MetricCell(n=1000, mean=0.091, std=0.22),
                    }
                )
            }
        )
    )
    derived_mean = normalize_and_derive(ctx_mean)
    gate_mean = evaluate_data_gate(derived_mean, intent="STAT_CALC")

    assert gate_mean.passed is True
    assert derived_mean.runtime_data.metrics["arpdau"].metric_type == MetricType.MEAN
    assert derived_mean.runtime_data.metrics["arpdau"].cells["control"].variance == pytest.approx(
        0.21**2, rel=1e-9
    )
    assert (
        derived_mean.field_provenance["runtime_data.metrics.arpdau.cells.control.variance"]
        == FieldSource.DERIVED_FROM_DATA
    )

    # Case 2: proportion metric given only p and n (no x)
    ctx_prop = ExperimentContext(
        runtime_data=RuntimeData(
            metrics={
                "d1_retention": MetricData(
                    cells={
                        "control": MetricCell(n=1000, p=0.38),
                        "treatment": MetricCell(n=1000, p=0.41),
                    }
                )
            }
        )
    )
    derived_prop = normalize_and_derive(ctx_prop)
    gate_prop = evaluate_data_gate(derived_prop, intent="STAT_CALC")

    assert gate_prop.passed is True
    assert derived_prop.runtime_data.metrics["d1_retention"].cells["control"].x == 380
    assert (
        derived_prop.field_provenance["runtime_data.metrics.d1_retention.cells.control.x"]
        == FieldSource.DERIVED_FROM_DATA
    )

    # Case 3: ratio metric given only row-level numerator/denominator pairs (no summary cov_xy)
    ctx_ratio = ExperimentContext(
        data_granularity=DataGranularity.ROW_LEVEL,
        runtime_data=RuntimeData(
            metrics={
                "ecpm": MetricData(
                    cells={
                        "control": MetricCell(
                            raw_numerator=[0.08, 0.10, 0.06, 0.12] * 10,
                            raw_denominator=[6.0, 8.0, 5.0, 9.0] * 10,
                        ),
                        "treatment": MetricCell(
                            raw_numerator=[0.09, 0.11, 0.07, 0.13] * 10,
                            raw_denominator=[6.0, 8.0, 5.0, 9.0] * 10,
                        ),
                    }
                )
            }
        ),
    )
    derived_ratio = normalize_and_derive(ctx_ratio)
    gate_ratio = evaluate_data_gate(derived_ratio, intent="STAT_CALC")

    assert gate_ratio.passed is True
    assert derived_ratio.runtime_data.metrics["ecpm"].cells["control"].n == 40
    assert derived_ratio.runtime_data.metrics["ecpm"].cells["control"].cov_xy is not None
    assert (
        derived_ratio.field_provenance["runtime_data.metrics.ecpm.cells.control.cov_xy"]
        == FieldSource.DERIVED_FROM_DATA
    )


def test_t08_invalid_math_inputs_blocked_before_compute() -> None:
    """T08: Negative variance, NaN, or zero denominator are blocked deterministically."""
    ctx_neg_var = ExperimentContext(
        runtime_data=RuntimeData(
            metrics={
                "arpdau": MetricData(
                    metric_type=MetricType.MEAN,
                    cells={
                        "control": MetricCell(n=1000, mean=0.085, variance=-0.1),
                        "treatment": MetricCell(n=1000, mean=0.090, variance=0.04),
                    },
                )
            }
        )
    )
    gate_neg = evaluate_data_gate(normalize_and_derive(ctx_neg_var), intent="STAT_CALC")
    assert gate_neg.passed is False
    assert gate_neg.math_invalid is True

    ctx_nan = ExperimentContext(
        runtime_data=RuntimeData(
            metrics={
                "arpdau": MetricData(
                    metric_type=MetricType.MEAN,
                    cells={
                        "control": MetricCell(n=1000, mean=math.nan, variance=0.04),
                        "treatment": MetricCell(n=1000, mean=0.090, variance=0.04),
                    },
                )
            }
        )
    )
    gate_nan = evaluate_data_gate(normalize_and_derive(ctx_nan), intent="STAT_CALC")
    assert gate_nan.passed is False
    assert gate_nan.math_invalid is True

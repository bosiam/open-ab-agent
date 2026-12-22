"""Core ExperimentContext and runtime data contracts."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


class DataGranularity(StrEnum):
    AGGREGATED = "AGGREGATED"
    ROW_LEVEL = "ROW_LEVEL"


class MetricType(StrEnum):
    PROPORTION = "proportion"
    MEAN = "mean"
    RATIO = "ratio"
    QUANTILE = "quantile"


class FieldSource(StrEnum):
    USER_PROVIDED = "USER_PROVIDED"
    DERIVED_FROM_DATA = "DERIVED_FROM_DATA"
    DERIVED_APPROX = "DERIVED_APPROX"
    CATALOG_DEFAULT = "CATALOG_DEFAULT"


class MetricCell(BaseModel):
    """Per-group statistics or row-level observations for a single metric."""

    n: int | None = None
    x: int | None = None
    p: float | None = None
    mean: float | None = None
    variance: float | None = None
    std: float | None = None
    skewness: float | None = None
    top_share: float | None = None
    zero_ratio: float | None = None
    numerator_mean: float | None = None
    numerator_var: float | None = None
    denominator_mean: float | None = None
    denominator_var: float | None = None
    cov_xy: float | None = None
    # Optional row-level arrays for deterministic derivation
    raw_values: list[float] | None = None
    raw_numerator: list[float] | None = None
    raw_denominator: list[float] | None = None


class MetricData(BaseModel):
    """Container for one metric across experiment arms."""

    metric_type: MetricType | None = None
    direction: str | None = None
    cohort_window_days: int | None = None
    censoring_handled: bool | None = None
    cells: dict[str, MetricCell] = Field(default_factory=dict)


class GroupStats(BaseModel):
    """Group-level sample size and role metadata."""

    arm_role: str | None = None
    sample_size: int | None = None


class DesignSpec(BaseModel):
    """Experiment design metadata."""

    primary_metrics: list[str] = Field(default_factory=list)
    compare_arm: str | None = None
    expected_ratio: dict[str, float] | None = None
    alpha: float = 0.05
    power: float = 0.80
    mde: float | None = None
    mve: float | None = None
    planned_duration_days: int | None = None


class StatRequest(BaseModel):
    """User statistical computation request."""

    calc_scope: list[str] | None = None
    alternative: str = "two_sided"
    confidence_level: float = 0.95
    default_scope_applied: bool = False


class RuntimeData(BaseModel):
    """Observed experiment metrics, group counts, time series, and segments."""

    groups: dict[str, GroupStats] = Field(default_factory=dict)
    metrics: dict[str, MetricData] = Field(default_factory=dict)
    time_series: list[dict[str, object]] | None = None
    segments: list[dict[str, object]] | None = None


class ExperimentContext(BaseModel):
    """Normalized experiment context shared across all deterministic nodes."""

    experiment_id: str | None = None
    source_type: str = "manual_upload"
    data_granularity: DataGranularity = DataGranularity.AGGREGATED
    bot_filtered: bool | None = None
    stage: str = "UNKNOWN"
    design_spec: DesignSpec = Field(default_factory=DesignSpec)
    stat_request: StatRequest = Field(default_factory=StatRequest)
    runtime_data: RuntimeData = Field(default_factory=RuntimeData)
    field_provenance: dict[str, FieldSource] = Field(default_factory=dict)

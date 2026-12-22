"""Structured statistical computation results."""

from __future__ import annotations

from pydantic import BaseModel, Field


class StatComputationResult(BaseModel):
    metric_name: str
    path_id: str
    method_name: str
    control_value: float
    treatment_value: float
    absolute_lift: float
    relative_lift: float | None = None
    statistic: float | None = None
    degrees_of_freedom: float | None = None
    p_value: float
    ci_absolute: tuple[float, float] | None = None
    ci_relative: tuple[float, float] | None = None
    requested_scope: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class SRMResult(BaseModel):
    observed: dict[str, int]
    expected_ratio: dict[str, float]
    statistic: float
    p_value: float
    is_srm: bool
    srm_alpha: float = 0.001

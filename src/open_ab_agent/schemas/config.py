"""Global configurable thresholds (27 items aligned with fsm-design-v1.md)."""

from __future__ import annotations

from pydantic import BaseModel, Field


class GlobalThresholds(BaseModel):
    """Deterministic threshold configuration shared across stats, gates, and diagnostics."""

    min_sample_normal_approx: int = 30
    min_expected_cell_count: float = 5.0
    extreme_proportion_bounds: tuple[float, float] = (0.01, 0.99)
    heavy_tail_skewness: float = 2.0
    outlier_top_share_threshold: float = 0.30
    zero_inflation_threshold: float = 0.90
    quantile_asymptotic_min_n: int = 500
    cluster_asymptotic_min_g: int = 20
    switchback_asymptotic_min_t: int = 30
    srm_alpha: float = 0.001
    aa_bias_alpha: float = 0.01
    cross_layer_inter_alpha: float = 0.01
    max_crossover_rate: float = 0.005
    low_trigger_rate_threshold: float = 0.20
    twyman_z_threshold: float = 10.0
    twyman_mde_multiplier: float = 5.0
    default_alpha: float = 0.05
    default_power: float = 0.80
    min_cycle_days: int = 7
    localized_contribution_threshold: float = 0.70
    max_clarify_turns: int = 3
    holdout_ratio_bounds: tuple[float, float] = (0.01, 0.05)
    max_right_censored_rate: float = 0.0
    attrition_diff_alpha: float = 0.01
    switchback_carryover_alpha: float = 0.05
    additivity_gap_ratio: float = 0.50
    min_holdout_checkpoint_days: int = 14
    numeric_fidelity_tol: float = Field(default=1e-3, description="Allowed display rounding diff")

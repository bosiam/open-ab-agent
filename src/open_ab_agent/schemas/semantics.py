"""Lightweight metric semantic contracts and DomainPack loader."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from open_ab_agent.schemas.context import MetricType


class MetricDecomposition(BaseModel):
    formula_type: str
    components: list[str] = Field(default_factory=list)


class MetricSpec(BaseModel):
    metric_id: str
    display_name: str
    aliases: list[str] = Field(default_factory=list)
    metric_type: MetricType
    direction: str = "higher_is_better"
    unit: str = "count"
    numerator_field: str | None = None
    denominator_field: str | None = None
    cohort_window_days: int | None = None
    default_guardrail_kind: str | None = None
    default_ni_margin: float | None = None
    default_mve: float | None = None
    decomposition: MetricDecomposition | None = None


class DomainPack(BaseModel):
    domain_id: str
    display_name: str
    metrics: list[MetricSpec] = Field(default_factory=list)


@lru_cache(maxsize=4)
def load_domain_pack(pack_name: str = "iaa_game") -> DomainPack:
    """Load a static YAML domain pack from package resources."""
    pack_path = Path(__file__).resolve().parents[1] / "domain_packs" / f"{pack_name}.yaml"
    raw = yaml.safe_load(pack_path.read_text(encoding="utf-8"))
    return DomainPack.model_validate(raw)

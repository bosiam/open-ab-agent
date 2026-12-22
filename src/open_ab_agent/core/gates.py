"""Derive-Before-Gate engine: standalone normalize_and_derive + pure evaluate_data_gate."""

from __future__ import annotations

import math

import numpy as np
from pydantic import BaseModel, Field

from open_ab_agent.schemas.config import GlobalThresholds
from open_ab_agent.schemas.context import (
    ExperimentContext,
    FieldSource,
    GroupStats,
    MetricCell,
    MetricData,
    MetricType,
)
from open_ab_agent.schemas.feedback import MissingFieldItem
from open_ab_agent.schemas.semantics import DomainPack, load_domain_pack


class DataGateResult(BaseModel):
    """Pure validation result produced by evaluate_data_gate."""

    passed: bool
    math_invalid: bool = False
    math_errors: list[str] = Field(default_factory=list)
    missing_required: list[MissingFieldItem] = Field(default_factory=list)
    missing_optional: list[MissingFieldItem] = Field(default_factory=list)


def _is_finite(val: float | None) -> bool:
    return val is not None and math.isfinite(val)


def normalize_and_derive(
    ctx: ExperimentContext, domain_pack: DomainPack | None = None
) -> ExperimentContext:
    """Standalone deterministic derivation node: lossless derivation + catalog enrichment.

    Never interrupts and never raises missing-data feedback.
    """
    pack = domain_pack or load_domain_pack("iaa_game")
    spec_by_id = {m.metric_id: m for m in pack.metrics}
    derived = ctx.model_copy(deep=True)

    for metric_name, mdata in derived.runtime_data.metrics.items():
        # 1. Enrich metric_type, direction & cohort_window_days from semantic catalog
        spec = spec_by_id.get(metric_name)
        if spec is not None:
            if mdata.metric_type is None:
                mdata.metric_type = spec.metric_type
                derived.field_provenance[f"runtime_data.metrics.{metric_name}.metric_type"] = (
                    FieldSource.CATALOG_DEFAULT
                )
            if mdata.direction is None:
                mdata.direction = spec.direction
                derived.field_provenance[f"runtime_data.metrics.{metric_name}.direction"] = (
                    FieldSource.CATALOG_DEFAULT
                )
            if mdata.cohort_window_days is None and spec.cohort_window_days is not None:
                mdata.cohort_window_days = spec.cohort_window_days
                derived.field_provenance[
                    f"runtime_data.metrics.{metric_name}.cohort_window_days"
                ] = FieldSource.CATALOG_DEFAULT

        # 2. Derive per-cell statistics from row-level data or equivalent stats
        for group_name, cell in mdata.cells.items():
            prefix = f"runtime_data.metrics.{metric_name}.cells.{group_name}"

            # Row-level continuous observations -> n, mean, variance
            if cell.raw_values is not None and len(cell.raw_values) >= 2:
                arr = np.asarray(cell.raw_values, dtype=float)
                if cell.n is None:
                    cell.n = int(arr.size)
                    derived.field_provenance[f"{prefix}.n"] = FieldSource.DERIVED_FROM_DATA
                if cell.mean is None:
                    cell.mean = float(np.mean(arr))
                    derived.field_provenance[f"{prefix}.mean"] = FieldSource.DERIVED_FROM_DATA
                if cell.variance is None:
                    cell.variance = float(np.var(arr, ddof=1))
                    derived.field_provenance[f"{prefix}.variance"] = FieldSource.DERIVED_FROM_DATA

            # Row-level ratio numerator/denominator -> n, means, vars, cov_xy
            if (
                cell.raw_numerator is not None
                and cell.raw_denominator is not None
                and len(cell.raw_numerator) == len(cell.raw_denominator)
                and len(cell.raw_numerator) >= 2
            ):
                num = np.asarray(cell.raw_numerator, dtype=float)
                den = np.asarray(cell.raw_denominator, dtype=float)
                if cell.n is None:
                    cell.n = int(num.size)
                    derived.field_provenance[f"{prefix}.n"] = FieldSource.DERIVED_FROM_DATA
                if cell.numerator_mean is None:
                    cell.numerator_mean = float(np.mean(num))
                    derived.field_provenance[f"{prefix}.numerator_mean"] = (
                        FieldSource.DERIVED_FROM_DATA
                    )
                if cell.numerator_var is None:
                    cell.numerator_var = float(np.var(num, ddof=1))
                    derived.field_provenance[f"{prefix}.numerator_var"] = (
                        FieldSource.DERIVED_FROM_DATA
                    )
                if cell.denominator_mean is None:
                    cell.denominator_mean = float(np.mean(den))
                    derived.field_provenance[f"{prefix}.denominator_mean"] = (
                        FieldSource.DERIVED_FROM_DATA
                    )
                if cell.denominator_var is None:
                    cell.denominator_var = float(np.var(den, ddof=1))
                    derived.field_provenance[f"{prefix}.denominator_var"] = (
                        FieldSource.DERIVED_FROM_DATA
                    )
                if cell.cov_xy is None:
                    cov_mat = np.cov(den, num, ddof=1)
                    cell.cov_xy = float(cov_mat[0, 1])
                    derived.field_provenance[f"{prefix}.cov_xy"] = FieldSource.DERIVED_FROM_DATA

            # Equivalent stat derivation: std -> variance
            if (
                cell.variance is None
                and cell.std is not None
                and _is_finite(cell.std)
                and cell.std >= 0
            ):
                cell.variance = float(cell.std**2)
                derived.field_provenance[f"{prefix}.variance"] = FieldSource.DERIVED_FROM_DATA

            # Equivalent stat derivation: p + n -> x (approximate due to rounding), or x + n -> p
            if (
                cell.x is None
                and cell.p is not None
                and cell.n is not None
                and _is_finite(cell.p)
                and 0.0 <= cell.p <= 1.0
                and cell.n > 0
            ):
                cell.x = round(cell.p * cell.n)
                derived.field_provenance[f"{prefix}.x"] = FieldSource.DERIVED_APPROX
            elif cell.p is None and cell.x is not None and cell.n is not None and cell.n > 0:
                cell.p = float(cell.x / cell.n)
                derived.field_provenance[f"{prefix}.p"] = FieldSource.DERIVED_FROM_DATA

    return derived


def _check_cell_math_validity(
    metric_name: str, group_name: str, mtype: MetricType | None, cell: MetricCell
) -> list[str]:
    errors: list[str] = []
    prefix = f"{metric_name}.{group_name}"

    for fname in (
        "p",
        "mean",
        "variance",
        "std",
        "numerator_mean",
        "numerator_var",
        "denominator_mean",
        "denominator_var",
        "cov_xy",
    ):
        val = getattr(cell, fname)
        if val is not None and not math.isfinite(val):
            errors.append(f"{prefix}.{fname} 包含非有限数值 (NaN/Inf)")

    if cell.n is not None and cell.n <= 0:
        errors.append(f"{prefix}.n 必须大于 0")
    if cell.variance is not None and math.isfinite(cell.variance) and cell.variance < 0:
        errors.append(f"{prefix}.variance 不能为负数")
    if cell.std is not None and math.isfinite(cell.std) and cell.std < 0:
        errors.append(f"{prefix}.std 不能为负数")
    if cell.numerator_var is not None and math.isfinite(cell.numerator_var) and cell.numerator_var < 0:
        errors.append(f"{prefix}.numerator_var 不能为负数")
    if (
        cell.denominator_var is not None
        and math.isfinite(cell.denominator_var)
        and cell.denominator_var < 0
    ):
        errors.append(f"{prefix}.denominator_var 不能为负数")
    if (
        mtype == MetricType.RATIO
        and cell.denominator_mean is not None
        and math.isfinite(cell.denominator_mean)
        and abs(cell.denominator_mean) < 1e-12
    ):
        errors.append(f"{prefix}.denominator_mean 不能为 0")
    if (
        mtype == MetricType.RATIO
        and cell.n is not None
        and cell.n > 0
        and cell.numerator_mean is not None
        and cell.numerator_var is not None
        and cell.denominator_mean is not None
        and cell.denominator_var is not None
        and cell.cov_xy is not None
        and all(
            math.isfinite(v)
            for v in (
                cell.numerator_mean,
                cell.numerator_var,
                cell.denominator_mean,
                cell.denominator_var,
                cell.cov_xy,
            )
        )
        and abs(cell.denominator_mean) >= 1e-12
    ):
        r = cell.numerator_mean / cell.denominator_mean
        var_r = (
            cell.numerator_var / cell.n
            + (r**2) * cell.denominator_var / cell.n
            - 2.0 * r * cell.cov_xy / cell.n
        ) / (cell.denominator_mean**2)
        if var_r < -1e-12:
            errors.append(
                f"{prefix}.cov_xy 导致 Delta Method 算得负方差 ({var_r:.6g})，请检查协方差量纲"
            )
    if cell.p is not None and math.isfinite(cell.p) and not (0.0 <= cell.p <= 1.0):
        errors.append(f"{prefix}.p 必须在 [0, 1] 区间内")

    return errors


def evaluate_data_gate(
    ctx: ExperimentContext,
    intent: str = "STAT_CALC",
    thresholds: GlobalThresholds | None = None,
) -> DataGateResult:
    """Pure 3-layer mandatory data gate evaluated strictly AFTER normalize_and_derive."""
    cfg = thresholds or GlobalThresholds()
    math_errors: list[str] = []
    missing_required: list[MissingFieldItem] = []
    missing_optional: list[MissingFieldItem] = []

    metrics = ctx.runtime_data.metrics
    if not metrics:
        missing_required.append(
            MissingFieldItem(
                field_path="runtime_data.metrics",
                display_name="实验指标数据",
                reason="缺少分组指标统计量或用户级明细，无法执行计算或诊断",
                how_to_provide="请提供各组指标汇总数据（如 n/mean/variance 或 n/x）或上传明细 CSV",
            )
        )
        return DataGateResult(passed=False, missing_required=missing_required)

    # Layer 1 & Layer 2: per-metric groups + type-specific required fields + math validity
    for metric_name, mdata in metrics.items():
        if len(mdata.cells) < 2:
            missing_required.append(
                MissingFieldItem(
                    field_path=f"runtime_data.metrics.{metric_name}.cells",
                    display_name=f"{metric_name} 至少两组对比数据",
                    reason="A/B 计算需要至少对照组与实验组两组数据",
                    how_to_provide="请补充对照组（control）与实验组（treatment）统计量",
                )
            )
            continue

        if len(mdata.cells) > 2:
            compare_arm = ctx.design_spec.compare_arm
            valid_targets = [k for k in mdata.cells if k != "control"]
            if not compare_arm or compare_arm not in mdata.cells or compare_arm == "control":
                missing_required.append(
                    MissingFieldItem(
                        field_path="design_spec.compare_arm",
                        display_name=f"{metric_name} 多臂实验目标对比组",
                        reason=(
                            f"检测到多臂实验（共 {len(mdata.cells)} 组：{list(mdata.cells)}），"
                            "当前 M1 禁止静默截断，需显式指定目标对比实验组"
                        ),
                        how_to_provide=f"请指定 design_spec.compare_arm（可选：{valid_targets}）",
                    )
                )
                continue

        if mdata.metric_type is None:
            missing_required.append(
                MissingFieldItem(
                    field_path=f"runtime_data.metrics.{metric_name}.metric_type",
                    display_name=f"{metric_name} 指标类型",
                    reason="需要明确指标属于转化型、均值型还是比率型以锁定检验公式",
                    how_to_provide="请指定 metric_type（proportion / mean / ratio）",
                )
            )
            continue

        if mdata.metric_type == MetricType.QUANTILE:
            math_errors.append(
                f"{metric_name}: 分位数指标 (quantile) 检验待 M2 阶段支持，当前显式拒收以避免静默丢失"
            )
            continue

        for group_name, cell in mdata.cells.items():
            math_errors.extend(_check_cell_math_validity(metric_name, group_name, mdata.metric_type, cell))
            prefix = f"runtime_data.metrics.{metric_name}.cells.{group_name}"

            if cell.n is None:
                missing_required.append(
                    MissingFieldItem(
                        field_path=f"{prefix}.n",
                        display_name=f"{metric_name} {group_name} 组样本量",
                        reason="计算标准误与显著性必须提供样本量",
                        how_to_provide="请补充样本量 n 或上传用户级明细",
                    )
                )
            elif 0 < cell.n < cfg.min_sample_normal_approx:
                missing_optional.append(
                    MissingFieldItem(
                        field_path=f"{prefix}.small_sample",
                        display_name=f"{metric_name} {group_name} 组小样本提示 (n={cell.n} < {cfg.min_sample_normal_approx})",
                        reason="样本量低于大样本正态近似阈值，建议补充样本或提供明细以做精确/重采样检验",
                        how_to_provide="延长实验周期或补充用户级明细数据",
                    )
                )

            if mdata.metric_type == MetricType.PROPORTION:
                if cell.x is None and cell.p is None:
                    missing_required.append(
                        MissingFieldItem(
                            field_path=f"{prefix}.x",
                            display_name=f"{metric_name} {group_name} 组转化数",
                            reason="转化型指标需要转化数 x 或转化率 p",
                            how_to_provide="请补充转化数 x 或转化率 p",
                        )
                    )
            elif mdata.metric_type == MetricType.MEAN:
                if cell.mean is None:
                    missing_required.append(
                        MissingFieldItem(
                            field_path=f"{prefix}.mean",
                            display_name=f"{metric_name} {group_name} 组均值",
                            reason="连续均值型指标需要各组样本均值",
                            how_to_provide="请补充均值 mean 或上传用户级明细",
                        )
                    )
                if cell.variance is None:
                    missing_required.append(
                        MissingFieldItem(
                            field_path=f"{prefix}.variance",
                            display_name=f"{metric_name} {group_name} 组方差",
                            reason="均值检验无法仅凭均值反推方差",
                            how_to_provide="请补充方差 variance、标准差 std，或上传用户级明细",
                        )
                    )
            elif mdata.metric_type == MetricType.RATIO:
                for field_name, zh_label in (
                    ("numerator_mean", "分子均值"),
                    ("numerator_var", "分子方差"),
                    ("denominator_mean", "分母均值"),
                    ("denominator_var", "分母方差"),
                    ("cov_xy", "分子分母协方差 (cov_xy)"),
                ):
                    if getattr(cell, field_name) is None:
                        missing_required.append(
                            MissingFieldItem(
                                field_path=f"{prefix}.{field_name}",
                                display_name=f"{metric_name} {group_name} 组{zh_label}",
                                reason="比率型指标分母为随机变量，必须提供分子/分母统计量与协方差以使用 Delta Method",
                                how_to_provide=f"请补充汇总字段 {field_name}，或上传含用户级分子/分母的明细数据",
                            )
                        )

    # Layer 3: Diagnose mode requires expected_ratio AND explicit group exposure counts for SRM
    if intent == "DIAGNOSE":
        if not ctx.design_spec.expected_ratio:
            missing_required.append(
                MissingFieldItem(
                    field_path="design_spec.expected_ratio",
                    display_name="预期分流配比",
                    reason="实验诊断必须校验分流均匀性（SRM），需要预期分流配比",
                    how_to_provide="请提供预期分流比例，例如 control: 0.5, treatment: 0.5",
                )
            )
        else:
            for g in ctx.design_spec.expected_ratio:
                gstat = ctx.runtime_data.groups.get(g)
                if gstat is None or gstat.sample_size is None:
                    missing_required.append(
                        MissingFieldItem(
                            field_path=f"runtime_data.groups.{g}.sample_size",
                            display_name=f"{g} 组分流曝光样本量",
                            reason="SRM 检验必须使用显式分流曝光样本量，禁止从单一指标样本量反填",
                            how_to_provide=f"请补充 runtime_data.groups.{g}.sample_size",
                        )
                    )
        if ctx.runtime_data.time_series is None:
            missing_optional.append(
                MissingFieldItem(
                    field_path="runtime_data.time_series",
                    display_name="分天时间序列数据（可选）",
                    reason="缺失分天序列将跳过新奇效应、学习效应与外部冲击排查",
                    how_to_provide="如需趋势排查，请补充按天汇总的 time_series 数据",
                )
            )
        if ctx.runtime_data.segments is None:
            missing_optional.append(
                MissingFieldItem(
                    field_path="runtime_data.segments",
                    display_name="多维切片数据（可选）",
                    reason="缺失切片数据将跳过局部故障、辛普森悖论与人群异质性归因",
                    how_to_provide="如需多维归因，请补充按端/版本/渠道拆分的 segments 数据",
                )
            )

    if math_errors:
        return DataGateResult(
            passed=False,
            math_invalid=True,
            math_errors=math_errors,
            missing_required=missing_required,
            missing_optional=missing_optional,
        )

    return DataGateResult(
        passed=len(missing_required) == 0,
        math_invalid=False,
        missing_required=missing_required,
        missing_optional=missing_optional,
    )


def apply_context_patch(ctx: ExperimentContext, patch: dict[str, object]) -> ExperimentContext:
    """Apply dotted field-path patches (from resume payloads) cleanly; reject unknown paths."""
    if not patch:
        return ctx
    updated = ctx.model_copy(deep=True)
    for path, value in patch.items():
        parts = path.split(".")
        if (
            len(parts) == 6
            and parts[0] == "runtime_data"
            and parts[1] == "metrics"
            and parts[3] == "cells"
        ):
            metric_name, group_name, field_name = parts[2], parts[4], parts[5]
            mdata = updated.runtime_data.metrics.setdefault(metric_name, MetricData())
            cell = mdata.cells.setdefault(group_name, MetricCell())
            if not hasattr(cell, field_name):
                raise ValueError(f"不支持的补丁路径: {path}")
            setattr(cell, field_name, value)
            updated.field_provenance[path] = FieldSource.USER_PROVIDED
        elif (
            len(parts) == 4
            and parts[0] == "runtime_data"
            and parts[1] == "metrics"
            and parts[3] in {"metric_type", "direction", "cohort_window_days", "censoring_handled"}
        ):
            metric_name, field_name = parts[2], parts[3]
            mdata = updated.runtime_data.metrics.setdefault(metric_name, MetricData())
            if field_name == "metric_type" and isinstance(value, str):
                value = MetricType(value)
            setattr(mdata, field_name, value)
            updated.field_provenance[path] = FieldSource.USER_PROVIDED
        elif (
            len(parts) == 4
            and parts[0] == "runtime_data"
            and parts[1] == "groups"
            and parts[3] == "sample_size"
        ):
            group_name = parts[2]
            gstat = updated.runtime_data.groups.setdefault(group_name, GroupStats())
            gstat.sample_size = int(value)  # type: ignore[arg-type]
            updated.field_provenance[path] = FieldSource.USER_PROVIDED
        elif path == "design_spec.expected_ratio" and isinstance(value, dict):
            updated.design_spec.expected_ratio = {str(k): float(v) for k, v in value.items()}
            updated.field_provenance[path] = FieldSource.USER_PROVIDED
        elif path == "design_spec.compare_arm" and isinstance(value, str):
            updated.design_spec.compare_arm = value
            updated.field_provenance[path] = FieldSource.USER_PROVIDED
        else:
            raise ValueError(f"不支持的补丁路径: {path}")
    return updated

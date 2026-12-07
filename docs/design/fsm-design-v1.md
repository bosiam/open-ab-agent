# open-ab-agent 核心状态机总体设计方案（v1.1）

本文档是 `open-ab-agent` 确定性状态机架构的总览与导航（已合入 [业界论文与最佳实践 Review 报告](./review-v1-industry-benchmark.md) 的全部 P0 / P1 / P2 改进项），统一定义了 **四大核心状态机** 的协同关系、通用数据上下文 `ExperimentContext`、**强制缺失信息/数据反馈节点（Mandatory Data Gate）** 规范以及全局默认阈值。

各模块的完整状态转移、全量用户路径、数学公式路由与问题码枚举详见分册文档：

- **模块一**：[意图识别状态机详细设计（01-intent-fsm.md）](./01-intent-fsm.md)
- **模块二**：[实验设计状态机详细设计（02-design-fsm.md）](./02-design-fsm.md)
- **模块三**：[统计学计算状态机详细设计（03-stat-calc-fsm.md）](./03-stat-calc-fsm.md) — 含指标类型 × 样本量 × 分布公式路由、相对 CI、多重对比、多因素交互、比率型 CUPED、GST/mSPRT 与聚类/Switchback
- **模块四**：[问题诊断状态机详细设计（04-diagnostics-fsm.md）](./04-diagnostics-fsm.md) — 含分段放量 SRM、分层数据门禁、硬/软护栏、MVE、触发稀释、Twyman 定律与跨层交互

---

## 1. 核心设计原则

1. **确定性优先（Deterministic-First）**：所有意图路由、信息完备性校验、统计公式选择、多重检验校正、异常阈值判定与根因定位均由确定性有限状态机（FSM）驱动，保证相同输入与数据必然产出一致结论，可复现、可审计、零幻觉。
2. **LLM 与 FSM 职责解耦**：
   - **LLM 层**：仅负责自然语言与非结构化文档的槽位抽取，以及最终结构化结论的可读性润色。
   - **FSM 层**：负责全部状态流转、守卫条件（Guard）、数学计算调用、问题码归类与终态决策。
3. **双模式输入统一归一化**：无论用户通过**手动上传**（CSV/Excel/JSON/文档）还是**开放接入外部实验平台**（如 `open-ab-platform`、自建或第三方平台）输入数据，均先归一化为统一的 `ExperimentContext`，并显式标注数据粒度（`AGGREGATED | ROW_LEVEL`）与爬虫清洗状态（`bot_filtered`）。
4. **缺失信息/数据强制反馈（Mandatory Data Gate）**：在**意图入口、实验设计、统计学计算、问题诊断**四大模块中，均将“数据完备性门禁”固化为显式状态节点。缺少必需信息或数据时**禁止静默跳过或脑补默认值**，必须进入 `F_MISSING_DATA_FEEDBACK` 明确反馈给用户，并支持通过 `resume_token` 补数后断点恢复；连续追问超 `max_clarify_turns = 3` 时进入 `F_ABORT_INCOMPLETE_INPUT` 安全终止。

---

## 2. 四大状态机端到端协同总图

```mermaid
flowchart LR
    IN["统一输入层<br/>手动上传 / 外部实验平台开放接入"]
    CTX["归一化上下文<br/>ExperimentContext<br/>(含 data_granularity / ramp_schedule)"]

    M1["模块一<br/>意图识别状态机<br/>(01-intent-fsm)"]
    M2["模块二<br/>实验设计状态机<br/>(02-design-fsm)"]
    M3["模块三<br/>统计学计算状态机<br/>(03-stat-calc-fsm)"]
    M4["模块四<br/>问题诊断状态机<br/>(04-diagnostics-fsm)"]

    GATE(["强制缺失反馈终态<br/>F_MISSING_DATA_FEEDBACK<br/>(下发 resume_token)"])
    ABORT(["安全终止终态<br/>F_ABORT_INCOMPLETE_INPUT<br/>(超最大补数轮次)"])

    IN --> CTX --> M1

    M1 -->|INTENT_DESIGN| M2
    M1 -->|INTENT_STAT_CALC| M3
    M1 -->|INTENT_DIAGNOSE| M4

    M2 -.->|样本量/周期/DEFF计算| M3
    M4 -.->|分段SRM/P值/CI/功效/交互/校正| M3
    M4 -.->|无效果闭环迭代| M2

    M1 -->|S4 缺数| GATE
    M2 -->|E1/E4 缺数| GATE
    M3 -->|C0/C2/C3 缺数或粒度不足| GATE
    M4 -->|D0/D3/D5 缺数| GATE

    GATE -.->|用户补充信息或接入数据后断点恢复| M1
    GATE -->|turn > max_clarify_turns| ABORT
```

---

## 3. 统一数据上下文（`ExperimentContext`，v1.1）

```yaml
ExperimentContext:
  source_type: manual_upload | external_platform | text_only
  data_granularity: AGGREGATED | ROW_LEVEL
  bot_filtered: true | false | unknown
  experiment_id: string | null
  is_aa_test: boolean                   # true 时自动路由至 DIAG_AA_PLATFORM_VERIFY 模式
  stage: DRAFT | RUNNING | ENDED | UNKNOWN
  topology: TOPO_2ARM | TOPO_MULTI_ARM | TOPO_FACTORIAL | TOPO_MULTI_METRIC | TOPO_SEQUENTIAL | TOPO_CLUSTER | TOPO_SWITCHBACK | UNKNOWN
  layer_context:
    domain_id: string | null
    layer_id: string | null
    hash_salt: string | null
    bucket_reused_without_resalt: boolean | unknown
    overlapping_exp_ids: [string]
  ramp_schedule:
    - stage_id: string
      start_date: string
      end_date: string
      expected_ratio: map<group, number>
  design_spec:
    hypothesis: string | null
    primary_metrics: [string]
    guardrail_specs:
      - metric: string
        kind: hard | soft
        non_inferiority_margin: number | null
    decision_rule: any_win | all_win | exploratory | null
    baseline_values: map<string, { value, std, delta_var }>
    mde: number | null
    mve: number | null                  # 业务最小可行效应（Practical Significance）
    alpha: number | null
    power: number | null
    unit_type: string | null            # user_id / device_id / cluster_id / switchback_slot
    expected_ratio: map<group, number>
    trigger_spec: { expected_trigger_rate, counterfactual_logged }
    factors: list<{ name, levels }> | null
    planned_duration_days: number | null
    daily_traffic: number | null
  stat_request:
    calc_scope: [lift, p_value, ci, srm, sample_size, power, cuped, multiple_testing, interaction, quantile, sequential]
    estimand: mean | rank_shift | quantile | ratio
    alternative: two_sided | greater | less | null
    confidence_level: number | null
    monitoring_mode: fixed | discrete_gst | continuous_msprt
    correction_method: holm | bonferroni | bh_fdr | dunnett | games_howell | tukey | none | null
  runtime_data:
    groups: map<group, { sample_size, ratio_actual, trigger_sample_size }>
    metrics: map<metric_name, {
      metric_type: proportion | mean | ratio | quantile | null,
      cells: map<group_or_factor_cell, {
        n, x, mean, variance, skewness, top_share, zero_ratio,
        numerator_mean, numerator_var, denominator_mean, denominator_var, cov_xy,
        cov_pre_mean, cov_pre_var, cov_post_pre, raw_or_quantiles
      }>
    }>
    triggered_metrics: map<metric_name, object> | null
    time_series: list<{ date, stage_id, group, sample_size, metric_values }> | null
    segments: list<{ dim_name, dim_value, group, sample_size, metric_values }> | null
    pre_period_or_aa: map<metric_name, { p_value, diff }> | null
    crossover_rate: number | null
```

---

## 4. 强制缺失信息/数据反馈节点规范（`F_MISSING_DATA_FEEDBACK`）

每个模块均在关键执行节点前强制插入 `*_DATA_GATE`：

- **Hard Missing（必需信息/数据/粒度缺失）**：立即阻断执行并转移至 `F_MISSING_DATA_FEEDBACK`，输出标准化反馈结构：
  ```yaml
  MissingDataFeedback:
    blocked_module: INTENT | DESIGN | STAT_CALC | DIAGNOSE
    blocked_node: string                # 如 C3_DATA_GATE / D0_DATA_GATE_AND_PREFLIGHT
    clarify_turn: integer               # 当前追问轮次（上限 max_clarify_turns=3）
    missing_required:
      - field: string                   # 精确字段路径或粒度要求
        reason: string                  # 为什么需要该字段（关联具体公式或检查项）
        how_to_provide: string          # 手动上传模板说明 或 外部实验平台需开放字段
    missing_optional:
      - field: string
        impact: string                  # 缺失该字段将跳过哪些检查/能力
    resume_token: string                # 补数后直接从原阻塞节点恢复
  ```
- **Soft Missing（非强制增强数据缺失）**：
  - 若用户显式请求了依赖该数据的能力（如明确要求“归因下钻”但缺切片数据、要求“算 CUPED”但缺实验前协变量），自动升级为 **Hard Missing** 强制阻断反馈。
  - 若用户未显式请求，则在最终报告中强制输出 `missing_optional` 清单，告知跳过的检查项及补充方式。
- **超限终止**：当 `clarify_turn > max_clarify_turns (3)` 时，强制转移至 `F_ABORT_INCOMPLETE_INPUT`，安全终止并输出已收集上下文摘要。

---

## 5. 全局可配置阈值清单（v1.1）

| 参数名 | 默认值 | 所属模块 | 说明 |
| :--- | :--- | :--- | :--- |
| `min_sample_normal_approx` | `30` | 统计 / 诊断 | 大样本正态/t 近似与小样本精确检验分界值 |
| `min_expected_cell_count` | `5` | 统计 | 二项转化率 Z 检验与 Fisher 精确检验的期望频数分界值 |
| `extreme_proportion_bounds` | `[0.01, 0.99]` | 统计 | Wald CI 与 Newcombe-Wilson Score CI 的切换边界 |
| `heavy_tail_skewness` | `2.0` | 统计 / 诊断 | 连续指标重尾判定偏度阈值 |
| `outlier_top_share_threshold` | `0.30` | 统计 / 诊断 | Top 0.1% 样本贡献占比离群预警阈值 |
| `zero_inflation_threshold` | `0.90` | 统计 | 触发 Hurdle 两部模型拆解的零值占比阈值 |
| `quantile_asymptotic_min_n` | `500` | 统计 | 分位数渐近检验与 Bootstrap 的样本量分界值 |
| `cluster_asymptotic_min_g` | `20` | 统计 | 聚类实验 CR2 渐近检验与精确置换检验的聚类数分界 |
| `switchback_asymptotic_min_t` | `30` | 统计 | Switchback HAC 与精确随机化推断的时间片分界 |
| `srm_alpha` | `0.001` | 统计 / 诊断 | SRM 卡方检验显著性阈值 |
| `aa_bias_alpha` | `0.01` | 诊断 | 实验前 / A/A 偏差检验阈值 |
| `cross_layer_inter_alpha` | `0.01` | 诊断 | Google 跨层重叠实验交互检验显著性阈值 |
| `max_crossover_rate` | `0.005` | 诊断 | 最大允许串组污染率 |
| `low_trigger_rate_threshold` | `0.20` | 设计 / 诊断 | 低触发率反事实埋点与效应稀释判定阈值 |
| `twyman_z_threshold` | `10.0` | 诊断 | Twyman 定律异常大幅度提升拦截的 Z 值阈值 |
| `twyman_mde_multiplier` | `5.0` | 诊断 | Twyman 定律异常提升相对 MDE 的倍数阈值 |
| `default_alpha` | `0.05` | 全部 | 默认显著性水平（需在设计/计算门禁确认） |
| `default_power` | `0.80` | 设计 / 诊断 | 默认最低统计功效 |
| `min_cycle_days` | `7` | 设计 / 诊断 | 完整自然周期最小天数 |
| `localized_contribution_threshold` | `0.70` | 诊断 | 单一切片异常贡献占比定位阈值 |
| `max_clarify_turns` | `3` | 意图 | 澄清与补数最大连续轮次 |

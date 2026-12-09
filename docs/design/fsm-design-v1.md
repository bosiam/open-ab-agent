# open-ab-agent 核心状态机总体设计方案（v1.2）

本文档是 `open-ab-agent` 确定性状态机架构的总览与导航（已合入 [业界论文与最佳实践 Review 报告](./review-v1-industry-benchmark.md) 的全部 P0 / P1 / P2 改进项，并在 **v1.2** 全面补齐 **Holdout 长期保留组、Reverse Experiment 推全后反转桶、Reversal / Counter-test A/B 对调验证、Switchback 完整四步法及滞后指标满窗 Cohort 右删失门禁**），统一定义了 **四大核心状态机** 的协同关系、通用数据上下文 `ExperimentContext`、**强制缺失信息/数据反馈节点（Mandatory Data Gate）** 规范以及全局默认阈值。

各模块的完整状态转移、全量用户路径、数学公式路由与问题码枚举详见分册文档：

- **模块一**：[意图识别状态机详细设计（01-intent-fsm.md）](./01-intent-fsm.md) — 含 Holdout/反转桶周期复盘子意图与 `CHECKPOINT_AUDIT` 隐式推断
- **模块二**：[实验设计状态机详细设计（02-design-fsm.md）](./02-design-fsm.md) — 瘦身聚焦「自动查数可行性估算（`DESIGN_FEASIBILITY`）」与「平台草稿上线前自动体检（`DESIGN_PRELAUNCH_AUDIT`，`DR01–DR12`）」两大高价值场景
- **模块三**：[统计学计算状态机详细设计（03-stat-calc-fsm.md）](./03-stat-calc-fsm.md) — 含指标类型 × 样本量 × 分布公式路由、相对 CI、多重对比、多因素交互、比率型 CUPED、GST/mSPRT、满窗 Cohort 右删失门禁、Reversal 两阶段检验与聚类/Switchback（含 Burn-in 与 $W_{t-1}$ 残留检验）
- **模块四**：[问题诊断状态机详细设计（04-diagnostics-fsm.md）](./04-diagnostics-fsm.md) — 含五大诊断子模式（新增 `DIAG_HOLDOUT_AUDIT` 与 `DIAG_REVERSE_MONITOR`）、分段放量 SRM、分层数据门禁、硬/软护栏、MVE、触发稀释、Twyman 定律、跨层交互及 Holdout/Switchback/Reversal 专属诊断码

---

## 1. 核心设计原则

1. **确定性优先（Deterministic-First）**：所有意图路由、信息完备性校验、统计公式选择、多重检验校正、异常阈值判定与根因定位均由确定性有限状态机（FSM）驱动，保证相同输入与数据必然产出一致结论，可复现、可审计、零幻觉。
2. **LLM 与 FSM 职责解耦**：
   - **LLM 层**：仅负责自然语言与非结构化文档的槽位抽取，以及最终结构化结论的可读性润色。
   - **FSM 层**：负责全部状态流转、守卫条件（Guard）、数学计算调用、问题码归类与终态决策。
3. **双模式输入统一归一化**：无论用户通过**手动上传**（CSV/Excel/JSON/文档）还是**开放接入外部实验平台**（如 `open-ab-platform`、自建或第三方平台）输入数据，均先归一化为统一的 `ExperimentContext`，并显式标注数据粒度（`AGGREGATED | ROW_LEVEL`）与爬虫清洗状态（`bot_filtered`）。
4. **缺失信息/数据强制反馈（Mandatory Data Gate）**：在**意图入口、实验设计、统计学计算、问题诊断**四大模块中，均将“数据完备性门禁”固化为显式状态节点。缺少必需信息或数据时**禁止静默跳过或脑补默认值**，必须进入 `F_MISSING_DATA_FEEDBACK` 明确反馈给用户，并支持通过 `resume_token` 补数后断点恢复；连续追问超 `max_clarify_turns = 3` 时进入 `F_ABORT_INCOMPLETE_INPUT` 安全终止。

### 1.1 节点执行模型、决策依据与单节点确定性规范

为保证所有状态机图可逐节点 Review、可单测验证、可复现，全系统所有节点遵循统一契约：

- **四类节点分工**：
  1. **门禁节点**（`S4/E1/C3/D0/D3_GATE/D5_GATE`）：纯 Python 校验必需字段、数据粒度与滞后满窗 Cohort，缺项即触发 `interrupt()` 阻断并下发 `resume_token`。
  2. **纯规则判定节点**（`E2/E3/E5`、`C1/C2/C4/C5`、`D0a/D1a/D2/D4/D4a/D5/D6`）：**零 LLM**，只做阈值比对、优先级查表与问题码打标（`DR*` / `E*` / `O*` / `AA*`）。
  3. **纯数学计算节点**（`E4`、`C6/C7`、`D1` SRM、`D4` 复算）：**零 LLM**，调用 `stats/` 纯 Python 函数执行确定性数值计算。
  4. **受限边界节点（全链路仅 2 处碰 LLM）**：入口 `SlotExtractor`（未提及数值强制填 `null` 交由门禁拦截）与终态后 `ReportNarrator`（经 `NumericFidelityChecker` 校验，发现任意数值/问题码篡改即回退 Jinja2 模板）。
- **决策与流转依据**：节点执行后仅向 `GraphState` 写入结构化状态增量，下游路由全部由**纯 Python 确定性条件边（Guard Function）**按门禁布尔值、阈值表或严格优先级表决定跳转，**严禁 LLM ReAct 自由决策路径**。
- **四类显式依赖数据**：① `ExperimentContext`（业务输入与运行数据）；② `MetricSpec` & `DomainPack`（来自 `MetricCatalogProvider` 的指标类型/别名/单位/护栏/滞后窗口）；③ `GlobalThresholds`（第 5 节 27 项可配置阈值）；④ `GraphState` 中间态（前序节点写回的 `findings` / `stat_results` / `clarify_turn`）。
- **单节点确定性 6 条硬约束**：① 核心包物理隔离 LLM SDK；② 纯函数无外部副作用（不读系统时钟/随机网络，时间窗以数据字段为准）；③ 重采样统一用 `PCG64` + `SHA256(experiment_id:metric_name:path_id)` 派生固定种子；④ 缺数/非法值零静默兜底；⑤ 多分支条件互斥且按固定优先级求值；⑥ 由 L1 Golden Oracle（`< 1e-6`）与 L4 幂等/对称测试（连跑 10 次 bit-level 一致）持续门禁。

---

## 2. 四大状态机端到端协同总图

```mermaid
flowchart LR
    IN["统一输入层<br/>手动上传 / 外部实验平台接入"]
    CTX["标准化实验上下文<br/>含数据粒度 / 放量计划 / 保留组配置"]

    M1["模块一<br/>意图识别与入口门禁"]
    M2["模块二<br/>查数估算与草稿体检"]
    M3["模块三<br/>统计学确定性计算内核"]
    M4["模块四<br/>实验问题分层诊断"]

    GATE(["缺数阻断反馈<br/>下发断点恢复凭证"])
    ABORT(["安全终止<br/>连续补数超过3轮"])

    IN --> CTX --> M1

    M1 -->|可行性估算 / 草稿体检| M2
    M1 -->|统计学计算| M3
    M1 -->|实验诊断与决策| M4

    M2 -.->|样本量 / 周期 / 小桶功效| M3
    M4 -.->|分段SRM / P值 / CI / 残留检验| M3
    M4 -.->|无效果闭环迭代| M2

    M1 -->|入口缺数| GATE
    M2 -->|缺基线或无草稿| GATE
    M3 -->|缺字段或粒度不足| GATE
    M4 -->|缺核心或切片数据| GATE

    GATE -.->|补数后断点恢复| M1
    GATE -->|超过最大补数轮次| ABORT
```

### 2.1 总图节点说明

| 中文节点名 | 工程标识 | 核心职责与流转说明 |
| :--- | :--- | :--- |
| 统一输入层 | `IN` | 接收用户自然语言、手动上传文件（CSV/Excel/JSON/MD）或外部实验平台 ID |
| 标准化实验上下文 | `CTX` | 将异构输入统一转换为强类型 `ExperimentContext`，标注数据粒度、爬虫状态、放量计划等 |
| 意图识别与入口门禁 | `M1` | 负责断点恢复、数据加载与脏列名确认、意图判定及入口最小信息门禁 |
| 查数估算与草稿体检 | `M2` | 聚焦“自动查数算样本量/周期 + 历史高敏受众推荐”与“平台草稿上线前自动体检” |
| 统计学确定性计算内核 | `M3` | 既可独立调用，也被设计与诊断模块调用，执行精确公式路由与纯数学计算 |
| 实验问题分层诊断 | `M4` | 按 5 大诊断子模式逐层执行门禁、随机化、有效性、趋势、指标评估、切片归因与终态决策 |
| 缺数阻断反馈 | `F_MISSING_DATA_FEEDBACK` | 任一模块缺少必需字段、明细粒度或满窗数据时强制阻断，输出缺失清单并下发恢复凭证 |
| 安全终止 | `F_ABORT_INCOMPLETE_INPUT` | 连续补数超过 3 轮仍缺必需项时安全终止，输出已收集摘要，严禁编造数据 |

---

## 3. 统一数据上下文（`ExperimentContext`，v1.2）

```yaml
ExperimentContext:
  source_type: manual_upload | external_platform | text_only
  data_granularity: AGGREGATED | ROW_LEVEL
  bot_filtered: true | false | unknown
  experiment_id: string | null
  is_aa_test: boolean                   # true 时自动路由至 DIAG_AA_PLATFORM_VERIFY 模式
  stage: DRAFT | RUNNING | CHECKPOINT_AUDIT | ENDED | UNKNOWN
                                        # CHECKPOINT_AUDIT 用于长期 Holdout / Reverse 周期复盘
  topology: TOPO_2ARM | TOPO_MULTI_ARM | TOPO_FACTORIAL | TOPO_MULTI_METRIC
          | TOPO_SEQUENTIAL | TOPO_CLUSTER | TOPO_SWITCHBACK
          | TOPO_HOLDOUT_GLOBAL | TOPO_HOLDOUT_EXP | TOPO_REVERSE_EXP | TOPO_REVERSAL_TEST
          | UNKNOWN
  layer_context:
    domain_id: string | null
    layer_id: string | null
    hash_salt: string | null
    bucket_reused_without_resalt: boolean | unknown
    overlapping_exp_ids: [string]
  holdout_spec:
    holdout_type: global_domain | feature_line | experiment_level | geo_time | reverse_bucket | reversal_countertest | null
    holdout_ratio: number | null                      # 建议区间 0.01 ~ 0.05
    isolation_mode: baseline_domain | layer_skip_route | orthogonal_layer | null
    excluded_scope: [string]                          # 被 Holdout 屏蔽的业务线 / 层 / 实验 ID
    baseline_evolution_policy: frozen | rolling_shipped_baseline | null
    fallback_verified: boolean | unknown              # 超时/缺配置兜底是否严格指向 Baseline
    holdout_flag_logged: boolean | unknown            # 曝光/点击/转化全链路是否透传 holdout_flag
    leakage_risk_flag: boolean | unknown              # 是否存在模型训练/实时特征/榜单/预算池泄漏风险
    id_mapping_continuous: boolean | unknown          # 未登录切登录态 ID 映射在长周期内是否连续
    planned_checkpoints_days: [integer]               # 周期复盘节点，如 [14, 30, 60, 90]
    shipped_sub_exp_expected_sum: number | null       # 同期已推全子实验预期收益之和（用于叠加衰减 E409 检查）
  switchback_spec:
    spatial_unit: string | null                       # 如 region_id / city_id / ad_pool_id
    block_duration_min: integer | null                # 时间片时长（分钟）
    burn_in_min: integer | null                       # 开头缓冲/丢弃窗口时长（分钟）
    burn_in_applied: boolean | unknown                # 数据是否已剔除 Burn-in 过渡期
    allocation_scheme: randomized | stratified_randomized | alternating | null
    time_fixed_effect_key: string | null              # 如 hour_of_day / day_of_week
  reversal_spec:
    phase: phase_1 | phase_2_swapped | both_completed | null
    washout_days: integer | null                      # A/B 对调切换过渡期剔除天数
    phase1_direction: positive | neutral | negative | null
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
    calc_scope: [lift, p_value, ci, srm, sample_size, power, cuped, multiple_testing, interaction, quantile, sequential, carryover_check]
    estimand: mean | rank_shift | quantile | ratio
    alternative: two_sided | greater | less | null
    confidence_level: number | null
    monitoring_mode: fixed | discrete_gst | continuous_msprt
    correction_method: holm | bonferroni | bh_fdr | dunnett | games_howell | tukey | none | null
  runtime_data:
    groups: map<group, {
      arm_role: control | treatment | holdout_baseline | active_iteration | new_shipped | reverse_old_bucket | null,
      sample_size, ratio_actual, trigger_sample_size,
      n_enrolled, n_matured, right_censored_rate,
      attrition_rate, retained_baseline_p
    }>
    metrics: map<metric_name, {
      metric_type: proportion | mean | ratio | quantile | null,
      cohort_window_days: integer | null,             # 滞后指标成熟窗口（如 D14=14, D30/LTV30=30）
      censoring_handled: boolean | unknown,           # 是否已按 entry_date <= end_date - W 完成满窗过滤
      cells: map<group_or_factor_cell, {
        n, x, mean, variance, skewness, top_share, zero_ratio,
        numerator_mean, numerator_var, denominator_mean, denominator_var, cov_xy,
        cov_pre_mean, cov_pre_var, cov_post_pre, raw_or_quantiles
      }>,
      switchback_blocks: list<{
        block_id, spatial_unit, time_order, time_fixed_effect_val,
        treatment_w, lag1_treatment_w, pre_baseline_x, metric_value
      }> | null,
      reversal_phases: {
        phase_1: map<group, object>,
        phase_2_swapped: map<group, object>
      } | null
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
      - field: string                   # 精确字段路径或粒度/满窗 Cohort 要求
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

## 5. 全局可配置阈值清单（v1.2，共 27 项）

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
| `holdout_ratio_bounds` | `[0.01, 0.05]` | 设计 / 诊断 | 全局/业务线 Holdout 与反转桶推荐流量比例区间（超出 `[0.005, 0.10]` 触发高风险告警） |
| `max_right_censored_rate` | `0.0` | 统计 / 诊断 | 滞后指标（`cohort_window_days > 0`）最大允许未满窗右删失比例，v1.2 默认严格 0 容忍 |
| `attrition_diff_alpha` | `0.01` | 诊断 | 长期 Holdout/反转桶组间流失率或留存用户期初基线平衡性检验阈值 |
| `switchback_carryover_alpha` | `0.05` | 统计 / 诊断 | Switchback 滞后一期状态 $W_{t-1}$ 残留效应显著性拦截阈值 |
| `additivity_gap_ratio` | `0.50` | 诊断 | 全局 Holdout 实测累计增量 / 同期已推全子实验预期加总 `< 0.50` 触发 `E409` 叠加衰减预警 |
| `min_holdout_checkpoint_days` | `14` | 设计 / 诊断 | 长期 Holdout / Reverse Experiment 建议首次滞后指标复盘最小天数 |

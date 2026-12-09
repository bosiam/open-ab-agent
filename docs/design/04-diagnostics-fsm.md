# 模块四：问题诊断状态机详细设计（Experiment Diagnostics FSM，v1.2）

本文档完整细化 `open-ab-agent` 问题诊断模块的**五大诊断子模式（常规运行中巡检 / 已完成验收对账 / 平台 A/A 校验 / 长期 Holdout 周期复盘 / 推全后反转桶监控）、分层诊断流水线、灰度放量分段 SRM 与阶段分层汇总、滞后指标满窗 Cohort 删失门禁（`E006`）、硬/软护栏区分与业务显著性（MVE）、触发稀释诊断、Twyman 定律拦截、Google 跨层重叠交互诊断、Holdout 污染与流失诊断、Switchback 残留检验、Reversal 对调一致性校验及终态决策矩阵**。

---

## 1. 分层诊断架构、五类诊断子模式与双运行模式

### 1.1 确定性诊断子模式（`D0a_MODE_RESOLVE`）

进入诊断状态机后，首先依据实验生命周期 `stage`、`is_aa_test` 与 `topology` 确定性锁定子模式，避免“运行中冒烟”“已完成验收”“A/A 校验”“长期 Holdout 复盘”与“推全后反转桶监控”混用规则导致终态语义错配：

| 子模式 | 触发条件 | 核心规则差异与专属终态语义 |
| :--- | :--- | :--- |
| **`DIAG_RUNNING_GUARD`**<br>（常规运行中巡检 / 冒烟测试） | `stage == RUNNING` 且 `is_aa_test == false` 且非 Holdout/Reverse 拓扑 | 1. 放宽 `< 24h` 阻断，允许上线 1~2 小时即执行早期冒烟（查曝光为 0、口径越界、早期 SRM、串组）；<br>2. 硬护栏（Crash/ANR）劣化立即触发 `F_ROLLBACK_IMMEDIATELY`；<br>3. 不把样本/周期未满当异常，查看显著性时强制走序贯检验（GST/mSPRT），禁止无条件输出 `F_SHIP_RECOMMENDED` |
| **`DIAG_ENDED_AUDIT`**<br>（常规已完成验收与平台对账） | `stage == ENDED` 且 `is_aa_test == false` 且非 Holdout/Reverse 拓扑 | 1. 完整执行 `D0 → D6` 全链路诊断；<br>2. 若外部平台同时返回了其自算的 `p_value / lift / ci` 与底层统计量，执行 **平台报表对账（`E005`）**，核验平台计算引擎是否准确 |
| **`DIAG_AA_PLATFORM_VERIFY`**<br>（平台 A/A 校验测试） | `is_aa_test == true`（无论 `RUNNING` 或 `ENDED`） | **反向终态语义**：A/A 实验预期所有指标无显著差异且多指标 P 值服从 `Uniform(0,1)`；命中 SRM、显著指标比例异常偏高或 KS 均匀性检验失败 → 进入 `D4a_AA_ROOT_CAUSE` 并输出 **`F_PLATFORM_DEFECT_DETECTED`**（`AA06` 走 `F_HOLD_AND_OBSERVE`），全部通过 → 输出 **`F_PLATFORM_HEALTHY`** |
| **`DIAG_HOLDOUT_AUDIT`**<br>（长期 Holdout 周期复盘，v1.2 新增） | `topology ∈ {TOPO_HOLDOUT_GLOBAL, TOPO_HOLDOUT_EXP}`（`stage == CHECKPOINT_AUDIT` 或 `ENDED`） | 1. **禁止输出 `F_SHIP_RECOMMENDED`**（业务线迭代已上线，Holdout 本身是不上线的基线池）；<br>2. 豁免常规 `E202_PEEKING_RISK`（按预设 Checkpoint 定期复盘属正常行为），强制执行 `E006` 满窗 Cohort 检查、`E101e` 比例漂移、`E104` 长期流失偏差、`E105` 基线污染与 `E409` 叠加衰减检验；<br>3. 专属终态：累计收益成立且护栏健康 → **`F_HOLDOUT_VALIDATED_REFRESH`**（沉淀阶段成果并按策略滚动刷新基线）；无累计净增量或叠加严重衰减 → **`F_HOLDOUT_NO_CUMULATIVE_GAIN`**；滞后护栏显著恶化 → **`F_ROLLBACK_IMMEDIATELY`** |
| **`DIAG_REVERSE_MONITOR`**<br>（推全后反转桶长期监控，v1.2 新增） | `topology == TOPO_REVERSE_EXP` | 1. 锁定 `arm_role` 方向为 `new_shipped - reverse_old_bucket`，防符号反转；<br>2. 重点监控滞后护栏非劣效边界与新奇效应消退；<br>3. 专属终态：跑满滞后观察窗且核心稳健、护栏通过 → **`F_REVERSE_CONFIRMED_CLOSE_BUCKET`**（建议关闭反转桶回收 1%～5% 流量）；滞后护栏越界或生态反噬 → **`F_ROLLBACK_IMMEDIATELY`**；观察窗未满或功效不足 → **`F_HOLD_AND_OBSERVE`** |

### 1.2 双运行模式

- **`SHORT_CIRCUIT`（默认）**：在 `D0` 或 `D1` 命中 `BLOCKED / CRITICAL`（如核心字段缺失、右删失未处理、SRM、严重串组、Holdout 污染）时立即短路，防止误读脏数据的 P 值。
- **`FULL_SCAN`（用户显式要求）**：继续跑完后续层，但所有下游结论强制标记 `reliability = COMPROMISED`。

---

## 2. 全路径状态转移图

```mermaid
flowchart TD
    D0a["锁定诊断子模式<br/>运行巡检 / 已完成对账 / A-A校验 / 保留组复盘 / 反转桶监控"]
    D0["核心数据门禁与预检<br/>字段完备 / 满窗对齐 / 口径合法 / 平台报表复算对账"]
    D1["随机化与数据污染校验<br/>分段或全局SRM / 串组 / 长期流失 / 保留组污染 / 周期共振"]
    D1a["SRM根因细分<br/>局部端版本 / 触发偏差 / 突发日期 / 全局配置 / 比例漂移"]
    D2["统计有效性校验<br/>功效 / 早停 / 自然周期 / 重尾离群 / 多重校正"]
    D3_GATE["分天或时间片数据门禁"]
    D3["时间稳定性与残留诊断<br/>新奇效应 / 学习效应 / 外部冲击 / 未收敛 / 时空交错残留"]
    D4["指标评估与规则矩阵<br/>阶段分层 / 方向锁定 / 硬软护栏 / 业务显著性 / 稀释 / 异常拦截"]
    D4a["A-A异常根因拆解<br/>分流Bug / 旧桶残留 / 公式误用 / 离群爬虫 / 埋点不对称 / 正常随机"]
    D5_GATE["多维切片与跨层数据门禁"]
    D5["多维归因与跨层诊断<br/>局部故障 / 辛普森悖论 / 人群异质性 / 跨层实验交互"]
    D6["终态综合决策<br/>按子模式优先级映射唯一结论与动作提案"]

    F_MISS(["缺数阻断反馈<br/>缺核心字段/满窗数据或归因切片"])
    F_INV(["实验无效需修复<br/>禁止采信决策"])
    F_RB(["建议立即终止或回滚"])
    F_HOLD(["建议继续观察或先排查"])
    F_TRADE(["建议业务权衡或定向放量"])
    F_SHIP(["建议推全上线"])
    F_CLOSE(["无显著收益: 关闭并迭代"])
    F_AA_OK(["A-A通过: 平台健康"])
    F_AA_BAD(["A-A失败: 平台存在系统偏差"])
    F_H_OK(["保留组收益成立: 沉淀并刷新基线"])
    F_H_NO(["保留组无累计增量: 复盘历史迭代"])
    F_R_OK(["反转桶滞后通过: 关闭并回收流量"])

    D0a --> D0
    D0 -->|"缺核心字段或滞后未满窗"| F_MISS
    D0 -->|"样本不足/口径越界/时间错位/平台对账偏差"| F_INV
    D0 -->|"预检通过"| D1

    D1 -->|"命中SRM"| D1a
    D1a -->|"A-A校验模式"| F_AA_BAD
    D1a -->|"默认短路模式"| F_INV
    D1a -->|"全量扫描模式: 标红可信度"| D2
    D1 -->|"严重串组或保留组污染"| F_INV
    D1 -->|"通过或仅轻度警告"| D2

    D2 --> D3_GATE
    D3_GATE -->|"有分天或时间片数据"| D3
    D3_GATE -->|"缺分天数据且用户要求查趋势"| F_MISS
    D3_GATE -->|"缺分天数据(非强制): 记录提示"| D4
    D3 --> D4

    D4 -->|"A-A模式命中异常"| D4a
    D4a -->|"确认平台缺陷"| F_AA_BAD
    D4a -->|"疑似5%正常随机波动"| F_HOLD
    D4 -->|"A-A模式全部通过"| F_AA_OK
    D4 -->|"负向/冲突/无效果或要求归因"| D5_GATE
    D4 -->|"清晰结论且无需下钻"| D6

    D5_GATE -->|"有切片或跨层数据"| D5
    D5_GATE -->|"缺切片数据且用户要求定位原因"| F_MISS
    D5_GATE -->|"缺切片数据(非强制): 记录提示"| D6
    D5 --> D6

    D6 --> F_RB
    D6 --> F_HOLD
    D6 --> F_TRADE
    D6 --> F_SHIP
    D6 --> F_CLOSE
    D6 --> F_H_OK
    D6 --> F_H_NO
    D6 --> F_R_OK
```

### 2.1 逐节点可 Review 规格总表（Node Contract Matrix）

> 所有节点均**零 LLM 依赖**，严格按因果层级从底向上排查，支持「默认短路」与「全量扫描（标红可信度）」双模式。

| 中文节点名 | 类型 & 确定性 | 依赖输入字段 | 确定性决策 / 计算逻辑 | 写回产物 | 出边路由条件 | 工程标识 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **锁定诊断子模式** | 纯规则（零 LLM） | `stage`, `is_aa_test`, `topology` | 锁定 5 大子模式：运行巡检 / 已完成对账 / A-A 校验 / 保留组复盘 / 反转桶监控 | `diag_mode` | 无条件 → 核心数据门禁与预检 | `D0a_MODE_RESOLVE` |
| **核心数据门禁与预检** | 门禁 + 复算（零 LLM） | `runtime_data`, `MetricSpec`, 平台自算报表 | 校验字段完备、滞后满窗去删失、样本量、时间窗、口径合法性及外部平台报表独立复算对账 | `preflight_findings`, `missing_required` | 缺字段/未满窗 → 缺数阻断；硬伤/对账偏差 → 实验无效；否则 → 随机化校验 | `D0_DATA_GATE_AND_PREFLIGHT` |
| **随机化与数据污染校验** | 纯数学 + 规则（零 LLM） | `groups`, `ramp_schedule`, `pre_period_or_aa`, `crossover_rate`, 平台层交集、时间片序列 | 灰度放量走分段 SRM 否则全局 SRM；校验串组、长期流失、平台实测保留组污染与时间片周期共振 | `randomization_findings`, `use_stage_stratified` | 命中 SRM → SRM 细分；严重串组/污染 → 实验无效；否则 → 统计有效性 | `D1_RANDOMIZATION_CHECK` |
| **SRM 根因细分** | 纯规则 + 数学（零 LLM） | 切片样本量、触发层样本量、分天样本量、保留组占比 | 下钻定位局部端版本、触发偏差、突发日期、全局配置或保留组比例漂移 | `srm_root_cause` | A-A 模式 → 平台偏差；默认短路 → 实验无效；全量扫描 → 统计有效性 | `D1a_SRM_SUBDIAG` |
| **统计有效性校验** | 纯数学 + 规则（零 LLM） | `runtime_data`, `planned_duration_days`, `bot_filtered`, `GlobalThresholds` | 算当前功效、查早停风险（保留组/反转桶豁免）、自然周期、离群重尾、多重校正与爬虫状态 | `validity_findings` | 无条件 → 分天数据门禁 | `D2_STATISTICAL_VALIDITY` |
| **分天或时间片数据门禁** | 门禁（零 LLM） | `time_series`, `switchback_blocks`, `require_trend_check` | 有时间数据进趋势诊断；缺且用户显式查趋势则阻断；否则记缺数提示直跳指标评估 | `missing_optional` | 有数据 → 时间稳定性；强制缺数 → 缺数阻断；否则 → 指标评估 | `D3_TIME_DATA_GATE` |
| **时间稳定性与残留诊断** | 纯数学 + 规则（零 LLM） | `time_series`, `switchback_blocks` | 识别新奇效应、学习效应、同日外部冲击、曲线未收敛及调用统计内核检验时空交错滞后残留 | `temporal_findings` | 无条件 → 指标评估与规则矩阵 | `D3_TEMPORAL_STABILITY` |
| **指标评估与规则矩阵** | 纯数学 + 规则（零 LLM） | `runtime_data`, `guardrail_specs`, `mve`, `triggered_metrics`, `arm_role` | 调用统计内核做阶段分层/方向锁定复算；评估核心×硬软护栏×业务显著性矩阵、触发稀释、异常大幅度拦截与叠加衰减 | `metric_outcomes`, `alert_findings` | A-A 异常 → A-A 根因；A-A 通过 → 平台健康；需归因 → 切片门禁；否则 → 终态决策 | `D4_METRIC_EVALUATION` |
| **A-A 异常根因拆解** | 纯规则（零 LLM） | `srm`, `bucket_reused`, 分指标假阳性分布、重尾/切片特征 | 按 1→6 优先级定位分流 Bug、旧桶残留、方差公式误用、离群爬虫、埋点不对称或 5% 正常随机波动 | `aa_root_cause`, `playbook` | 确认缺陷 → 平台存在偏差；疑似随机波动 → 继续观察 | `D4a_AA_ROOT_CAUSE` |
| **多维切片与跨层数据门禁** | 门禁（零 LLM） | `segments`, `overlapping_exp_ids`, `require_attribution` | 有切片/跨层数据进多维归因；缺且用户要求定位下跌原因则阻断；否则记缺数提示直跳终态决策 | `missing_optional` | 有数据 → 多维归因；强制缺数 → 缺数阻断；否则 → 终态决策 | `D5_SEGMENT_DATA_GATE` |
| **多维归因与跨层诊断** | 纯数学 + 规则（零 LLM） | `segments`, 同域重叠层实验数据 | 识别局部故障（贡献 > 70%）、辛普森悖论、人群异质性（自动沉淀至历史经验库）、全局均匀变化及跨层交互 | `attribution_findings` | 无条件 → 终态综合决策 | `D5_SEGMENT_ATTRIBUTION` |
| **终态综合决策** | 优先级表（零 LLM） | `diag_mode`, 全部 `findings`, `metric_outcomes` | 按第 3.7 节子模式优先级表映射唯一终态，汇总缺数提示，并在适用终态附带 `ActionProposal` | `DiagnosticReport`, `action_proposal` | 按优先级映射至对应唯一终态 | `D6_DECISION_SYNTHESIS` |

---

## 3. 逐层检查规则、强制门禁与全量问题码

### 3.1 `D0_DATA_GATE_AND_PREFLIGHT`（核心数据强制门禁、满窗 Cohort 检查、口径预检与平台报表对账）

| 问题码 | 严重度 | 确定性判定条件 | 下一状态与处理 |
| :--- | :--- | :--- | :--- |
| `E002_MISSING_KEY_FIELDS` | `MISSING` | 缺少各组样本量、预期配比、核心指标统计量（均值型缺方差、比率型缺协方差、Holdout/Reverse 缺 `arm_role` 等） | **强制进入 `F_MISSING_DATA_FEEDBACK`**，精确列出缺失字段与补充方式 |
| `E006_UNMATURED_COHORT_CENSORING` | `MISSING` | 评估滞后指标（`cohort_window_days = W > 0`，如 D14/D30 留存或 LTV30）时，数据未按满窗 Cohort 过滤（`censoring_handled != true` 或 `right_censored_rate > 0`），且无法在 `ROW_LEVEL` 自动切出有效满窗样本（或实验总时长 $\le W$ 导致 `n_matured == 0`） | **v1.2 严格简单可解释门禁**：阻断直接计算，进入 `F_MISSING_DATA_FEEDBACK`，要求上游提供 `entry_date <= end_date - W` 的满窗汇总表或含 `entry_date` 明细（并告知剩余成熟等待天数） |
| `E001_INSUFFICIENT_SAMPLE` | `BLOCKED` | 任一分组样本量 `= 0` 或 `< 30`（非小样本精确检验场景；Holdout/Reverse 按小桶样本量判定） | 进入 `F_INVALID_FIX_REQUIRED` |
| `E003_WINDOW_MISALIGNED` | `BLOCKED` | 对照组与实验组起止时间不一致；或在 `DIAG_ENDED_AUDIT` 模式下运行时长 `< 24h`（`DIAG_RUNNING_GUARD` 放行早期冒烟） | 进入 `F_INVALID_FIX_REQUIRED` |
| `E004_METRIC_SANITY_FAIL` | `BLOCKED` | 转化率/展示率 `< 0` 或 `> 1`、分母为 0、方差 `< 0`、存在 `NaN/Inf` | 进入 `F_INVALID_FIX_REQUIRED`，定位为埋点或指标计算逻辑错误 |
| `E005_PLATFORM_RECONCILE_MISMATCH` | `CRITICAL` | 外部平台同时提供了其自算的 `p_value / lift / ci` 与底层统计量，Agent 独立复算偏差超过 `reconcile_tol`（默认相对误差 `> 1e-3` 或显著性结论相反） | 进入 `F_INVALID_FIX_REQUIRED`，精准定位为**外部实验平台统计计算引擎或口径存在 Bug** |

### 3.2 `D1_RANDOMIZATION_CHECK` & `D1a_SRM_SUBDIAG`（含灰度放量分段 SRM、Holdout 污染与长期流失检查）

- **灰度放量识别**：若 `ramp_schedule` 包含多个不同配比阶段（如 Day 1–2 为 `10/90`，Day 3–7 为 `50/50`），**禁止用全周期合并样本对比最终配比**；改为对每个放量阶段分别执行卡方检验（Stage-wise SRM），任一阶段 $p < 0.001$ 才触发 `E101_SRM_DETECTED`，同时标记 `use_stage_stratified_estimator = true` 供 `D4` 使用。

| 问题码 | 严重度 | 确定性判定条件 | 根因定位与修复动作 |
| :--- | :--- | :--- | :--- |
| `E101_SRM_DETECTED` | `CRITICAL` | 全局（稳定配比）或任一放量阶段内卡方检验 `p < 0.001` | 触发 `D1a_SRM_SUBDIAG` 细分根因 |
| `E101a_SRM_LOCALIZED` | `CRITICAL` | (`D1a`) SRM 仅在特定端/版本/渠道出现，其余切片 `p >= 0.01` | 定位为特定端/版本的 SDK 崩溃、埋点丢失或配置未下发 |
| `E101b_SRM_TRIGGER_BIAS` | `CRITICAL` | (`D1a`) 分流层无 SRM，但触发/曝光层出现 SRM | 定位为策略改变了触发条件（触发偏差），需改用上游曝光分母或反事实触发 |
| `E101c_SRM_TIME_DRIFT` | `CRITICAL` | (`D1a`) 仅在特定日期突发 SRM，其余日期正常 | 定位为特定日期发布变更、未登记的配比调整或日志任务异常 |
| `E101d_SRM_GLOBAL_CONFIG` | `CRITICAL` | (`D1a`) 全维度、全时段均匀偏移（或缺少切片无法细分） | 定位为分流权重配置错误、白名单污染、层冲突或爬虫过滤不对称 |
| `E101e_HOLDOUT_RATIO_DRIFT` | `CRITICAL` | (`D1a`, v1.2 新增) Holdout / 反转桶实际占比显著偏离设定比例（如 5% → 4.2%，SRM `p < 0.001`） | 定位为配置中心超时降级误导流进新策略、网关缓存穿透或 `holdout_flag` 埋点丢失 |
| `E102_PRE_PERIOD_BIAS` | `HIGH` | 实验前历史数据或 A/A 组核心指标显著差异（`p < 0.01`） | 存在天然人群偏差或桶复用残留；建议启用 `cuped` 纠偏或换 Salt 重新分流 |
| `E103_CROSSOVER_CONTAMINATION` | `CRITICAL` | 同一分流单元命中多个分组的比例 `> 0.5%` | 串组污染导致结论失效；排查登录态切换、设备 ID 重置 |
| `E104_ATTRITION_CHURN_BIAS` | `HIGH` | (v1.2 新增) 长期实验（`≥ 14天`）中，Holdout/反转桶与对照侧的样本流失率差异显著（`p < 0.01`）或期末留存用户的期初历史基线失衡（`retained_baseline_p < 0.01`） | Cookie 清理、换机或选择性流失破坏了长期组间等价性；要求在 `D4` 启用 CUPED 纠偏并提示对流失偏差做敏感性复核 |
| `E105_HOLDOUT_BASELINE_POLLUTION` | `CRITICAL` | (v1.3 自动事实校验) **平台日志或元数据交叉校验**实际检测到 Holdout 用户命中了 `excluded_scope` 中的目标层实验，或实际生效基线版本与声明不符（不靠用户手填布尔开关触发） | Holdout 基准池不再干净，结论失效，阻断决策并输出 `F_INVALID_FIX_REQUIRED` |
| `E106_SWITCHBACK_PERIODIC_ALIASING` | `HIGH` | (v1.3 自动序列校验) **直接对 `switchback_blocks` 真实时间片序列做周期性检测**，发现其呈严格交替（`T-C-T-C`）且与昼夜/峰谷时段高度相关（不靠用户手填开关触发） | 存在周期混杂偏差风险，强制在回归中加入时段固定效应并建议后续切换分层随机化 |

### 3.3 `D2_STATISTICAL_VALIDITY`（统计有效性校验）

| 问题码 | 严重度 | 确定性判定条件 | 定位结论与动作 |
| :--- | :--- | :--- | :--- |
| `E201_UNDERPOWERED` | `MEDIUM` | 调用统计模块 `power` 算得当前统计功效 `< 0.8`（不对称 Holdout 同步检查小桶功效） | 样本量不足，自动估算还需观测天数（Holdout 场景优先推荐启用 CUPED 降方差） |
| `E202_PEEKING_RISK` | `MEDIUM` | 常规实验运行天数 `< planned_duration_days` 且未采用序贯检验（**`DIAG_HOLDOUT_AUDIT` / `DIAG_REVERSE_MONITOR` 按预设 Checkpoint 复盘时豁免此误报**） | 存在早停假阳性风险；建议切至 GST / mSPRT |
| `E203_CYCLE_INCOMPLETE` | `MEDIUM` | 常规实验运行时长 `< 7` 天；或 Holdout/反转桶首次滞后评估 `< min_holdout_checkpoint_days (14)` 天 | 未覆盖完整自然周或滞后观测周期不足 |
| `E204_OUTLIER_DISTORTION` | `HIGH` | Top 0.1% 样本贡献 `> 30%` 或偏度 $\lvert \gamma_1 \rvert > 2$ | 离群值干扰；在 `D4` 切换 Winsorized / Bootstrap 复算对比（若 `bot_filtered != true` 同步提示排查爬虫） |
| `E205_MULTIPLE_TESTING_UNCORRECTED` | `MEDIUM` | 多实验组或多核心指标未做多重校正 | 在 `D4` 强制启用 Holm-Bonferroni / Dunnett 校正后重判 |
| `E206_BOT_FILTER_UNKNOWN` | `LOW` | `bot_filtered` 为 `false` 或 `unknown` 且伴随 SRM 或重尾 | 提示核查爬虫/作弊流量清洗状态 |

### 3.4 `D3_TIME_DATA_GATE` & `D3_TEMPORAL_STABILITY`（时间趋势稳定性与 Switchback 残留检验）

- **门禁规则**：有分天数据或 Switchback 时间片序列 → 执行 `E301–E305`；无分天数据且用户显式要求趋势排查 → `F_MISSING_DATA_FEEDBACK`；否则记录 `missing_optional: time_series` 并跳转 `D4`。

| 问题码 | 严重度 | 确定性判定条件 | 定位结论与动作 |
| :--- | :--- | :--- | :--- |
| `E301_NOVELTY_EFFECT` | `HIGH` | 前期显著正向，后期日度 Lift 单调衰减且末段趋近于 0 | 新奇效应，建议延长观测（或在 `DIAG_REVERSE_MONITOR` 中重点核查长期净收益是否归零） |
| `E302_LEARNING_EFFECT` | `MEDIUM` | 前期负向，随后日度 Lift 持续回升并趋于平稳/转正 | 学习效应/习惯迁移，建议延长观测 |
| `E303_EXTERNAL_SHOCK` | `HIGH` | 对照组与实验组在同日出现同步突变（`> 3σ`） | 大促、买量渠道波动、发版或故障干扰，建议剔除异常日复算 |
| `E304_NOT_CONVERGED` | `MEDIUM` | 近 3 天累计 Lift 曲线仍剧烈震荡未收敛 | 指标尚未收敛，建议继续观察 |
| `E305_SWITCHBACK_CARRYOVER_DETECTED` | `CRITICAL` | (v1.2 新增) `TOPO_SWITCHBACK` 调用统计模块 `carryover_check` 发现滞后一期状态 $W_{t-1}$ 系数显著（`p < 0.05`） | **Burn-in 缓冲期不足或时间片切换过频**，系统持续处于过渡态；拦截直接采信主效应，输出延长 Burn-in 或扩大时间片的确定性建议 |

### 3.5 `D4_METRIC_EVALUATION`（硬/软护栏 × 核心指标 × MVE × 稀释 × Twyman × 对调一致性 × 叠加衰减）

- 若 `use_stage_stratified_estimator = true`（灰度放量实验），调用统计模块按阶段分层加权汇总，避免时间辛普森悖论。
- 若为 `TOPO_HOLDOUT_*` / `TOPO_REVERSE_EXP`，强制按 `arm_role` 锁定指标正负方向；若为 `TOPO_REVERSAL_TEST`，自动调用两阶段一致性与 2×2 Crossover 残留检验。
- **硬/软护栏分级判定**：
  - **硬护栏（Hard Guardrail，如 Crash/ANR/资损）**：任一硬护栏显著劣化 → 标记 `HARD_GUARDRAIL_FAIL`，**一票否决直接触发回滚**。
  - **软护栏（Soft Guardrail，如 D14/D30 留存/在线时长）**：若配置了非劣效边界 $\delta_{\text{NI}}$，则做单尾非劣效检验（仅越过容忍边界才判 `SOFT_GUARDRAIL_FAIL`）；未配置时按标准显著劣化判定。
- **核心指标 × 护栏矩阵与扩展告警**：

| 结果/告警码 | 判定条件 | 判定语义 |
| :--- | :--- | :--- |
| `O401_CLEAR_WIN` | 核心统计显著正向且达到 `MVE`（若已配置），硬/软护栏均通过 | 明确正向收益 |
| `O401b_STAT_SIG_BELOW_MVE` | 核心统计显著正向，但 Lift 低于业务最小可行效应 `MVE` | 统计显著但无业务落地价值，建议权衡维护成本 |
| `O402_TRADEOFF_CONFLICT` | 核心显著正向 + 硬护栏通过 + **软护栏劣化** | 收益与软护栏冲突，进入业务权衡 |
| `O403_NO_EFFECT` | 核心无显著差异 + 硬/软护栏通过 | 无显著效果（需联动检查 `E201` 与 `E407`） |
| `O404_NET_NEGATIVE` | 核心无显著差异 + 软护栏劣化 | 无收益且破坏软护栏，净负向 |
| `O405_PRIMARY_REGRESSION` | 核心显著负向 + 护栏通过 | 核心指标负向退化 |
| `O406_SEVERE_REGRESSION` | **任一硬护栏劣化**（无论核心指标正负）或（核心负向 + 软护栏劣化） | 严重劣化 / 硬护栏一票否决，立即止损 |
| `E407_EFFECT_DILUTION` | 整体 ITT 为 `O403_NO_EFFECT`，触发率 `< 20%`，但触发人群显著且无触发 SRM | **效应稀释**：策略对目标人群有效，不应误判为无效果 |
| `E408_TWYMAN_SANITY_ALERT` | 核心指标出现极端异常提升（$\lvert Z \rvert > 10$ 或 $\lvert \text{Lift} \rvert > 5 \times \text{MDE}$ 且非预期） | **Twyman 定律拦截**：高度疑似埋点双报、单位错算或爬虫异常，禁止无条件推全 |
| `E306_REVERSAL_INCONSISTENT` | (v1.2 新增) `TOPO_REVERSAL_TEST` 剔除过渡期后，Phase 1 与 Phase 2 方向相反或 Phase 2 复验不显著（且非切换残留解释） | **对调验证失败**：初轮正向疑似分流巧合或外部脉冲干扰，拦截推全 |
| `E409_ADDITIVITY_GAP` | (v1.2 新增) `DIAG_HOLDOUT_AUDIT` 中实测累计净增量 `< additivity_gap_ratio (50%) × shipped_sub_exp_expected_sum` | **叠加衰减预警**：多轮迭代存在严重的新奇效应消退、策略相互抵消或短期指标过度优化，建议复盘历史单实验评估口径 |

- **多组（`TOPO_MULTI_ARM`）与多因素（`TOPO_FACTORIAL`）扩展**：多组按校正后 P 值分别映射各组状态并输出胜出排名；多因素若交互显著则按各 Cell 组合映射并定位最优组合。

#### 3.5.1 `D4a_AA_ROOT_CAUSE`（A/A 异常根因拆解与解决路径树）

在 `DIAG_AA_PLATFORM_VERIFY` 模式下，当 A/A 实验出现 SRM、显著指标比例远超 $\alpha$ 或 KS 均匀性检验失败时，**不直接止步于“平台异常”**，而是按优先级 1 → 6 确定性定位根因并输出可落地的解决路径：

| 根因码 | 确定性判定条件 | 终态 | 具体解决路径（Actionable Playbook） |
| :--- | :--- | :--- | :--- |
| `AA01_ALLOCATION_OR_HASH_BUG` | A/A 期间出现 SRM（$p < 0.001$）或串组率 `> 0.5%` | `F_PLATFORM_DEFECT_DETECTED` | 复用 `D1a` 定位局部/全局；核查哈希函数均匀性、白名单是否仅配入单组、分流键 `user_id` 是否存在空值/默认值（如 `""`/`"null"` 全落入同桶） |
| `AA02_CARRYOVER_BUCKET_REUSE` | 无 SRM，`bucket_reused_without_resalt == true`，且偏差集中在上个历史实验受影响指标并随时间衰减 | `F_PLATFORM_DEFECT_DETECTED` | **更换 Layer Hash Salt 重新洗牌**或等待冷却期；无法重分流时对连续型指标启用 **CUPED / DID** 消除历史基线差 |
| `AA03_VARIANCE_FORMULA_MISUSE` | 无 SRM，用户级独立指标（如留存）正常，**仅比率型（eCPM/CTR）或聚类指标假阳性率异常偏高** | `F_PLATFORM_DEFECT_DETECTED` | 定位为平台误将曝光级/聚类指标套用普通 Z/t 检验导致方差低估；**切至 Delta Method / Cluster-Robust CR2 对同一批 A/A 数据重算**，验证假阳性率是否回归 $\approx 5\%$ |
| `AA04_OUTLIER_OR_BOT_POLLUTION` | 无 SRM，仅重尾连续指标（如 ARPDAU）显著，Top 0.1% 占比 `> 30%` 或 `bot_filtered != true`，截尾后恢复不显著 | `F_PLATFORM_DEFECT_DETECTED` | 补齐爬虫/刷量过滤（Bot Filtering）；对重尾指标配置 **Winsorization（99.5% 截尾）** 或 **CUPED** |
| `AA05_LOGGING_OR_ETL_ASYMMETRY` | 无 SRM、公式正常，但切片下钻显示偏差集中在单一端/版本/渠道 | `F_PLATFORM_DEFECT_DETECTED` | 核查对照组与实验组客户端代码路径是否 100% 一致（无多余空调用/上报时序差异），排查数仓 ETL Join 或过滤不对称 |
| `AA06_NORMAL_ALPHA_CHANCE` | 仅测 1~2 个指标且刚好 1 项 `0.01 ≤ p < 0.05`，无 SRM/离群/公式/切片异常 | `F_HOLD_AND_OBSERVE` | 按定义 $\alpha=0.05$ 存在 5% 正常随机假阳性；**不误杀平台**，引导执行 **100 次离线随机 Seed 蒙特卡洛 A/A 模拟**，检查显著比例是否落在 `[2%, 9%]` 区间 |

### 3.6 `D5_SEGMENT_DATA_GATE` & `D5_SEGMENT_ATTRIBUTION`（含跨层重叠交互）

- **门禁规则**：有切片或跨层数据 → 执行 `E501–E505`；缺切片数据且用户明确要求定位原因（`DIAG_METRIC_DROP`）→ 强制 `F_MISSING_DATA_FEEDBACK`；否则记录 `missing_optional: segments` 并跳转 `D6`。

| 问题码 | 确定性判定条件 | 定位结论与动作 |
| :--- | :--- | :--- |
| `E501_LOCALIZED_REGRESSION` | 单一维度取值贡献 `> 70%` 的负向增量（如 `iOS 17`） | **局部故障/兼容性 Bug**，直接指出问题切片 |
| `E502_SIMPSONS_PARADOX` | 各细分维度方向一致，但加权汇总后反转 | **辛普森悖论**，按分层加权（Stratified）重算 |
| `E503_HETEROGENEOUS_EFFECT` | 不同人群切片效果方向显著相反（正负抵消） | **人群异质性效应**，建议分群定向放量 |
| `E504_GLOBAL_UNIFORM_SHIFT` | 各主要切片方向与幅度均匀一致 | **策略本身全局生效或全局失效** |
| `E505_CROSS_LAYER_INTERACTION` | （外部平台提供同域重叠层数据时）与同期正交层实验的交互项显著（$p < 0.01$） | **Google 跨层重叠实验交互干扰**，指出冲突实验 ID，建议改为互斥或做全因子联合评估 |

### 3.7 `D6_DECISION_SYNTHESIS`（确定性终态映射表，按优先级 1 → 7 严格匹配）

#### 3.7.1 常规实验终态映射（`DIAG_RUNNING_GUARD` / `DIAG_ENDED_AUDIT`）

| 优先级 | 命中条件 | 终态 | 确定性动作与建议 |
| :--- | :--- | :--- | :--- |
| 1 | 存在任一 `BLOCKED` 或 `CRITICAL`（`E001/E003/E004/E005`, `E101*`, `E103`, `E105`, `E305`, `E306`） | `F_INVALID_FIX_REQUIRED` | 实验无效/残留未清/对调验证失败，禁止决策；输出精确根因与修复步骤（`E305` 附延长 Burn-in / 扩大时间片指引） |
| 2 | 命中 `O406`（含**硬护栏一票否决**）、`O404` 或 `O405` | `F_ROLLBACK_IMMEDIATELY` | 建议立即终止/回滚（若命中 `E501` 附定向修复方案） |
| 3 | 命中 `E408_TWYMAN_SANITY_ALERT` 或 `E505_CROSS_LAYER_INTERACTION` | `F_HOLD_AND_OBSERVE` | **拦截推全**；优先核查埋点/单位/爬虫或跨层实验冲突后再决策 |
| 4 | 命中 `E201`、`E203`、`E301/E302/E304` 或 `E407_EFFECT_DILUTION`（且无硬/软护栏严重劣化） | `F_HOLD_AND_OBSERVE` | 建议继续观察（或切换反事实触发人群评估），给出预估剩余天数 |
| 5 | 命中 `O402`（软护栏冲突）、`O401b`（低于 MVE）或 `E503`（人群异质性明显） | `F_REVIEW_TRADEOFF` | 建议业务权衡软护栏/维护成本，或针对正向人群定向灰度 |
| 6 | 命中 `O401` 且无 `CRITICAL / HIGH` 风险（`DIAG_RUNNING_GUARD` 禁止直接进入此项） | `F_SHIP_RECOMMENDED` | 建议推全上线，附带上线后监控建议（高风险/长滞后策略可顺带建议留 1%～5% 反转桶） |
| 7 | 命中 `O403` 且样本充分、无稀释、无异质性与辛普森悖论 | `F_ITERATE_OR_CLOSE` | 策略无显著收益，建议关闭实验并回流至实验设计模块迭代方案 |

#### 3.7.2 长期 Holdout 与推全后反转桶专属终态映射（`DIAG_HOLDOUT_AUDIT` / `DIAG_REVERSE_MONITOR`，v1.2 新增）

| 诊断子模式 | 命中条件（按优先级从高到低） | 终态 | 确定性动作与建议 |
| :--- | :--- | :--- | :--- |
| `DIAG_HOLDOUT_AUDIT` | 1. 命中 `E001/E003/E004/E101*/E103/E105` | `F_INVALID_FIX_REQUIRED` | Holdout 基准池污染或比例漂移失效，先修复配置/兜底/埋点后重开 |
| `DIAG_HOLDOUT_AUDIT` | 2. 命中 `O406`、`O404`、`O405`（长期滞后护栏恶化或整体净负向） | `F_ROLLBACK_IMMEDIATELY` | 整套策略长期存在负向副作用，触发策略方向纠偏并拆解回滚高负向迭代 |
| `DIAG_HOLDOUT_AUDIT` | 3. 命中 `O402`（长期收益与软护栏冲突） | `F_REVIEW_TRADEOFF` | 权衡长期收益与生态/留存代价，调整策略配比 |
| `DIAG_HOLDOUT_AUDIT` | 4. 命中 `E201/E203/E304`（功效不足或未到预设复盘窗口） | `F_HOLD_AND_OBSERVE` | 继续维持 Holdout 观察，推荐启用 CUPED 提升敏感度 |
| `DIAG_HOLDOUT_AUDIT` | 5. 命中 `O401` 且无 `E409` / 严重流失偏差 | **`F_HOLDOUT_VALIDATED_REFRESH`** | 累计净增量成立且长期护栏健康 → 沉淀阶段性业务成果，按 `baseline_evolution_policy` 滚动刷新基线并开启下周期 Holdout |
| `DIAG_HOLDOUT_AUDIT` | 6. 命中 `O403` 或 `E409_ADDITIVITY_GAP`（累计无增量或显著低于单实验收益之和） | **`F_HOLDOUT_NO_CUMULATIVE_GAIN`** | 提示存在新奇效应消退或策略相互抵消，复盘历史单实验评估口径与迭代方向 |
| `DIAG_REVERSE_MONITOR` | 1. 命中 `E001/E003/E004/E101*/E103/E105` | `F_INVALID_FIX_REQUIRED` | 反转桶分流或埋点异常，先修复后再评估 |
| `DIAG_REVERSE_MONITOR` | 2. 命中 `O406`、`O404`、`O405` 或 `O402`（滞后护栏突破非劣效边界 / 生态反噬） | `F_ROLLBACK_IMMEDIATELY` | 推全策略出现长期副作用（如广告疲劳致 D14/D30 留存越界），建议立即回滚或降频 |
| `DIAG_REVERSE_MONITOR` | 3. 命中 `E201/E203/E301/E304`（滞后观察窗未满或新奇效应仍在衰减） | `F_HOLD_AND_OBSERVE` | 继续保留 1%～5% 反转桶观察至预设滞后窗口成熟 |
| `DIAG_REVERSE_MONITOR` | 4. 跑满滞后观察窗，核心维持正向（`O401`）且硬/软护栏非劣效全部通过 | **`F_REVERSE_CONFIRMED_CLOSE_BUCKET`** | 长期收益站稳且无滞后副作用 → 建议逐步收缩或关闭反转桶，回收 1%～5% 流量 |

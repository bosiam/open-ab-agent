# 模块三：统计学计算状态机详细设计（Statistical Computation FSM，v1.2）

本文档完整细化 `open-ab-agent` 统计学计算模块的**所有用户路径、强制数据门禁（含 `AGGREGATED` vs `ROW_LEVEL` 粒度校验与滞后指标严格满窗 Cohort 右删失门禁）、实验拓扑分支（两分组 / 多分组多重对比 / 多因素交互 / 多指标 / 序贯 / 聚类 / Switchback 完整四步法 / Holdout & 反转桶 / Reversal 对调验证 / CUPED 含比率线性化）**，以及**不同指标类型 × 不同样本量 × 不同分布特征**最终落地的精确统计计算公式。

---

## 1. 模块定位与调用入口

- **独立调用**：用户通过意图识别路由至 `INTENT_STAT_CALC`，自行指定计算范围（`calc_scope`）与输入数据（手动上传或外部实验平台接入）。
- **内部调用**：被**实验设计状态机**（样本量/周期估算，含不对称 Holdout 小桶功效）和**问题诊断状态机**（SRM、P 值、CI、功效、离群值、多维切片、阶段分层复算及 Switchback/Reversal 残留检验）作为确定性计算内核调用。

---

## 2. 全路径状态转移总图

```mermaid
flowchart TD
    C0["计算范围解析<br/>未指定时默认算提升率+P值+95%CI"]
    C1["实验拓扑识别<br/>两分组 / 多组 / 多因素 / 序贯 / 聚类 / 时空交错 / 保留组"]
    C2["指标类型与滞后窗口识别<br/>转化型 / 均值型 / 比率型 / 分位数型"]
    C3["强制数据完备性门禁<br/>校验字段 / 明细粒度 / 满窗对齐 / 角色方向"]
    C4["样本规模与分布特征预检<br/>取小桶样本量 / 期望频数 / 偏度与重尾"]
    C5["确定性公式路由<br/>锁定检验公式 / 相对CI公式 / 校正策略"]
    C6["纯数学确定性计算<br/>零LLM调用 / 固定派生随机种子"]
    C7["多重校正与交互拆解<br/>多组多指标校正 / 交互简单效应 / 残留检验"]
    C8["结构化结果组装<br/>输出公式元信息 / 自由度 / 降级警告"]

    F_MISS(["缺数阻断反馈<br/>缺字段 / 缺明细粒度 / 未满窗"])
    F_ERR(["数学前提非法<br/>负方差 / 分母为0 / NaN"])
    F_OK(["输出确定性统计结果"])

    C0 --> C1
    C1 -->|"缺因子表或聚类/角色标识"| F_MISS
    C1 -->|"拓扑明确"| C2
    C2 -->|"无法识别指标类型"| F_MISS
    C2 -->|"类型明确"| C3
    C3 -->|"缺必需字段/粒度/满窗样本"| F_MISS
    C3 -->|"门禁通过"| C4
    C4 -->|"数学前提失败"| F_ERR
    C4 -->|"前提通过"| C5
    C5 --> C6
    C6 -->|"涉及多组/多指标/多因素/残留检验"| C7
    C6 -->|"单因素两分组单指标"| C8
    C7 --> C8
    C8 --> F_OK
```

### 2.1 逐节点可 Review 规格总表（Node Contract Matrix）

> 所有节点均**零 LLM 依赖**；重采样类计算使用固定派生种子（`PCG64`）保证 100% 幂等。

| 中文节点名 | 类型 & 确定性 | 依赖输入字段 | 确定性决策 / 计算逻辑 | 写回产物 | 出边路由条件 | 工程标识 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **计算范围解析** | 纯规则（零 LLM） | `stat_request.(calc_scope, estimand, alternative, confidence_level)` | 解析指定计算项；未显式指定时，**透明采用默认组合（提升率 + P 值 + 95% CI，有配比时顺带算 SRM）**并在报告头明示，不再因未手写范围而死板阻断 | 标准化 `calc_scope` 与默认标记 | 无条件 → 实验拓扑识别 | `C0_SCOPE_RESOLVE` |
| **实验拓扑识别** | 纯规则（零 LLM） | 分组数、因子列、`cluster_id`、`switchback_blocks`、`holdout_spec`、`monitoring_mode` | 自动判定两分组、多组、多指标、多因素、序贯、聚类、时空交错、长期保留组或反转桶；缺拓扑必需标识时阻断 | `topology` | 缺拓扑标识 → 缺数阻断；否则 → 指标类型识别 | `C1_TOPOLOGY_DETECT` |
| **指标类型与滞后窗口识别** | 纯规则（零 LLM） | `MetricCatalogProvider`、`runtime_data.metrics` | 结合指标语义字典与数据字段确定转化/均值/比率/分位数类型及滞后成熟窗口 $W$ | `metric_type`, `cohort_window_days` | 无法识别 → 缺数阻断；否则 → 强制数据门禁 | `C2_METRIC_TYPE_DETECT` |
| **强制数据完备性门禁** | 门禁（零 LLM） | `calc_scope`, `topology`, `metric_type`, `data_granularity`, 满窗状态、`arm_role` | 按第 4 节矩阵逐项校验必需统计量、是否需明细粒度、滞后指标是否满窗去右删失、Burn-in 确认与角色方向 | `missing_required`, `missing_optional` | 任一硬缺失 → 缺数阻断；否则 → 样本与分布预检 | `C3_DATA_GATE` |
| **样本规模与分布特征预检** | 纯规则 + 数学（零 LLM） | 各组样本量、方差、偏度、Top 0.1% 占比、零值占比 | 拦截负方差/除零/`NaN`；按小桶样本量 $\min(n_c, n_t)$ 与分布特征打标 | `dist_profile`, `validity_err` | 数学前提失败 → 数学前提非法；否则 → 公式路由 | `C4_SAMPLE_AND_DIST_CHECK` |
| **确定性公式路由** | 纯规则查表（零 LLM） | `topology`, `metric_type`, `dist_profile`, `data_granularity`, `estimand`, `GlobalThresholds` | 按第 5–9 节互斥路由表锁定唯一检验公式（禁用两阶段 Levene 与静默切秩检验）、相对 CI（Delta/Fieller）与校正策略 | `formula_plan`（含 `path_id`） | 无条件 → 纯数学确定性计算 | `C5_FORMULA_ROUTER` |
| **纯数学确定性计算** | 纯数学（零 LLM） | `formula_plan`, `runtime_data` | 调用 `stats/` 纯 Python 函数执行计算（重采样固定 `PCG64` 种子） | `raw_stat_results` | 涉及多组/多指标/多因素/残留 → 多重校正拆解；否则 → 结果组装 | `C6_EXECUTE_COMPUTE` |
| **多重校正与交互拆解** | 纯数学（零 LLM） | `raw_stat_results`, `topology`, `decision_rule` | 执行 Dunnett/Holm/BH-FDR/Games-Howell 校正、交互显著时的简单效应拆解或时空交错残留效应检验 | `adjusted_stat_results` | 无条件 → 结构化结果组装 | `C7_MULTIPLICITY_AND_INTERACTION` |
| **结构化结果组装** | 汇总组装（零 LLM） | `formula_plan`, `adjusted_stat_results`, `warnings` | 组装 `StatComputationResult`（含公式名、自由度、绝对/相对提升与 CI、降级提示） | `StatComputationResult` | 无条件 → 输出确定性统计结果 | `C8_RESULT_FORMAT` |

---

## 3. 节点一 & 节点二：用户计算范围与实验拓扑全枚举

### 3.1 计算范围（`calc_scope`）与估计量（`estimand`）

用户可单选或多选以下任意组合；若用户未显式指定，**确定性采用透明默认组合（提升率 + P 值 + 95% CI，含预期配比时顺带算 SRM）**并在结果头部明确提示（不再因未手写计算范围而死板阻断）：

| 编码 | 名称 | 说明 |
| :--- | :--- | :--- |
| `lift` | 绝对 / 相对提升 | $\Delta_{\text{abs}} = \mu_t - \mu_c$，$\Delta_{\text{rel}} = (\mu_t - \mu_c) / \mu_c$（Holdout/Reverse 严格按 `arm_role` 锁定方向） |
| `p_value` | 假设检验 P 值 | 需明确检验方向 `alternative ∈ {two_sided, greater, less}` 与估计量 `estimand`（默认 `mean`，仅显式指定时可切 `rank_shift`） |
| `ci` | 置信区间（绝对 & 相对） | 需明确置信水平 `confidence_level`（如 `0.95`）；**相对 CI 必须使用 Delta Method 或 Fieller 定理** |
| `srm` | 样本比例不匹配检验 | $\chi^2$ 拟合优度检验（支持按放量阶段分段检验及 Holdout 小比例漂移检验） |
| `sample_size` | 最小样本量与预估周期 | 支持两分组、不等比例 $1:k$（Holdout 小桶）、多组校正、CUPED 及聚类设计效应 $DEFF$ |
| `power` | 统计功效（Observed / Design Power） | 用于评估当前样本检测能力（含不对称小桶功效评估） |
| `cuped` | CUPED 方差缩减 | 支持均值型、转化型及**比率型（先线性化再 CUPED）**，Holdout/反转桶默认推荐启用 |
| `multiple_testing` | 多重检验校正 | 输出校正后 P 值 / q 值 / 显著性阈值（FWER 或 FDR） |
| `interaction` | 多因素交互效应检验 | 检验因子间是否存在显著交互作用 |
| `sequential` | 序贯检验 | 按天离散查看优先 **GST（O'Brien-Fleming）**；流式监控优先 **mSPRT** |
| `carryover_check` | 残留效应检验（v1.2 新增） | 用于 `TOPO_SWITCHBACK` 检验滞后一期 $W_{t-1}$ 系数显著性，及 `TOPO_REVERSAL_TEST` 执行 2×2 Crossover 残留检验 |

### 3.2 实验拓扑结构（`topology`）识别规则

| 拓扑编码 | 判定条件 | 后续路径影响 |
| :--- | :--- | :--- |
| `TOPO_2ARM` | 1 对照组 + 1 实验组，单因素，单指标 | 走基础公式路由，无需多重校正 |
| `TOPO_MULTI_ARM` | 1 对照组 + $K \ge 2$ 实验组（A/B/n） | 触发 **第 6 节：多重对比路径** |
| `TOPO_MULTI_METRIC` | 同时检验 $M \ge 2$ 个核心指标 | 触发 **第 6 节：多指标多重检验校正路径** |
| `TOPO_FACTORIAL` | 存在 $\ge 2$ 个实验因子（如 $A \times B$ 全因子/MVT） | 触发 **第 7 节：多因素与交互效应路径** |
| `TOPO_SEQUENTIAL` | 用户显式声明“随时查看 / 序贯检验”或运行中途提前检验 | 触发 **第 8 节：序贯检验路径** |
| `TOPO_CLUSTER` | 按聚类单元分流（如公会/城市/服务器，`cluster_id`） | 触发 **第 9.1 节：聚类与 Switchback 路径** |
| `TOPO_SWITCHBACK` | 按时空单元轮转分流（`spatial_unit × time_slot`） | 触发 **第 9.1 节：Switchback 完整四步法路径** |
| `TOPO_HOLDOUT_GLOBAL` / `TOPO_HOLDOUT_EXP` | 长期保留组（全局/业务线级或实验级，通常 1%～5% 不对称配比） | 触发 **第 9.3 节：Holdout 与反转桶专属路径**（满窗 Cohort + 方向锁定 + 小桶保护 + 推荐 CUPED） |
| `TOPO_REVERSE_EXP` | 推全后反转桶（95%～99% `new_shipped` vs 1%～5% `reverse_old_bucket`） | 触发 **第 9.3 节：Holdout 与反转桶专属路径**（强制锁定 `new_shipped - baseline_old` 方向防反转 + 滞后护栏非劣效） |
| `TOPO_REVERSAL_TEST` | A/B 正向对调验证（Phase 1 + Phase 2 互换策略） | 触发 **第 9.2 节：Reversal 两阶段一致性与残留检验路径** |

---

## 4. 节点三：强制数据完备性门禁（`C3_DATA_GATE`，含粒度、满窗 Cohort 与角色方向校验）

在进入任何公式计算前，必须按 `calc_scope × topology × metric_type × data_granularity` 校验所需输入字段。**缺任一必需字段、明细粒度不足或未满足满窗 Cohort 对齐时，即刻阻断并进入 `F_MISSING_DATA_FEEDBACK`**。

| 指标类型 / 计算项 | 所需数据粒度 | 必需字段（Hard Required） | 缺失时的反馈说明 |
| :--- | :--- | :--- | :--- |
| 转化型（`proportion`）算 `p_value / ci` | `AGGREGATED` 或 `ROW_LEVEL` | 各组 `n`、`x`（或 `p` 与 `n`） | 缺少样本量或转化数，无法构造比例标准误或 2×2 列联表 |
| 均值型（`mean`）算 `p_value / ci` | `AGGREGATED` 或 `ROW_LEVEL` | 各组 `n`、`mean`、`variance`（或 `std`，或明细） | 连续型指标无法仅凭均值反推方差，需补充样本方差或明细 |
| 比率型（`ratio`）算 `p_value / ci` | `AGGREGATED` 或 `ROW_LEVEL` | 分流单元数 `n`、分子均值/方差（$\bar{Y}, s_Y^2$）、分母均值/方差（$\bar{X}, s_X^2$）、协方差 $\text{Cov}(X, Y)$（或明细） | 比率指标分母为随机变量，必须提供协方差以使用 Delta Method |
| 分位数型（`quantile`）算 `p_value / ci` | **强制 `ROW_LEVEL`**（或抽样分布） | 目标分位点 $q$ + 原始明细数据 / 抽样分布 | 仅凭汇总均值方差无法计算分位数差异与置信区间 |
| 重尾截尾 / Bootstrap / Permutation / Hurdle | **强制 `ROW_LEVEL`** | 单元级明细数据 | 仅有 `AGGREGATED` 时，若用户强制要求重采样则阻断；否则走 Welch's t 并附 `WARN_HEAVY_TAIL_NEED_RAW` |
| **滞后指标右删失门禁**（`cohort_window_days = W > 0`，如 D14/D30 留存或 LTV30） | `AGGREGATED`（须已满窗过滤）或 `ROW_LEVEL`（含 `entry_date`） | `censoring_handled == true`（已按 `entry_date <= end_date - W` 过滤，且 `right_censored_rate == 0`）；若为 `ROW_LEVEL` 则由内核自动过滤出满窗 Cohort 且校验 `n_matured >= 30` | v1.2 采用**简单可解释的严格满窗 Cohort 对齐**：汇总表未去删失时直接阻断（`E006`），要求上游按满窗过滤或提供含 `entry_date` 的明细；若实验运行时长 $\le W$ 天导致 `n_matured == 0`，明确告知还需等待的天数 |
| `srm` | `AGGREGATED` 或 `ROW_LEVEL` | 各组实际 `sample_size` + 预期配比 `expected_ratio`（放量期需含各阶段 `ramp_schedule`） | 缺少预期分流配比无法构建卡方期望频数 |
| `cuped`（含比率型线性化） | `AGGREGATED`（含协方差）或 `ROW_LEVEL` | 实验期统计量 + 实验前协变量 $\bar{X}, s_X^2, \text{Cov}(Y, X)$（比率型需双期分子分母单元明细或线性化后协方差） | 缺少实验前协变量无法计算最优系数 $\theta$ |
| `TOPO_FACTORIAL` | `ROW_LEVEL` 或完整 Cell 汇总 | 每个 Cell 的因子组合标签及非空样本与统计量 | 存在空 Cell 或缺因子标签，无法估计交互项 |
| `TOPO_CLUSTER` | `ROW_LEVEL`（含 `cluster_id`）或聚类级汇总 | 每个聚类的 `cluster_id`、分组标签、聚类样本量与指标值 | 缺少聚类标识无法估计类内相关性与聚类稳健标准误 |
| `TOPO_SWITCHBACK` | 时间片级汇总或明细 | 每个时空单元的 `block_id`、时间顺序 `time_order`、分组标签 `treatment_w`、指标值，以及 **`burn_in_applied` 确认状态**（若 `false` 且无时间戳明细则阻断）；可选 `spatial_unit`、`time_fixed_effect_key`、`pre_baseline_x` | 缺少时间片序列或未剔除 Burn-in 过渡期，无法无偏估计主效应与 $W_{t-1}$ 残留效应 |
| `TOPO_HOLDOUT_*` / `TOPO_REVERSE_EXP` | `AGGREGATED` 或 `ROW_LEVEL` | 各组显式 `arm_role`（区分 `holdout_baseline` / `active_iteration` 或 `new_shipped` / `reverse_old_bucket`） | 防止 Reverse Experiment 中 95% 新策略与 5% 旧策略因命名习惯导致 Lift 符号反转 |
| `TOPO_REVERSAL_TEST` | 两阶段汇总或明细 | `reversal_phases.phase_1` 与 `phase_2_swapped` 完整统计量 + `washout_days` 过渡期确认 | 缺少任一阶段数据或未确认切换过渡期处理，无法校验正反一致性与残留效应 |

---

## 5. 节点四 & 节点五：指标类型 × 样本量 × 分布 → 精确公式路由矩阵

### 5.1 通用相对提升置信区间（Relative Lift CI，适用于所有指标类型）

严禁直接用绝对 CI 上下限除以 $\hat{\mu}_c$（忽略分母 $\hat{\mu}_c$ 自身方差）。相对提升 $\hat{\Delta}_{\text{rel}} = \frac{\hat{\mu}_t - \hat{\mu}_c}{\hat{\mu}_c}$ 的置信区间统一采用 **Delta Method**：

$$
\widehat{\text{Var}}(\hat{\Delta}_{\text{rel}}) = \frac{\widehat{\text{Var}}(\hat{\mu}_t)}{\hat{\mu}_c^2} + \frac{\hat{\mu}_t^2 \cdot \widehat{\text{Var}}(\hat{\mu}_c)}{\hat{\mu}_c^4}
$$

$$
\text{CI}_{\text{rel}} = \hat{\Delta}_{\text{rel}} \pm z_{1-\alpha/2}\sqrt{\widehat{\text{Var}}(\hat{\Delta}_{\text{rel}})}
$$

（小样本或对照组均值 $\hat{\mu}_c$ 接近 0、变异系数 $CV_c > 0.2$ 时，自动切换 **Fieller 定理精确区间** 或 **BCa Bootstrap**。）

### 5.2 转化率 / 二项型指标（`proportion`，如 D1 留存、Crash 率）

设 $E_{\min} = \min(n_c\hat{p}, n_c(1-\hat{p}), n_t\hat{p}, n_t(1-\hat{p}))$。

| 路径 ID | 样本量与分布条件 | 最终 P 值公式 | 最终绝对 CI 公式 | 相对 CI 公式 |
| :--- | :--- | :--- | :--- | :--- |
| `P-1` | **大样本常规比例**：$n_c, n_t \ge 30, E_{\min} \ge 5, 0.01 \le \hat{p}_c, \hat{p}_t \le 0.99$ | **双样本比例 Z 检验（Pooled SE）** | **Unpooled Wald CI** | **Delta Method Relative CI** |
| `P-2` | **大样本极端比例**：$n_c, n_t \ge 30, E_{\min} \ge 5$，但 $\hat{p} < 0.01$ 或 $> 0.99$（如 Crash 率） | **双样本比例 Z 检验 / G-test** | **Newcombe-Wilson Score CI** | **Delta / Fieller CI** |
| `P-3` | **小样本或稀疏转化**：$n_c < 30$ 或 $n_t < 30$ 或 $E_{\min} < 5$ | **Fisher 精确检验（Fisher's Exact Test）** | **Newcombe-Wilson Score CI** | **Fieller / Exact CI** |

### 5.3 连续 / 均值型指标（`mean`，如 ARPDAU、人均在线时长）

> **核心防呆原则（v1.1 修复）**：
> 1. **禁止两阶段方差齐性预检（Levene → Student's t）**：无论方差是否齐性，参数检验一律无条件使用 **Welch's t-test**。
> 2. **禁止静默切换估计量（Estimand Shift）**：当目标是均值差（`estimand == mean`）时，**严禁**因非正态而静默切为 Mann-Whitney U（其检验的是秩次/随机占优而非均值）；仅当用户显式指定 `estimand == rank_shift` 时才走 Mann-Whitney U。

| 路径 ID | 样本量、分布与粒度条件 | 最终 P 值公式 | 最终绝对 CI 公式 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `M-1` | **大样本常规分布**：$n_c, n_t \ge 30$，偏度 $\lvert \gamma_1 \rvert \le 2$ 且 Top 0.1% 占比 $\le 30\%$ | **Welch's t-test**（Welch-Satterthwaite 自由度 $\nu$） | $(\bar{y}_t - \bar{y}_c) \pm t_{1-\alpha/2, \nu}\sqrt{\frac{s_c^2}{n_c}+\frac{s_t^2}{n_t}}$ | 行业默认标准 |
| `M-2` | **大样本重尾 / 离群值**：$n \ge 30$，偏度 $\lvert \gamma_1 \rvert > 2$ 或 Top 0.1% 占比 $> 30\%$ | `ROW_LEVEL`：**Winsorized Welch's t-test**（默认 99.5% 截尾）或 **BCa Bootstrap on Mean**；<br>`AGGREGATED`：**Welch's t-test** + 强制附加 `WARN_HEAVY_TAIL_NEED_RAW` | 对应 Winsorized t-CI / BCa Bootstrap CI / Welch t-CI | 避免无明细时假装截尾，也避免单个大户扭曲结论 |
| `M-3` | **小样本且近似正态**：$\min(n_c, n_t) < 30$ 且 Shapiro-Wilk $p \ge 0.05$（或用户确认正态假设） | **Welch's t-test**（不切 Student's t） | Welch t 分布置信区间 | 严格保持自由度修正 |
| `M-4` | **小样本且明显非正态**：$\min(n_c, n_t) < 30$ 且 Shapiro-Wilk $p < 0.05$ | `estimand=mean`：**Permutation Test on Mean** / **BCa Bootstrap on Mean**；<br>`estimand=rank_shift`（用户显式指定）：**Mann-Whitney U（精确法）** | `mean`：BCa Bootstrap CI；<br>`rank_shift`：Hodges-Lehmann 位置差 CI | 严守估计量一致性 |
| `M-5` | **零膨胀连续指标**（零值占比 $> 90\%$ 且 `ROW_LEVEL`） | ① 整体 **Welch's t / BCa Bootstrap**；② **Hurdle 两部拆解**：非零率走 `P-1/P-3` + 条件均值走 `M-1/M-2` | 整体 + 两部拆解 CI | 精准区分“转化人数变化”与“客单价变化” |

### 5.4 比率型指标（`ratio`，如 eCPM、广告填充率、展示率）

| 路径 ID | 样本量与分布条件 | 最终 P 值公式 | 最终绝对 CI 公式 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `R-1` | **大样本比率指标**：$n_c, n_t \ge 30, \bar{X}_c, \bar{X}_t > 0$ | **Delta Method + 双样本 Z 检验**：<br>$\widehat{\text{Var}}(\hat{R}) = \frac{1}{\bar{X}^2}\left(\frac{s_Y^2}{n} + \hat{R}^2 \frac{s_X^2}{n} - 2\hat{R}\frac{\text{Cov}(X,Y)}{n}\right)$ | $(\hat{R}_t - \hat{R}_c) \pm z_{1-\alpha/2}\sqrt{\widehat{\text{Var}}(\hat{R}_c) + \widehat{\text{Var}}(\hat{R}_t)}$ | 相对 CI 同样采用 Delta / Fieller |
| `R-2` | **小样本或分母高变异**：$\min(n_c, n_t) < 30$ 或 $CV_X > 0.5$ | `ROW_LEVEL`：**Cluster Bootstrap**（按分流单元重采样 $B=2000$）；`AGGREGATED`：走 `R-1` + `WARN_DELTA_SMALL_SAMPLE` | **Cluster Bootstrap BCa CI** / **Fieller 区间** | 避免小样本下泰勒展开误差 |

### 5.5 分位数型指标（`quantile`，如广告加载耗时 P95）

| 路径 ID | 样本量条件 | 最终 P 值与 CI 公式 |
| :--- | :--- | :--- |
| `Q-1` | $n_c, n_t \ge 500$ | **渐近分位数检验（Kernel Density / Maritz-Jarrett 方差估计）** |
| `Q-2` | $\min(n_c, n_t) < 500$ | **非参数 BCa Bootstrap**（$B=2000$，固定种子可复现） |

### 5.6 方差缩减路径（`cuped`，支持均值型、转化型与比率型）

- **均值型 / 转化型**：

  $$
  \theta = \frac{\text{Cov}_{\text{pooled}}(Y, X)}{\text{Var}_{\text{pooled}}(X)}, \quad Y_i^{\text{cuped}} = Y_i - \theta (X_i - \bar{X}_{\text{pooled}})
  $$

- **比率型指标线性化 CUPED（v1.1 新增）**：
  1. 用对照组（或合并）基线比率 $\hat{R}_0 = \bar{Y}_0 / \bar{X}_0$ 将实验期与实验前指标线性化：

     $$
     L_i^{\text{post}} = Y_i^{\text{post}} - \hat{R}_0 X_i^{\text{post}}, \quad L_i^{\text{pre}} = Y_i^{\text{pre}} - \hat{R}_0 X_i^{\text{pre}}
     $$

  2. 对线性化变量 $(L^{\text{post}}, L^{\text{pre}})$ 应用标准 CUPED 公式，输出调整后方差、$R^2$、P 值与 CI。

---

## 6. 多重对比与多指标校正路径（`TOPO_MULTI_ARM` / `TOPO_MULTI_METRIC`）

- **A/B/n 多实验组 vs 单对照组（$K$ 组）**：
  - 连续型且方差近似齐性：Omnibus ANOVA → **Dunnett 检验**（功效优于 Bonferroni）；
  - 转化型/比率型/方差不齐：Omnibus 卡方或 Welch's ANOVA → 两两检验 + **Holm-Bonferroni**（控 FWER）或 **BH-FDR**（探索性筛选）。
- **全两两互比（All-Pairwise）**：连续型走 **Games-Howell**（方差不齐）或 **Tukey HSD**（方差齐）；转化/比率型走两两检验 + **Holm-Bonferroni**。
- **多核心指标（$M$ 个 Primary）**：`Any-Win` 走 **Holm-Bonferroni**；`All-Win` 走 **Intersection-Union Test (IUT)**（无需压低 $\alpha$）；探索性筛选走 **BH-FDR**。
- **护栏指标（Guardrail）**：默认不压低 $\alpha$（保守拦截风险）；软护栏支持**单尾非劣效检验（Non-Inferiority Test）**，检验下界是否越过容忍边界 $-\delta_{\text{NI}}$。

---

## 7. 多因素与全因子实验路径（`TOPO_FACTORIAL`）

1. **空 Cell 门禁**：任一因子组合（如 $A_1 B_1$）样本为 0 → 强制进入 `F_MISSING_DATA_FEEDBACK`。
2. **模型路由**：
   - 连续型：**OLS / Type-III Two-Way ANOVA**（`Y ~ A + B + A:B` + **HC3 稳健标准误**）；
   - 二项转化型：**Logistic 回归**（`logit(p) ~ A + B + A:B`）或线性概率模型 + HC3；
   - 比率型：单元级线性化后 OLS + HC3。
3. **交互项判定**：
   - 交互项显著（$p_{\text{inter}} < \alpha_{\text{inter}}$）→ 设置 `main_effects_suppressed = true`，**禁止单独报告主效应**，强制执行**简单效应分析（Simple Main Effects + Holm-Bonferroni）**并定位最优组合（Best Cell）；
   - 交互项不显著 → 安全输出各因子主效应及各 Cell 汇总表。

---

## 8. 序贯检验路径（`TOPO_SEQUENTIAL`，GST vs mSPRT 确定性路由）

| 查看模式 | 路由方法 | 适用条件与计算内容 |
| :--- | :--- | :--- |
| `discrete_gst`（按天/按周离散查看，已知计划总样本 $N_{\max}$） | **成组序贯检验（GST，Lan-DeMets O'Brien-Fleming $\alpha$-spending）** | 按当前信息比例 $t = n / N_{\max}$ 计算校正边界 $\alpha(t)$；比 mSPRT 置信区间更窄、功效更高 |
| `continuous_msprt`（实时流式监控或无预设 $N_{\max}$） | **mSPRT（Always-Valid Inference）** | 计算混合似然比 $\Lambda_n$、随时有效 P 值 $p_{\text{always-valid}} = \min(1, 1/\Lambda_n)$ 与 Always-Valid CI |

---

## 9. 聚类、Switchback、Reversal 对调与 Holdout / 反转桶路径（v1.2 扩展）

### 9.1 聚类与 Switchback 完整四步法（`TOPO_CLUSTER` / `TOPO_SWITCHBACK`）

| 拓扑 | 检验与标准误公式 | 样本量与附加校验 |
| :--- | :--- | :--- |
| `TOPO_CLUSTER`（聚类数 $G \ge 20$） | **聚类稳健标准误（Cluster-Robust CR2 / Liang-Zeger）** 或 **聚类级加权 Welch's t** | $n_{\text{cluster}} = n_{\text{plain}} \times DEFF$，其中 $DEFF = 1 + (m - 1)\rho$（$m$ 为平均聚类大小，$\rho$ 为 ICC） |
| `TOPO_CLUSTER`（小聚类数 $G < 20$） | **聚类级聚合 + 精确置换检验（Cluster Permutation Test）** | 警告聚类数过少导致功效受限 |
| `TOPO_SWITCHBACK`（时空单元数 $T \ge 30$） | 1. **剔除 Burn-in 窗口**后聚合至 `spatial_unit × time_slot` 单元观测值 $Y_{r,t}$（严禁把单笔订单/曝光当独立样本）；<br>2. **回归调整估计 ATE**：$Y_{r,t} = \alpha + \tau W_{r,t} + \gamma X_{r,t} + \lambda_{\text{slot}(t)} + \mu_r + \varepsilon_{r,t}$（纳入时段固定效应如 `hour_of_day`、区域固定效应及历史同期基线 $X_{r,t}$）；<br>3. **Newey-West (HAC) 自相关稳健标准误**（多区域并行时可叠加双向聚类稳健 SE） | **第 4 步强制残留检验（`carryover_check`）**：扩展回归加入滞后一期策略状态 $W_{r,t-1}$，检验 $\beta_{\text{carry}}$ 的 HAC P 值；若 $p < \text{switchback\_carryover\_alpha} (0.05)$，标记残留未清并输出延长 Burn-in / 扩大时间片预警 |
| `TOPO_SWITCHBACK`（小时空单元数 $T < 30$） | **分层精确随机化推断（Stratified Exact Randomization Inference）**：严格复现实际抽签分层规则（如按天/按小时段保持 T/C 配额），使用固定种子 `PCG64` 重排生成零假设分布计算精确 P 值 | 同步执行 $W_{t-1}$ 残留敏感性检验 |

### 9.2 A/B 对调验证两阶段统计路径（`TOPO_REVERSAL_TEST`，可选扩展 P2）

1. **过渡期剔除**：优先确认两阶段之间已剔除 `washout_days` 切换过渡期样本，消除策略切换瞬间的用户习惯残留。
2. **两阶段独立效应估计**：
   - 第一阶段：$\hat{\tau}_1 = \bar{Y}_{A,\text{treat}} - \bar{Y}_{B,\text{ctrl}}$（按第 5 节指标类型公式路由计算 P 值与 CI）；
   - 第二阶段（A/B 对调后）：$\hat{\tau}_2 = \bar{Y}_{B,\text{treat}} - \bar{Y}_{A,\text{ctrl}}$。
3. **2×2 Crossover 残留效应与一致性检验（`carryover_check`）**：
   - 检验两组两期之和（$S_A = Y_{A,1} + Y_{A,2}$ vs $S_B = Y_{B,1} + Y_{B,2}$）是否存在显著差异，评估不对称切换残留；
   - 校验 $\hat{\tau}_1$ 与 $\hat{\tau}_2$ 方向是否一致且均显著；一致且无显著残留时输出合并效应量 $\hat{\tau}_{\text{pooled}} = \frac{\hat{\tau}_1 + \hat{\tau}_2}{2}$ 与组内切换跃变值，不一致时写入 `reversal_consistent = false` 供诊断状态机触发 `E306_REVERSAL_INCONSISTENT`。

### 9.3 Holdout 长期保留组与推全后反转桶路径（`TOPO_HOLDOUT_*` / `TOPO_REVERSE_EXP`）

1. **角色方向强锁定（防符号反转）**：忽略分组展示名（如大组被习惯性标为 `control`），严格按 `arm_role` 确定减法方向：
   - `TOPO_HOLDOUT_GLOBAL` / `TOPO_HOLDOUT_EXP`：固定计算 $\Delta = \mu_{\text{active\_iteration}} - \mu_{\text{holdout\_baseline}}$；
   - `TOPO_REVERSE_EXP`：固定计算 $\Delta = \mu_{\text{new\_shipped}} - \mu_{\text{reverse\_old\_bucket}}$（保证“新策略优于旧策略”永远为正号）。
2. **滞后指标严格满窗 Cohort 对齐（简单可解释优先）**：
   - 对 `cohort_window_days = W > 0` 的指标（如 D14/D30 留存、LTV30），v1.2 统一只对满观察窗样本（`entry_date <= end_date - W`）执行标准无偏统计（零模型假设、与业务看板口径 100% 一致）；未满窗样本由 `C3_DATA_GATE` 严格阻断或由 `ROW_LEVEL` 自动滤除。
   - *(v2 可选规划：针对极低流量长周期场景，后续可扩展 Kaplan-Meier / IPCW 作为高功效增强分支。)*
3. **极端不对称小桶（1%～5% vs 95%～99%）保护与 CUPED 联动**：
   - `C4` 样本量与稀疏度校验统一以小桶样本量 $\min(n_{\text{small}}, n_{\text{large}})$ 为准，Welch 自由度自然向小桶收缩；
   - 若上下文含实验前协变量，默认优先启用 **CUPED**（均值、转化及线性化比率型均支持）以缩窄小桶导致的宽置信区间；若缺协变量则在 `missing_optional` 中强提示补充。
   - `TOPO_REVERSE_EXP` 软护栏默认绑定单尾非劣效检验（检验下界是否越过 $-\delta_{\text{NI}}$）。

---

## 10. 样本量与功效计算公式汇总

设配比 $1:k$（Holdout 3% vs Active 97% 时 $k = 97/3 \approx 32.33$，小桶占主导），临界值 $z_\alpha, z_\beta$：
- **转化型**：$n_c = \frac{\left(z_\alpha \sqrt{\bar{p}(1-\bar{p})(1 + 1/k)} + z_\beta \sqrt{p_c(1-p_c) + p_t(1-p_t)/k}\right)^2}{(p_t - p_c)^2}$
- **均值型**：$n_c = \frac{(z_\alpha + z_\beta)^2 (\sigma_c^2 + \sigma_t^2 / k)}{\Delta^2}$
- **比率型**：将 Delta Method 单单元方差 $\sigma_R^2$ 代入均值型公式
- **A/B/n 多组**：$\alpha' = \alpha / K$（或 Dunnett 临界值），$N_{\text{total}} = n_c(1 + \sum k_j)$
- **CUPED 修正**：$\times (1 - R^2)$；**聚类修正**：$\times (1 + (m - 1)\rho)$
- **滞后成熟周期修正（v1.2 新增）**：若目标指标含滞后窗口 $W$ 天（严格满窗 Cohort 对齐），最小总运行天数 $D_{\text{total}} = \lceil N_{\text{total}} / \text{daily\_traffic} \rceil + W$

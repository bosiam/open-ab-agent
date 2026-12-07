# 模块三：统计学计算状态机详细设计（Statistical Computation FSM，v1.1）

本文档完整细化 `open-ab-agent` 统计学计算模块的**所有用户路径、强制数据门禁（含 `AGGREGATED` vs `ROW_LEVEL` 粒度校验）、实验拓扑分支（两分组 / 多分组多重对比 / 多因素交互 / 多指标 / 序贯 / 聚类 / Switchback / CUPED 含比率线性化）**，以及**不同指标类型 × 不同样本量 × 不同分布特征**最终落地的精确统计计算公式。

---

## 1. 模块定位与调用入口

- **独立调用**：用户通过意图识别路由至 `INTENT_STAT_CALC`，自行指定计算范围（`calc_scope`）与输入数据（手动上传或外部实验平台接入）。
- **内部调用**：被**实验设计状态机**（样本量/周期估算）和**问题诊断状态机**（SRM、P 值、CI、功效、离群值、多维切片与阶段分层复算）作为确定性计算内核调用。

---

## 2. 全路径状态转移总图

```mermaid
flowchart TD
    C0["C0_SCOPE_RESOLVE<br/>解析用户计算范围 calc_scope 与估计量 estimand"]
    C1["C1_TOPOLOGY_DETECT<br/>识别实验拓扑结构<br/>(A/B | A/B/n | 多因素 | 多指标 | 序贯 | 聚类 | Switchback)"]
    C2["C2_METRIC_TYPE_DETECT<br/>识别每个指标的类型<br/>(转化型 | 均值型 | 比率型 | 分位数型)"]
    C3["C3_DATA_GATE<br/>强制数据完备性门禁<br/>(按 范围x拓扑x指标类型x数据粒度 逐项校验)"]
    C4["C4_SAMPLE_AND_DIST_CHECK<br/>样本量规模 / 期望频数 / 分布与重尾检查"]
    C5["C5_FORMULA_ROUTER<br/>确定性公式路由<br/>锁定最终检验方法、相对CI公式与校正策略"]
    C6["C6_EXECUTE_COMPUTE<br/>执行纯数学确定性计算"]
    C7["C7_MULTIPLICITY_AND_INTERACTION<br/>多重检验校正 / 多因素交互拆解"]
    C8["C8_RESULT_FORMAT<br/>输出结构化结果、使用公式、自由度与警告"]

    F_MISS(["F_MISSING_DATA_FEEDBACK<br/>强制反馈缺失范围/字段/明细粒度/参数"])
    F_ERR(["F_CALC_INVALID<br/>数学前提不成立(方差<0/分母=0等)"])
    F_OK(["F_STAT_RESULT<br/>确定性统计结果终态"])

    C0 -->|未指定范围| F_MISS
    C0 -->|范围明确| C1
    C1 -->|拓扑信息不足如缺因子表/cluster_id| F_MISS
    C1 -->|拓扑明确| C2
    C2 -->|无法识别指标类型| F_MISS
    C2 -->|类型明确| C3
    C3 -->|任一必需数据/参数/明细粒度缺失| F_MISS
    C3 -->|门禁通过| C4
    C4 -->|硬前提失败| F_ERR
    C4 -->|前提通过| C5
    C5 --> C6
    C6 -->|涉及多组/多指标/多因素| C7
    C6 -->|单因素两分组单指标| C8
    C7 --> C8
    C8 --> F_OK
```

---

## 3. 节点一 & 节点二：用户计算范围与实验拓扑全枚举

### 3.1 计算范围（`calc_scope`）与估计量（`estimand`）

用户可单选或多选以下任意组合；若用户未明确指定，**强制进入 `F_MISSING_DATA_FEEDBACK`** 请用户选择（或确认默认组合 `lift + p_value + ci`）：

| 编码 | 名称 | 说明 |
| :--- | :--- | :--- |
| `lift` | 绝对 / 相对提升 | $\Delta_{\text{abs}} = \mu_t - \mu_c$，$\Delta_{\text{rel}} = (\mu_t - \mu_c) / \mu_c$ |
| `p_value` | 假设检验 P 值 | 需明确检验方向 `alternative ∈ {two_sided, greater, less}` 与估计量 `estimand`（默认 `mean`，仅显式指定时可切 `rank_shift`） |
| `ci` | 置信区间（绝对 & 相对） | 需明确置信水平 `confidence_level`（如 `0.95`）；**相对 CI 必须使用 Delta Method 或 Fieller 定理** |
| `srm` | 样本比例不匹配检验 | $\chi^2$ 拟合优度检验（支持按放量阶段分段检验） |
| `sample_size` | 最小样本量与预估周期 | 支持两分组、多组校正、CUPED 及聚类设计效应 $DEFF$ |
| `power` | 统计功效（Observed / Design Power） | 用于评估当前样本检测能力 |
| `cuped` | CUPED 方差缩减 | 支持均值型、转化型及**比率型（先线性化再 CUPED）** |
| `multiple_testing` | 多重检验校正 | 输出校正后 P 值 / q 值 / 显著性阈值（FWER 或 FDR） |
| `interaction` | 多因素交互效应检验 | 检验因子间是否存在显著交互作用 |
| `sequential` | 序贯检验 | 按天离散查看优先 **GST（O'Brien-Fleming）**；流式监控优先 **mSPRT** |

### 3.2 实验拓扑结构（`topology`）识别规则

| 拓扑编码 | 判定条件 | 后续路径影响 |
| :--- | :--- | :--- |
| `TOPO_2ARM` | 1 对照组 + 1 实验组，单因素，单指标 | 走基础公式路由，无需多重校正 |
| `TOPO_MULTI_ARM` | 1 对照组 + $K \ge 2$ 实验组（A/B/n） | 触发 **第 6 节：多重对比路径** |
| `TOPO_MULTI_METRIC` | 同时检验 $M \ge 2$ 个核心指标 | 触发 **第 6 节：多指标多重检验校正路径** |
| `TOPO_FACTORIAL` | 存在 $\ge 2$ 个实验因子（如 $A \times B$ 全因子/MVT） | 触发 **第 7 节：多因素与交互效应路径** |
| `TOPO_SEQUENTIAL` | 用户显式声明“随时查看 / 序贯检验”或运行中途提前检验 | 触发 **第 8 节：序贯检验路径** |
| `TOPO_CLUSTER` | 按聚类单元分流（如公会/城市/服务器，`cluster_id`） | 触发 **第 9 节：聚类与 Switchback 路径** |
| `TOPO_SWITCHBACK` | 按时间片轮转分流（`switchback_block_id`） | 触发 **第 9 节：聚类与 Switchback 路径** |

---

## 4. 节点三：强制数据完备性门禁（`C3_DATA_GATE`，含粒度校验）

在进入任何公式计算前，必须按 `calc_scope × topology × metric_type × data_granularity` 校验所需输入字段。**缺任一必需字段或明细粒度不足时，即刻阻断并进入 `F_MISSING_DATA_FEEDBACK`**。

| 指标类型 / 计算项 | 所需数据粒度 | 必需字段（Hard Required） | 缺失时的反馈说明 |
| :--- | :--- | :--- | :--- |
| 转化型（`proportion`）算 `p_value / ci` | `AGGREGATED` 或 `ROW_LEVEL` | 各组 `n`、`x`（或 `p` 与 `n`） | 缺少样本量或转化数，无法构造比例标准误或 2×2 列联表 |
| 均值型（`mean`）算 `p_value / ci` | `AGGREGATED` 或 `ROW_LEVEL` | 各组 `n`、`mean`、`variance`（或 `std`，或明细） | 连续型指标无法仅凭均值反推方差，需补充样本方差或明细 |
| 比率型（`ratio`）算 `p_value / ci` | `AGGREGATED` 或 `ROW_LEVEL` | 分流单元数 `n`、分子均值/方差（$\bar{Y}, s_Y^2$）、分母均值/方差（$\bar{X}, s_X^2$）、协方差 $\text{Cov}(X, Y)$（或明细） | 比率指标分母为随机变量，必须提供协方差以使用 Delta Method |
| 分位数型（`quantile`）算 `p_value / ci` | **强制 `ROW_LEVEL`**（或抽样分布） | 目标分位点 $q$ + 原始明细数据 / 抽样分布 | 仅凭汇总均值方差无法计算分位数差异与置信区间 |
| 重尾截尾 / Bootstrap / Permutation / Hurdle | **强制 `ROW_LEVEL`** | 单元级明细数据 | 仅有 `AGGREGATED` 时，若用户强制要求重采样则阻断；否则走 Welch's t 并附 `WARN_HEAVY_TAIL_NEED_RAW` |
| `srm` | `AGGREGATED` 或 `ROW_LEVEL` | 各组实际 `sample_size` + 预期配比 `expected_ratio`（放量期需含各阶段 `ramp_schedule`） | 缺少预期分流配比无法构建卡方期望频数 |
| `cuped`（含比率型线性化） | `AGGREGATED`（含协方差）或 `ROW_LEVEL` | 实验期统计量 + 实验前协变量 $\bar{X}, s_X^2, \text{Cov}(Y, X)$（比率型需双期分子分母单元明细或线性化后协方差） | 缺少实验前协变量无法计算最优系数 $\theta$ |
| `TOPO_FACTORIAL` | `ROW_LEVEL` 或完整 Cell 汇总 | 每个 Cell 的因子组合标签及非空样本与统计量 | 存在空 Cell 或缺因子标签，无法估计交互项 |
| `TOPO_CLUSTER` | `ROW_LEVEL`（含 `cluster_id`）或聚类级汇总 | 每个聚类的 `cluster_id`、分组标签、聚类样本量与指标值 | 缺少聚类标识无法估计类内相关性与聚类稳健标准误 |
| `TOPO_SWITCHBACK` | 时间片级汇总或明细 | 每个时间片的 `block_id`、时间顺序、分组标签与指标值 | 缺少时间片序列无法估计自相关稳健标准误或执行置换推断 |

---

## 5. 节点四 & 节点五：指标类型 × 样本量 × 分布 → 精确公式路由矩阵

### 5.1 通用相对提升置信区间（Relative Lift CI，适用于所有指标类型）

严禁直接用绝对 CI 上下限除以 $\hat{\mu}_c$（忽略分母 $\hat{\mu}_c$ 自身方差）。相对提升 $\hat{\Delta}_{\text{rel}} = \frac{\hat{\mu}_t - \hat{\mu}_c}{\hat{\mu}_c}$ 的置信区间统一采用 **Delta Method**：
$$\widehat{\text{Var}}(\hat{\Delta}_{\text{rel}}) = \frac{\widehat{\text{Var}}(\hat{\mu}_t)}{\hat{\mu}_c^2} + \frac{\hat{\mu}_t^2 \cdot \widehat{\text{Var}}(\hat{\mu}_c)}{\hat{\mu}_c^4}$$
$$\text{CI}_{\text{rel}} = \hat{\Delta}_{\text{rel}} \pm z_{1-\alpha/2}\sqrt{\widehat{\text{Var}}(\hat{\Delta}_{\text{rel}})}$$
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
| `M-1` | **大样本常规分布**：$n_c, n_t \ge 30$，偏度 $|\gamma_1| \le 2$ 且 Top 0.1% 占比 $\le 30\%$ | **Welch's t-test**（Welch-Satterthwaite 自由度 $\nu$） | $(\bar{y}_t - \bar{y}_c) \pm t_{1-\alpha/2, \nu}\sqrt{\frac{s_c^2}{n_c}+\frac{s_t^2}{n_t}}$ | 行业默认标准 |
| `M-2` | **大样本重尾 / 离群值**：$n \ge 30$，偏度 $|\gamma_1| > 2$ 或 Top 0.1% 占比 $> 30\%$ | `ROW_LEVEL`：**Winsorized Welch's t-test**（默认 99.5% 截尾）或 **BCa Bootstrap on Mean**；<br>`AGGREGATED`：**Welch's t-test** + 强制附加 `WARN_HEAVY_TAIL_NEED_RAW` | 对应 Winsorized t-CI / BCa Bootstrap CI / Welch t-CI | 避免无明细时假装截尾，也避免单个大户扭曲结论 |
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
  $$\theta = \frac{\text{Cov}_{\text{pooled}}(Y, X)}{\text{Var}_{\text{pooled}}(X)}, \quad Y_i^{\text{cuped}} = Y_i - \theta (X_i - \bar{X}_{\text{pooled}})$$
- **比率型指标线性化 CUPED（v1.1 新增）**：
  1. 用对照组（或合并）基线比率 $\hat{R}_0 = \bar{Y}_0 / \bar{X}_0$ 将实验期与实验前指标线性化：
     $$L_i^{\text{post}} = Y_i^{\text{post}} - \hat{R}_0 X_i^{\text{post}}, \quad L_i^{\text{pre}} = Y_i^{\text{pre}} - \hat{R}_0 X_i^{\text{pre}}$$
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

## 9. 聚类与 Switchback 实验路径（`TOPO_CLUSTER` / `TOPO_SWITCHBACK`，v1.1 新增）

| 拓扑 | 检验与标准误公式 | 样本量修正 |
| :--- | :--- | :--- |
| `TOPO_CLUSTER`（聚类数 $G \ge 20$） | **聚类稳健标准误（Cluster-Robust CR2 / Liang-Zeger）** 或 **聚类级加权 Welch's t** | $n_{\text{cluster}} = n_{\text{plain}} \times DEFF$，其中 $DEFF = 1 + (m - 1)\rho$（$m$ 为平均聚类大小，$\rho$ 为 ICC） |
| `TOPO_CLUSTER`（小聚类数 $G < 20$） | **聚类级聚合 + 精确置换检验（Cluster Permutation Test）** | 警告聚类数过少导致功效受限 |
| `TOPO_SWITCHBACK`（时间片数 $T \ge 30$） | **时间片聚合 + Newey-West (HAC) 自相关稳健标准误** | 考虑滞后阶数 $L$ 的残留自相关 |
| `TOPO_SWITCHBACK`（小时间片数 $T < 30$） | **精确随机化推断（Exact Randomization Inference / Fisher Permutation over Switchback Blocks）** | — |

---

## 10. 样本量与功效计算公式汇总

设配比 $1:k$，临界值 $z_\alpha, z_\beta$：
- **转化型**：$n_c = \frac{\left(z_\alpha \sqrt{\bar{p}(1-\bar{p})(1 + 1/k)} + z_\beta \sqrt{p_c(1-p_c) + p_t(1-p_t)/k}\right)^2}{(p_t - p_c)^2}$
- **均值型**：$n_c = \frac{(z_\alpha + z_\beta)^2 (\sigma_c^2 + \sigma_t^2 / k)}{\Delta^2}$
- **比率型**：将 Delta Method 单单元方差 $\sigma_R^2$ 代入均值型公式
- **A/B/n 多组**：$\alpha' = \alpha / K$（或 Dunnett 临界值），$N_{\text{total}} = n_c(1 + \sum k_j)$
- **CUPED 修正**：$\times (1 - R^2)$；**聚类修正**：$\times (1 + (m - 1)\rho)$

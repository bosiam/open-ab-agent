# open-ab-agent 状态机设计（v1）业界论文与最佳实践 Review 报告

本报告对照工业界 A/B 实验领域的核心论文与一线平台最佳实践（Google、Microsoft、Netflix、LinkedIn、Optimizely、Uber/Airbnb/DoorDash），对 `v1` 版四大状态机设计（`01`~`04` 及总览）进行系统性审视，按严重程度输出 **P0（统计严谨性与致命盲区）**、**P1（核心工业场景缺失）** 与 **P2（工程鲁棒性增强）** 三级改进清单。

---

## 1. 对标基准文献与最佳实践清单

| 领域 | 代表论文 / 业界实践 |
| :--- | :--- |
| 重叠实验与分层架构 | Tang et al. (Google, KDD 2010), *Overlapping Experiment Infrastructure: More, Better, Faster Experimentation* |
| 可信实验、OEC、Twyman 定律、残留效应 | Kohavi, Tang, Xu (2020), *Trustworthy Online Controlled Experiments*; Kohavi et al. (Microsoft, KDD 2012/2013) |
| SRM 诊断体系 | Fabijan et al. (Microsoft, KDD 2019), *Diagnosing Sample Ratio Mismatch in Online Controlled Experiments* |
| 触发分析与稀释效应 | Deng & Hu (Microsoft, KDD 2015), *Diluted Treatment Effect Estimation*; Kohavi et al., Counterfactual Triggering |
| 方差缩减（CUPED 与比率指标线性化） | Deng et al. (Microsoft, WSDM 2013), *Improving the Sensitivity of Online Controlled Experiments by Utilizing Pre-Experiment Data*; Jin & Ba (2023) |
| 序贯检验与随时有效推断 | Johari et al. (Optimizely, Management Science 2022), *Always Valid Inference*; Lan-DeMets Group Sequential Testing |
| 双边市场、聚类与 Switchback | Bojinov et al. (DoorDash / Harvard, Management Science 2023), *Design and Analysis of Switchback Experiments*; Netflix / Uber Cluster Randomization |
| 统计检验严谨性 | Delacre et al. (2017), *Why Psychologists Should by Default Use Welch's t-test*; Deng et al. (Delta Method & Relative Lift CI) |

---

## 2. P0 级问题（统计正确性与高危诊断盲区，必须修复）

### P0-1：灰度放量（Ramp-up）场景下，全局 SRM 校验与直接汇总会产生“假 SRM”与时间辛普森悖论
- **定位**：[04-diagnostics-fsm.md](./04-diagnostics-fsm.md)（`D1_RANDOMIZATION_CHECK`、`D4_METRIC_EVALUATION`）
- **问题分析**：
  - 真实业务中实验普遍按 `1% → 10% → 50%` 逐日放量。若按 `v1` 直接用全周期总样本量对比最终配比 `50/50`，会**必然误报 `E101_SRM_DETECTED`**。
  - 更隐蔽的是：当实验组与对照组比例随日期变化且大盘存在日度波动时，直接合并全周期数据会触发**时间维度的辛普森悖论（Simpson's Paradox over Time）**。
- **业界最佳实践（Fabijan et al., KDD 2019; Kohavi 2020）**：
  - 在 `D1` 增加**放量阶段识别**：若存在配比变更时间点，SRM 必须**按阶段/按日分段检验（Stage-wise SRM）**；
  - 在 `D4` 汇总指标时，对变配比实验强制切换为**按阶段分层加权估计（Stage-Stratified Estimator）**，或仅取稳定放量期数据。

### P0-2：统计学模块存在“静默切换估计量（Estimand Shift）”与两阶段预检缺陷
- **定位**：[03-stat-calc-fsm.md](./03-stat-calc-fsm.md)（`5.2 节` 路径 `M-3` 与 `M-4`）
- **问题分析**：
  1. `M-3` 中存在 `Levene 检验 → 切换 Student's t-test` 的两阶段预检。统计学界已证明条件切换会破坏第一类错误率（Delacre et al., 2017），应**无条件默认使用 Welch's t-test**。
  2. `M-4` 中在非正态小样本下自动从 Welch's t-test 切换为 **Mann-Whitney U 检验**。这在业务上是危险的：**Welch's t 检验的是均值差（Difference in Means），而 Mann-Whitney U 检验的是秩次/随机占优（Stochastic Dominance）**。对于 ARPU、GMV 等收入类指标，完全可能出现“秩次显著为正、但人均收入实际下降”的悖论。
- **修改建议**：
  - 严禁静默切换估计量。当用户目标是**均值差异**但样本小且非正态或重尾时，路由至 **Permutation Test on Mean / BCa Bootstrap on Mean / Winsorized Welch's t**；仅当用户显式接受“分布位置/中位数偏移”估计量时，才路由至 Mann-Whitney U。

### P0-3：相对提升置信区间（Relative Lift CI）缺少独立公式路由
- **定位**：[03-stat-calc-fsm.md](./03-stat-calc-fsm.md)（`5.1`、`5.2`、`10` 节）
- **问题分析**：
  - `v1` 的输出结构包含 `ci_relative`，但仅给出了绝对差值 CI 公式。若直接拿绝对 CI 上下限除以 $\hat{\mu}_c$，忽略了分母 $\hat{\mu}_c$ 自身的估计方差，在基线波动较大或样本量有限时会导致覆盖率失真。
- **修改建议**：
  - 明确规定相对提升 $\hat{\Delta}_{\text{rel}} = \frac{\hat{\mu}_t - \hat{\mu}_c}{\hat{\mu}_c}$ 的置信区间必须通过 **Delta Method（考虑分母方差）** 或 **Fieller 定理** 计算。

### P0-4：缺少 Google 重叠实验架构中的“跨层交互”与“桶复用残留效应（Carryover）”检查
- **定位**：[02-design-fsm.md](./02-design-fsm.md)（`E2`、`E5`）、[04-diagnostics-fsm.md](./04-diagnostics-fsm.md)（`D1`、`D5`）
- **问题分析**：
  - Google *Overlapping Experiment Infrastructure* (Tang et al., KDD 2010) 强调：正交层并非绝对无交互（例如推荐排序层与 UI 展示层），且实验结束后若不更换 Layer Salt 直接复用分流桶，会导致**残留效应（Carryover Effect）**污染下一个实验。
  - `v1` 尚未在设计评审和诊断归因中覆盖这两类高发问题。
- **修改建议**：
  - `02-design-fsm.md`：在 `E2` 补充 `Domain → Layer → Salt → Holdback` 模型，在 `E5` 增加 `DR08_BUCKET_REUSE_CARRYOVER`（检查是否更换 Hash Salt 或执行前置 A/A）；
  - `04-diagnostics-fsm.md`：在 `D5`（当接入外部实验平台具备同域其他正交层实验信息时）增加 `E505_CROSS_LAYER_INTERACTION`（检验当前实验与同期重叠实验的交互项）。

### P0-5：设计模块推荐了聚类（Cluster）与 Switchback，但统计学模块未覆盖对应计算路径
- **定位**：[02-design-fsm.md](./02-design-fsm.md)（`3.2 节`）与 [03-stat-calc-fsm.md](./03-stat-calc-fsm.md) 不一致
- **问题分析**：
  - 若用户在聚类随机化或 Switchback 实验中用普通用户级 Welch's t-test 算 P 值，会因忽略类内相关性（ICC $\rho$）或时间序列自相关性，导致标准误严重低估、假阳性率飙升至 30%~50%。
- **修改建议**：
  - 在 `03-stat-calc-fsm.md` 新增两种拓扑路径：
    - `TOPO_CLUSTER`：按聚类聚合（Cluster-level Aggregation）或 **Cluster-Robust 标准误（CR2）**；样本量公式乘以设计效应 $DEFF = 1 + (m - 1)\rho$。
    - `TOPO_SWITCHBACK`：按时间片聚合 + **Newey-West (HAC) 稳健标准误**，或当时间片数量较少时走 **精确随机化推断（Exact Randomization Inference / Fisher Permutation）**。

---

## 3. P1 级问题（工业界高频核心最佳实践缺失，强烈建议补充）

### P1-1：缺少“触发分析与效应稀释（Triggering & Dilution）”路径
- **定位**：[02-design-fsm.md](./02-design-fsm.md)、[04-diagnostics-fsm.md](./04-diagnostics-fsm.md)
- **依据**：Microsoft (Deng & Hu, KDD 2015) 与 LinkedIn 实践表明，仅对局部入口/低频场景生效的改动若在全量分流人群（ITT）上评估，效应会被大幅稀释（触发率 5% 时所需样本量膨胀 400 倍）。
- **修改建议**：
  - 设计阶段：若预估触发率 `< 20%`，强制建议埋点**反事实触发（Counterfactual Triggering）**；
  - 诊断阶段：在 `D4` 对 `O403_NO_EFFECT` 增加**稀释检查（`E407_EFFECT_DILUTION`）**——当全量不显著但触发率低且触发人群显著（同时无触发层 SRM）时，定性为“效应稀释”而非“策略无效”。

### P1-2：缺少“统计显著性 vs 业务显著性（Practical Significance / MVE）”及“护栏非劣效检验”
- **定位**：[04-diagnostics-fsm.md](./04-diagnostics-fsm.md)（`D4_METRIC_EVALUATION`）
- **依据**：大流量平台（千万级 DAU）下，+0.01% 的微小变化极易达到 $p < 0.001$，但无业务落地价值；反之，护栏指标（如延迟 +0.2ms）统计显著但完全在可接受容忍范围内。
- **修改建议**：
  - 引入**最小业务可行效应（MVE）**与**护栏容忍边界（Non-Inferiority Margin $\delta_{\text{NI}}$）**；
  - 区分**硬护栏（Hard Guardrail，如崩溃率、资损，触发即阻断）**与**软护栏（Soft Guardrail，如非劣效检验通过则放行，超边界再进入权衡 `O402`）**；
  - 在 `O401_CLEAR_WIN` 中细分“统计与业务双显著” vs “仅统计显著但低于 MVE（`O401b_STAT_SIG_BELOW_MVE`）”。

### P1-3：缺少 Twyman 定律（“好得/坏得不像真的”）异常拦截
- **定位**：[04-diagnostics-fsm.md](./04-diagnostics-fsm.md)（`D0` 或 `D4`）
- **依据**：Kohavi *Twyman's Law* —— “任何看起来特别惊人或过于美好的数字，大概率是错的”。
- **修改建议**：
  - 当检测到核心指标出现极端异常提升（例如 $|Z| > 10$ 或 $|\text{Lift}| > 5 \times \text{MDE}$ 且非预期）时，新增预警码 `E408_TWYMAN_SANITY_ALERT`，阻止直接输出无条件 `F_SHIP_RECOMMENDED`，强制提醒核查埋点双报、爬虫机器人流量、分母口径错误或数据 Join 重复。

### P1-4：CUPED 未覆盖比率型指标（Ratio Metric Linearization）
- **定位**：[03-stat-calc-fsm.md](./03-stat-calc-fsm.md)（`5.5 节`）
- **依据**：互联网实验中最常见的指标（CTR、点击转化、次均时长）多为比率型。通过线性化 $L_i = Y_i - \hat{R}_0 X_i$ 后即可无缝应用 CUPED 方差缩减。
- **修改建议**：将 `cuped` 的适用范围扩展至 `ratio` 指标（`线性化 → CUPED 调整 → Welch's t`）。

### P1-5：序贯检验（mSPRT vs GST）路由条件不够明确
- **定位**：[03-stat-calc-fsm.md](./03-stat-calc-fsm.md)（`第 8 节`）
- **依据**：mSPRT 适合连续流式实时监控，但在固定按天查看的场景下，**成组序贯检验（GST，如 Lan-DeMets O'Brien-Fleming）**的置信区间更窄、统计功效显著更高。
- **修改建议**：在 `C5_FORMULA_ROUTER` 中明确确定性切换规则：
  - 按天/按周离散查看且已知 $N_{\max}$ → 优先 **GST（O'Brien-Fleming $\alpha$-spending）**；
  - 实时流式监控或无预设 $N_{\max}$ → 走 **mSPRT（Always-Valid Inference）**。

---

## 4. P2 级问题（工程可落地性与状态机健壮性）

### P2-1：数据门禁需显式区分“汇总统计量（Aggregated）”与“用户级明细（Row-Level）”
- **定位**：[fsm-design-v1.md](./fsm-design-v1.md)（`ExperimentContext`）、[03-stat-calc-fsm.md](./03-stat-calc-fsm.md)（`C3_DATA_GATE`）
- **问题分析**：外部实验平台 API 通常只返回**聚合汇总数据**（`n, mean, var`），而 Winsorize、Bootstrap、Shapiro-Wilk、分位数检验、Logistic 回归等依赖**用户级明细数据**。
- **修改建议**：在 `ExperimentContext` 显式增加 `data_granularity: AGGREGATED | ROW_LEVEL`。门禁 `C3_DATA_GATE` 根据粒度做确定性判断：若所选计算路径强依赖 `ROW_LEVEL` 而当前仅有 `AGGREGATED`，直接触发 `F_MISSING_DATA_FEEDBACK` 提示上传明细或确认降级方案。

### P2-2：缺少 `max_clarify_turns` 超限后的确定性终态定义
- **定位**：[01-intent-fsm.md](./01-intent-fsm.md)
- **修改建议**：补充终态 `F_ABORT_INCOMPLETE_INPUT`——当连续追问/补数超过 `max_clarify_turns = 3` 仍缺少 Hard Required 数据时，安全终止会话并输出当前已收集上下文摘要，避免状态机陷入死循环或静默编造数据。

### P2-3：机器人/异常流量过滤状态标注
- **定位**：[04-diagnostics-fsm.md](./04-diagnostics-fsm.md)（`D0` / `D1`）
- **修改建议**：在 `ExperimentContext` 增加 `bot_filtered: boolean | unknown`，若未过滤爬虫或未知，在发现 SRM 或重尾异常时提示核查爬虫流量清洗。

---

## 5. 建议的 v1.1 升级执行顺序

1. **第一批（先修 P0）**：
   - 修复 `03-stat-calc-fsm.md` 中的两阶段预检与 Mann-Whitney 静默切换估计量问题；
   - 补齐 Relative Lift CI（Delta / Fieller）、Cluster & Switchback 统计计算公式；
   - 在 `04-diagnostics-fsm.md` 补齐放量阶段分段 SRM 与阶段分层汇总；
   - 在 `02` 与 `04` 补齐 Google 重叠实验跨层交互与桶复用残留效应检查。
2. **第二批（再补 P1 & P2）**：
   - 补齐触发分析/稀释效应、业务显著性（MVE）与硬/软护栏非劣效检验、Twyman 定律告警、比率指标 CUPED 线性化、GST vs mSPRT 路由规则及 `data_granularity` 门禁。

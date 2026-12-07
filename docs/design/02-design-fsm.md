# 模块二：实验设计状态机详细设计（Experiment Design FSM，v1.1）

本文档完整细化 `open-ab-agent` 实验设计模块的**全路径状态流转、Google 重叠实验分层与拓扑选型（A/B / A/B/n / 多因素 / 聚类或 Switchback）、反事实触发设计、硬/软护栏与业务显著性（MVE）、强制缺失信息门禁、样本量联动计算及上线前风险评审**。

---

## 1. 全路径状态转移图

```mermaid
flowchart TD
    E0["E0_DESIGN_SUBINTENT<br/>锁定设计子路径<br/>(新建 | 仅算样本量 | 方案评审)"]
    E1["E1_DESIGN_DATA_GATE<br/>实验设计强制信息门禁"]
    E2["E2_TOPOLOGY_AND_UNIT<br/>实验拓扑、重叠层(Domain/Layer/Salt)与分流单元决策"]
    E3["E3_METRIC_HIERARCHY<br/>指标体系、MVE、硬/软护栏与触发口径校验"]
    E4["E4_POWER_AND_DURATION<br/>调用统计学计算模块<br/>估算样本量(含DEFF/多重校正)、MDE与观测周期"]
    E5["E5_PRELAUNCH_RISK_GATE<br/>上线前风险前置评审<br/>(桶复用残留 / 触发稀释 / 周期 / 护栏 / 网络效应)"]
    E6["E6_DESIGN_SYNTHESIS<br/>输出结构化实验设计方案 / 评审报告"]

    F_MISS(["F_MISSING_DATA_FEEDBACK<br/>强制反馈缺失设计信息/基线数据"])
    F_DESIGN(["F_DESIGN_READY<br/>输出可执行实验方案"])
    F_REVIEW(["F_REVIEW_REPORT<br/>输出方案评审意见与修改清单"])

    E0 --> E1
    E1 -->|必需槽位或基线数据缺失| F_MISS
    E1 -->|子路径=DESIGN_POWER 且 门禁通过| E4
    E1 -->|子路径=DESIGN_NEW 或 DESIGN_REVIEW 且 门禁通过| E2

    E2 --> E3
    E3 --> E4
    E4 -->|缺流量/方差等计算参数| F_MISS
    E4 -->|子路径=DESIGN_POWER| F_DESIGN
    E4 -->|子路径=DESIGN_NEW / DESIGN_REVIEW| E5

    E5 --> E6
    E6 -->|子路径=DESIGN_NEW| F_DESIGN
    E6 -->|子路径=DESIGN_REVIEW| F_REVIEW
```

---

## 2. 节点一：设计子路径强制数据门禁（`E1_DESIGN_DATA_GATE`）

| 子路径 | 必需信息（Hard Required） | 可选增强信息（Soft Optional，缺失须明示） |
| :--- | :--- | :--- |
| `DESIGN_NEW`（从零设计） | 1. 业务目标与实验假设<br>2. 核心指标名称与类型（转化/均值/比率）<br>3. 核心指标基线值（连续型须含基线标准差 $\sigma$，比率型须含 Delta 方差）<br>4. 分流单元候选（如 `user_id` / `device_id`） | 硬/软护栏指标与非劣效边界、业务可行最小效应 `MVE`、日均可用流量、预估触发率、目标 MDE、实验组数量、历史协变量相关性 $R^2$、是否存在双边/社交网络效应 |
| `DESIGN_POWER`（仅算样本量/周期） | 1. 指标类型<br>2. 基线值（均值型须含 $\sigma$，比率型须含 Delta 方差）<br>3. 目标 MDE<br>4. $\alpha$ 与 `Power`（如未提供，强制反馈请用户确认是否采用 `0.05 / 0.80`） | 日均流量与分流比例（若用户要求算“跑几天”则升级为 Hard Required）、实验组数 $K$、不等分流比 $k$、聚类数与类内相关性 $\rho$（聚类实验时升级为 Hard Required） |
| `DESIGN_REVIEW`（已有方案评审） | 方案文档或平台草稿配置（至少包含：分组设计、核心指标、预期周期或样本量、分流单元） | 历史基线方差、同域/同层其他在线实验列表、Layer Hash Salt 轮换记录、灰度放量计划 |

- **强制规则**：任何 Hard Required 缺失，直接进入 `F_MISSING_DATA_FEEDBACK` 列出具体缺项与补充方式，绝不凭空编造基线值或方差。

---

## 3. 节点二：实验拓扑、重叠分层与分流单元决策（`E2_TOPOLOGY_AND_UNIT`）

### 3.1 实验拓扑与 Google 重叠实验分层模型（Domain → Layer → Salt → Holdback）

| 条件 | 选定拓扑 / 分层策略 | 附加设计约束 |
| :--- | :--- | :--- |
| 单一策略变动，1 对照 vs 1 实验 | `TOPO_2ARM`（标准 A/B） | 默认 50%/50% 等分流以最大化统计功效 |
| 单一因素下有 $K \ge 2$ 个候选方案 | `TOPO_MULTI_ARM`（A/B/n） | 锁定多重对比策略（Dunnett / Holm-Bonferroni），并在 `E4` 计入多重检验样本量损耗 |
| 同时测试 $\ge 2$ 个独立变量且存在潜在交互 | `TOPO_FACTORIAL`（全因子 $A \times B$） | 要求每个 Cell 均有足够样本；若流量不足以支持交互检验，则建议改为正交分层 |
| 同业务模块多个互斥改动同时排期 | `LAYER_MUTUAL_EXCLUSIVE` | 放入同一流量层互斥分流，明确配额；**复用旧实验桶时必须更换 Layer Hash Salt** 防止残留效应（Carryover） |
| 不同业务模块无强交互的并行实验 | `LAYER_ORTHOGONAL`（独立 Hash Seed） | 放入同一 Domain 下不同正交层，复用全量流量；若涉及潜在耦合模块（如推荐排序层 × 广告展示层），登记跨层交互监控 |
| 需评估长期累计收益或广告疲劳 | `HOLDBACK_LAYER`（长期反转层） | 预留 1%~5% 长期 Holdback 桶，隔离短期新奇效应 |

### 3.2 分流单元、触发口径与干扰（Interference）判定

| 场景特征 | 推荐分流单元与方法 | 风险/锁定码 |
| :--- | :--- | :--- |
| 常规 C 端独立用户决策，无跨用户干扰 | `user_id`（已登录）或 `device_id`（未登录） | `UNIT_STANDARD` |
| 指标统计粒度小于分流单元（如按用户分流、看曝光级 eCPM / 点击率） | 保持分流单元为 `user_id`，强制锁定指标类型为 **比率型（`ratio`）**，后续必须用 Delta Method | `UNIT_RATIO_LOCKED` |
| 预估触发率 `< 20%`（如第 10 关复活激励、特定入口改版） | 强制要求埋点 **反事实触发（Counterfactual Triggering）**，在 `E4` 同时给出全量 ITT 与触发人群所需样本量对比 | `TRIGGER_COUNTERFACTUAL_REQUIRED` |
| 存在双边市场供需抢占或强社交网络效应（如公会/好友互助） | 警告用户级分流违背 SUTVA，推荐 **聚类随机化（`TOPO_CLUSTER`，按城市/公会/服务器）** 或 **时间片轮转（`TOPO_SWITCHBACK`）** | `RISK_NETWORK_INTERFERENCE` |

---

## 4. 节点三 & 节点四：指标体系与样本量联动计算（`E3` → `E4`）

1. **`E3_METRIC_HIERARCHY`**：
   - **核心指标与决策规则**：核心指标 $> 1$ 时，强制明确 `decision_rule`（`Any-Win` 走 FWER 校正 / `All-Win` 走 IUT / 拆分为 1 主 + 多辅）。
   - **业务显著性（MVE）**：建议用户明确最小业务可行效应（MVE），区分大流量下的“统计显著但无业务价值”。
   - **硬护栏 vs 软护栏**：区分**硬护栏（Hard Guardrail，如 Crash/ANR/资损，一票否决）**与**软护栏（Soft Guardrail，如留存/在线时长，支持配置非劣效容忍边界 $\delta_{\text{NI}}$）**；未配置护栏时输出建议清单。
2. **`E4_POWER_AND_DURATION`**：
   - 调用 **模块三（统计学计算状态机）的 `sample_size` 路径**（若为 `TOPO_CLUSTER`，样本量乘以设计效应 $DEFF = 1 + (m - 1)\rho$）。
   - 预估周期 `< 7` 天 → 自动触发 `R_DESIGN_MIN_CYCLE`：建议拉长至至少 `7` 天（覆盖完整自然周）。
   - 预估周期 `> 30` 天 → 输出确定性可行性优化分支：
     1. 启用 **CUPED**（列出 $R^2=0.3 / 0.5$ 时可缩短的天数）；
     2. 放宽目标 MDE 或选用更灵敏的代理核心指标（Proxy Metric）；
     3. 扩大流量占比、减少实验组数 $K$ 或改用反事实触发人群评估。

---

## 5. 节点五：上线前风险前置评审清单（`E5_PRELAUNCH_RISK_GATE`）

所有新建方案与评审方案均逐条过检，输出确定性风险码：

| 风险码 | 触发条件 | 严重度 | 确定性修改建议 |
| :--- | :--- | :--- | :--- |
| `DR01_UNDERPOWERED_PLAN` | 计划样本量低于 `E4` 计算所需最小样本量 | `HIGH` | 延长周期、增大流量占比或引入 CUPED |
| `DR02_CYCLE_TOO_SHORT` | 计划运行时长 `< 7` 天 | `MEDIUM` | 延长至至少 1 个完整自然周 |
| `DR03_NO_GUARDRAIL` | 未设置任何护栏指标 | `MEDIUM` | 补充技术稳定性（硬护栏）与核心业务底线（软护栏） |
| `DR04_MULTI_METRIC_NO_RULE` | 多个核心指标但未定义多重检验/决策规则 | `HIGH` | 明确主指标或启用 Holm-Bonferroni |
| `DR05_RATIO_MISCLASSIFIED` | 曝光/PV 级比率指标误按普通转化率/均值设计样本量 | `HIGH` | 切换为比率型指标并用 Delta 方差重算样本量 |
| `DR06_INTERFERENCE_RISK` | 双边市场/社交场景使用普通用户级分流 | `HIGH` | 切换聚类随机化（`TOPO_CLUSTER`）或 `TOPO_SWITCHBACK` |
| `DR07_NO_AA_OR_RAMPUP` | 大流量高风险改动直接 50% 放量且无灰度/A/A 计划 | `MEDIUM` | 建议走小流量灰度（1% → 10% → 50%）并登记放量计划 `ramp_schedule` |
| `DR08_BUCKET_REUSE_CARRYOVER` | 复用历史实验分流桶但未更换 Hash Salt 且无前置 A/A 校验 | `HIGH` | 更换 Layer Hash Salt 或执行上线前 A/A 检验以排除残留效应（Carryover） |
| `DR09_LOW_TRIGGER_NO_COUNTERFACTUAL` | 预估触发率 `< 20%` 但未规划反事实触发埋点 | `MEDIUM` | 补充对照组与实验组一致的反事实触发日志，防止效应稀释 |

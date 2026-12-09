# 模块二：实验设计状态机详细设计（Experiment Design FSM，v1.3 瘦身务实版）

> **v1.3 瘦身原则（反伪需求）**：砍掉“要求用户手工填一堆统计开关、再复读教科书建议”的重型纯文本填表流程。实验设计模块严格聚焦 **2 个真正替人省时间、防翻车的确定性场景**：
> 1. **`DESIGN_FEASIBILITY`（自动查数估算）**：用户只说目标指标与期望提升，Agent **优先自动从平台/指标系统拉取近 14 天真实基线、方差、流量与触发率**，算清“能不能跑、要跑几天、跑不动怎么缩短”；
> 2. **`DESIGN_PRELAUNCH_AUDIT`（平台草稿上线前体检）**：直接读取 `open-ab-platform` 草稿配置 + 同层线上实验 + 历史 Salt 记录，自动抓出**人肉看不出来的配置冲突与统计坑**（无真实草稿配置时不空转）。

---

## 1. 全路径状态转移图（极简 4 节点）

```mermaid
flowchart TD
    E0["锁定设计模式<br/>查数估算 或 平台草稿体检"]
    E1["自动查数与最小门禁<br/>优先拉取平台草稿/近14天基线/历史受众线索"]
    E2["样本量与周期可行性计算<br/>含多组/小桶/聚类/滞后成熟期/缩短方案"]
    E3["平台草稿上线前自动体检<br/>对照平台事实检查12项配置硬伤"]

    F_MISS(["缺数阻断反馈<br/>缺基线流量或未绑定草稿"])
    F_FEAS(["输出可行性结论<br/>含缩短方案/推荐受众/建单提案"])
    F_AUDIT(["输出草稿体检报告<br/>含风险清单与配置修复项"])

    E0 --> E1
    E1 -->|"缺必需基线或无草稿配置"| F_MISS
    E1 -->|"数据齐备"| E2
    E2 -->|"查数估算模式"| F_FEAS
    E2 -->|"平台草稿体检模式"| E3
    E3 --> F_AUDIT
```

### 1.1 逐节点可 Review 规格总表（Node Contract Matrix）

> 所有节点均**零 LLM 依赖**，完全基于 `ExperimentContext`、`MetricCatalogProvider`、`ExperimentMetaProvider` 与 `GlobalThresholds` 执行纯 Python 确定性逻辑。

| 中文节点名 | 类型 & 确定性 | 依赖输入字段 | 确定性决策 / 计算逻辑 | 写回产物 | 出边路由条件 | 工程标识 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **锁定设计模式** | 纯规则（零 LLM） | `sub_intent`, `experiment_id`, `stage` | 含草稿 ID 或配置文档 → 平台草稿体检；否则 → 自动查数估算 | `design_state.mode` | 无条件 → 自动查数与最小门禁 | `E0_MODE_RESOLVE` |
| **自动查数与最小门禁** | 自动查数 + 门禁（零 LLM） | `mode`, `experiment_id`, `design_spec`, 平台/指标 SPI, 历史沉淀库 | **① 自动查数**：拉取草稿配置、同层线上实验、近 14 天真实基线/方差/流量/触发率及指标语义；<br>**② 历史受众检索（可选）**：从历史复盘检索同类高敏受众规则（附出处）并拉取该受众真实流量；<br>**③ 最小门禁**：仅自动拉取仍缺必需项时阻断 | 补全后的上下文、`audience_candidates`、缺失清单 | 缺必需项 → 缺数阻断反馈；否则 → 可行性计算 | `E1_AUTO_FETCH_AND_GATE` |
| **样本量与周期可行性计算** | 纯数学（零 LLM） | 基线均值/方差、MDE、α/Power、日均流量、推荐受众、滞后窗口 $W$ | 调用统计内核算样本量与总周期（含 $+W$ 天）；并排对比「全量 vs 推荐受众」天数；`< 7` 天提醒补满自然周；`> 30` 天算出触发人群/推荐受众/CUPED/放宽 MDE 量化缩短天数 | 样本量与周期计划、受众对比、缩短方案、建单提案 | 查数估算模式 → 输出可行性结论；草稿体检模式 → 上线前自动体检 | `E2_FEASIBILITY_CALC` |
| **平台草稿上线前自动体检** | 纯规则（零 LLM） | 草稿配置、同层实验、Salt 记录、近 14 天基线、功效计算结果、域包 | 对照平台真实事实，逐条求值 12 项确定性硬伤规则（功效不足、周期过短、缺护栏、比率误配、旧桶未换 Salt、低触发未埋反事实、Holdout/对调/Switchback 配置缺陷等） | 风险清单（`risk_findings`） | 无条件 → 输出草稿体检报告 | `E3_PRELAUNCH_AUDIT` |

---

## 2. 节点一：自动查数优先与最小门禁（`E1_AUTO_FETCH_AND_GATE`）

| 模式 | 自动拉取（优先通过 SPI 完成，不问用户） | 仅当自动拉取失败/未接平台时的最小 Hard Required |
| :--- | :--- | :--- |
| `DESIGN_FEASIBILITY`（查数估算） | 从 `MetricCatalogProvider` 拉 `MetricSpec`（指标类型、滞后窗口 $W$）与近 14 天真实基线均值/方差/日均流量/场景触发率 | 1. 指标类型与基线值（均值型含 $\sigma$，比率型含 Delta 方差）<br>2. 目标 MDE<br>3. 日均流量（仅在需要估算“跑几天”时必需）<br>4. $\alpha$ 与 `Power`（未给时请确认是否采用 `0.05 / 0.80`） |
| `DESIGN_PRELAUNCH_AUDIT`（草稿体检） | 从 `ExperimentMetaProvider` 拉草稿完整配置、同域/同层线上实验列表、历史桶 Salt 轮换记录；从 `MetricCatalogProvider` 拉近 14 天真实基线与流量 | 必须提供平台草稿 `experiment_id` 或导出的完整配置 JSON（**无真实配置直接阻断，绝不空转复读通用建议**） |

---

## 3. 节点二：样本量、周期与量化缩短方案（`E2_FEASIBILITY_CALC`）

1. **统一调用统计内核 `stats/power.py`**，自动覆盖：
   - **指标类型**：转化型、均值型、比率型（Delta 方差）；
   - **实验结构**：标准 50/50、多组 A/B/n（$\alpha$ 校正）、不对称小桶 $1:k$（Holdout 3% vs 97%）、聚类实验（$\times DEFF = 1 + (m-1)\rho$）；
   - **滞后指标成熟期**：若 `MetricSpec.cohort_window_days = W > 0`（如 D14/D30 留存），最小总周期 $D_{\text{total}} = \lceil N_{\text{total}} / \text{daily\_traffic} \rceil + W$。
2. **可行性确定性判定与历史受众联动**：
   - **历史高敏受众规则推荐（可选，零编造、须附出处）**：若 `E1` 从历史实验结论库（如过往 `D5` 沉淀的 `E503_HETEROGENEOUS_EFFECT` 异质性结论）或团队复盘文档中命中同类实验在特定维度（如 `reg_days >= 7` 老客、`tier1_geo` 等）效应更显著/护栏更安全，则用该受众的真实流量与基线在 `E2` 中**并排量化对比「全量人群 vs 推荐受众规则」的样本量与天数**，供用户一键带入建草稿的 `audience_rule`；无历史沉淀时静默跳过。
   - `duration_days < min_cycle_days (7)` → 打标 `R_DESIGN_MIN_CYCLE`，建议至少跑满 `7` 天覆盖完整自然周；
   - `duration_days > 30`（非长期 Holdout 场景）→ 直接基于当前真实基线与流量算出量化缩短方案：
     1. **触发人群 / 历史高敏受众圈选**：对比全量 ITT vs 仅圈触发人群或推荐受众规则所需天数；
     2. **CUPED 缩减**：给出 $R^2 = 0.3 / 0.5$（或平台查出的真实历史 $R^2$）下缩短后的天数；
     3. **MDE / 代理指标**：给出放宽 MDE 后的天数，或基于 `MetricSpec.decomposition` 推荐更灵敏的代理指标。

---

## 4. 节点三：平台草稿上线前自动体检清单（`E3_PRELAUNCH_AUDIT`）

只保留**可对照真实草稿配置与平台事实自动检出**的 12 条高信号硬伤规则：

| 风险码 | 严重度 | 自动校验条件（基于草稿配置 + 平台拉取事实） | 确定性修复建议 |
| :--- | :--- | :--- | :--- |
| `DR01_UNDERPOWERED_PLAN` | `HIGH` | 草稿计划样本量 `< E2` 基于近 14 天真实数据算出的最小样本量（不对称小桶按 $1:k$ 核算） | 延长计划周期、提高流量占比、改用触发人群或启用 CUPED |
| `DR02_CYCLE_TOO_SHORT` | `MEDIUM` / `HIGH` | 常规实验计划时长 `< 7` 天；或含滞后窗口 $W$ 指标但总时长 $\le W$ 天（满窗样本为 0） | 常规实验至少跑满 7 天；滞后指标总时长须严格大于 $W$ 天 |
| `DR03_NO_GUARDRAIL` | `MEDIUM` | 草稿未配置任何护栏指标 | 按 `DomainPack` 补充硬护栏（如 Crash/ANR）与软护栏（如留存非劣效边界） |
| `DR04_MULTI_METRIC_NO_RULE` | `HIGH` | 草稿配置 $> 1$ 个核心指标但未设置 `decision_rule` 或多重校正策略 | 明确 1 个主指标，或声明 `Any-Win (Holm)` / `All-Win (IUT)` |
| `DR05_RATIO_MISCLASSIFIED` | `HIGH` | `MetricSpec` 为比率型（如 `ecpm`、`ad_fill_rate`），但草稿检验方法误配为普通均值/比例检验 | 切换为比率型 Delta Method，避免上线后标准误低估、假阳性虚高 |
| `DR06_INTERFERENCE_RISK` | `HIGH` | 双边市场/竞价预算池/社交裂变草稿仍配置普通用户级分流 | 切换按聚类单元分流（`TOPO_CLUSTER`）或时空交错（`TOPO_SWITCHBACK`） |
| `DR07_NO_RAMPUP_HIGH_TRAFFIC` | `MEDIUM` | 大流量高风险草稿直接配置 50% 放量且未登记 `ramp_schedule` | 建议配置灰度放量阶梯（如 1% → 10% → 50%）并登记阶段配比 |
| `DR08_BUCKET_REUSE_CARRYOVER` | `HIGH` | **平台层记录**显示复用刚下线实验桶且未更换 `hash_salt`（且无前置 A/A） | 立即更换 Layer Hash Salt 重新洗牌，防止上轮实验残留污染 |
| `DR09_LOW_TRIGGER_NO_COUNTERFACTUAL` | `MEDIUM` | **历史近 14 天触发率 `< 20%`** 但草稿未配置反事实触发埋点 | 补充对照组与实验组对称的反事实触发埋点，防止全量 ITT 效应稀释 |
| `DR10_HOLDOUT_CONFIG_DEFECT` | `HIGH` | Holdout/反转桶草稿未配置在 `baseline_domain`/跳过路由（错放单正交层）、比例超出 `[0.5%, 10%]`、未验超时兜底基线、未透传 `holdout_flag` 或未声明 `baseline_evolution_policy` | 修正隔离域/跳过路由、收敛比例至 1%～5%、验证超时兜底走基线并补齐策略声明 |
| `DR11_REVERSAL_ON_NEGATIVE_EXP` | `HIGH` | **关联第一阶段实验结论为负向**，却配置发起 A/B 对调验证（`TOPO_REVERSAL_TEST`） | **硬拦截**：负向实验严禁对调，防止将损伤扩散至原对照组 |
| `DR12_SWITCHBACK_CONFIG_DEFECT` | `HIGH` | `TOPO_SWITCHBACK` 草稿未设开头 Burn-in 丢弃窗口（`burn_in_min == 0`），或采用严格 `T-C-T-C` 周期交替序列 | 增设 Burn-in 窗口消化在途残留，并改用按小时段分层随机化序列防峰谷共振 |

---

## 5. 两个真实场景端到端演练（零空转）

### 演练 1：`DESIGN_FEASIBILITY`（一句话查数算账）
- **用户只说一句话**：“我想改第 10 关复活弹窗，核心看 `arpdau`，想提 3%，能跑吗？要开多少流量跑几天？”（**用户没填方差、没填 DAU、没填触发率**）
- **逐节点轨迹**：
  1. `E0` → 锁定 `DESIGN_FEASIBILITY`。
  2. `E1` → **自动调 SPI** 查得近 14 天真实数据：`arpdau` 均值 `$0.085`、`σ = $0.21`、全量日均 DAU `50,000`、第 10 关日均触发 `4,000` 人（`8%`）、历史协变量 $R^2 = 0.42$；同时检索 L3 历史沉淀文档，命中过往实验 `exp_088` / `exp_102` 的异质性结论（`E503`：**注册 ≥ 7 天老客对激励/插屏策略敏感度更高且无 D1 留存损伤**），同步拉取 `reg_days >= 7` 受众的真实流量与基线 → 门禁通过。
  3. `E2` → 算出：
     - 按全量 50/50 跑，检出 +3% 需 **68 天**（不可行）；
     - 给出基于真实数据与历史经验的可行解：① **仅圈第 10 关反事实触发人群 + 开 CUPED（$R^2=0.42$）→ 11 天即可达标**；② **结合历史复盘（`exp_088`/`exp_102`）定向圈选老客（`reg_days >= 7`）+ 触发人群 → 14 天达标且规避新客留存风险**；③ 若必须全量跑，14 天内最小可检测效应（MDE）为 `+6.6%`。
  4. 终态 `F_FEASIBILITY_READY` → 输出简洁结论 + 可选 `ActionProposal (CREATE_EXPERIMENT_DRAFT, 含 audience_rule)`，问用户是否按推荐受众规则在 `open-ab-platform` 建草稿。

### 演练 2：`DESIGN_PRELAUNCH_AUDIT`（平台草稿一键体检）
- **用户只发一个草稿 ID**：“帮我上线前检查一下 `exp_iaa_draft_1024`。”（**用户没手工汇报任何坑**）
- **逐节点轨迹**：
  1. `E0` → 锁定 `DESIGN_PRELAUNCH_AUDIT`。
  2. `E1` → **自动调 `open-ab-platform` SPI** 拉取草稿配置、同层线上实验列表、Salt 轮换记录与近 14 天基线，查出 4 个客观事实：
     - 所在 `layer_ad_01` 昨天刚下线实验且 `hash_salt` 未更换；
     - 计划跑 `3` 天，目标指标 `ecpm` 在草稿里配置了普通均值检验；
     - 护栏列表为空。
  3. `E2` → 按 `ecpm` 的真实 Delta 方差重算最小周期为 `9` 天（草稿 3 天严重不足）。
  4. `E3` → 自动命中 `DR01_UNDERPOWERED_PLAN`、`DR02_CYCLE_TOO_SHORT`、`DR03_NO_GUARDRAIL`、`DR05_RATIO_MISCLASSIFIED`、`DR08_BUCKET_REUSE_CARRYOVER`。
  5. 终态 `F_AUDIT_REPORT` → 精准列出上述 5 个硬伤及对应的平台配置修改项（不放行上线）。

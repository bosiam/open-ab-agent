# 模块一：意图识别状态机详细设计（Intent Recognition FSM，v1.2）

本文档完整细化 `open-ab-agent` 意图识别模块的**全量用户输入路径、多意图调度、隐式生命周期推断（含长期 Holdout / 反转桶周期复盘）、强制缺失反馈、断点恢复与防死循环安全终止机制**。

---

## 1. 全量意图与子意图枚举

| 主意图编码 | 子意图编码 | 典型用户输入示例 | 路由目标 |
| :--- | :--- | :--- | :--- |
| `INTENT_DESIGN` | `DESIGN_NEW` | “我想给首页改版设计一个 A/B 实验” | 实验设计状态机（新建路径） |
| `INTENT_DESIGN` | `DESIGN_POWER` | “转化率 5%，想检测 5% 相对提升，需要多少样本和跑几天？” | 实验设计状态机（样本量快速路径 → 调用统计模块） |
| `INTENT_DESIGN` | `DESIGN_REVIEW` | “帮我评审这份实验方案有没有漏洞” + 上传方案文档 / 平台草稿 ID | 实验设计状态机（方案评审路径） |
| `INTENT_DESIGN` | `DESIGN_HOLDOUT` | “帮广告变现线设计一个季度 3% 全局 Holdout / 推全后留 5% 反转桶 / A/B 对调验证方案” | 实验设计状态机（Holdout / 反转 / Switchback 专属选型与防污染路径） |
| `INTENT_DIAGNOSE` | `DIAG_HEALTH` | “帮我检查实验分流有没有 SRM 或埋点问题” | 问题诊断状态机（健康度优先路径） |
| `INTENT_DIAGNOSE` | `DIAG_METRIC_DROP` | “核心转化率跌了 3%，帮我定位原因” | 问题诊断状态机（异常归因路径，强依赖切片门禁） |
| `INTENT_DIAGNOSE` | `DIAG_DECISION` | “实验跑完 14 天了，能推全吗？” | 问题诊断状态机（全量评估与决策路径） |
| `INTENT_DIAGNOSE` | `DIAG_HOLDOUT_AUDIT` | “Q3 广告线 3% Holdout 跑满 30 天了，帮我复盘累计净增量并决定是否刷新基线” | 问题诊断状态机（`DIAG_HOLDOUT_AUDIT` 长期 Holdout 复盘路径） |
| `INTENT_DIAGNOSE` | `DIAG_REVERSE_MONITOR` | “插屏策略已推全 95%，5% 反转桶跑了 30 天，滞后留存正常吗、可以关闭反转桶吗？” | 问题诊断状态机（`DIAG_REVERSE_MONITOR` 反转桶长期监控路径） |
| `INTENT_STAT_CALC` | `STAT_CUSTOM` | “用这批数据帮我算 P 值、95% CI 和 CUPED” | 统计学计算状态机 |
| `INTENT_STAT_CALC` | `STAT_MULTI_COMPARE` | “这 4 个实验组两两对比做多重检验校正” | 统计学计算状态机（多重对比路径） |
| `INTENT_STAT_CALC` | `STAT_FACTORIAL` | “分析这个 2×2 多因素实验的主效应和交互效应” | 统计学计算状态机（多因素路径） |
| `INTENT_DATA_INGEST` | `INGEST_UPLOAD` / `INGEST_CONNECT` | “我上传了一份实验 CSV / 绑定外部平台实验 exp_1024” | 数据接入与校验处理器 |
| `INTENT_KNOWLEDGE_QA` | `QA_CONCEPT` | “什么是辛普森悖论？Holdout 和反转桶有什么区别？” | 知识问答处理器 |
| `INTENT_AMBIGUOUS` | `AMBIG_MULTI` / `AMBIG_UNCLEAR` | “帮我看看这个实验”且无任何数据；或同时问多个冲突任务 | `F_CLARIFY_INTENT` |
| `INTENT_OUT_OF_SCOPE` | `OOS_GENERAL` | 与 A/B 实验无关的请求 | `F_OUT_OF_SCOPE` |

---

## 2. 状态转移全路径图

```mermaid
stateDiagram-v2
    [*] --> S0_INIT
    S0_INIT --> S1_RESUME_CHECK

    S1_RESUME_CHECK --> F_ABORT_INCOMPLETE_INPUT: clarify_turn > max_clarify_turns(3)
    S1_RESUME_CHECK --> S2_CONTEXT_LOAD: 携带 resume_token 且补充了文件/平台ID
    S1_RESUME_CHECK --> S4_DATA_GATE: 携带 resume_token 且补充了文本参数
    S1_RESUME_CHECK --> S1b_INPUT_PRECHECK: 新会话 / 无 resume_token

    S1b_INPUT_PRECHECK --> F_REJECT_INVALID: 空输入 / 乱码
    S1b_INPUT_PRECHECK --> S2_CONTEXT_LOAD: 含手动上传文件或外部平台ID
    S1b_INPUT_PRECHECK --> S3_INTENT_CLASSIFY: 仅自然语言文本

    S2_CONTEXT_LOAD --> F_MISSING_DATA_FEEDBACK: 解析失败 / 平台鉴权或拉取失败
    S2_CONTEXT_LOAD --> S2b_SCHEMA_CONFIRM: 手动上传存在列名或单位歧义
    S2_CONTEXT_LOAD --> S3_INTENT_CLASSIFY: 归一化为 ExperimentContext 成功

    S2b_SCHEMA_CONFIRM --> S3_INTENT_CLASSIFY: 用户确认字段映射与单位(interrupt 恢复)

    S3_INTENT_CLASSIFY --> F_OUT_OF_SCOPE: 非A/B领域
    S3_INTENT_CLASSIFY --> F_HANDOFF_INGEST: 仅数据接入/格式校验
    S3_INTENT_CLASSIFY --> F_HANDOFF_QA: 纯方法论问答(无实验上下文)
    S3_INTENT_CLASSIFY --> S3b_MULTI_INTENT_RESOLVE: 命中多个主意图
    S3_INTENT_CLASSIFY --> F_CLARIFY_INTENT: 意图不明且无法由上下文推断
    S3_INTENT_CLASSIFY --> S4_DATA_GATE: 单一主意图锁定(显式或推断)

    S3b_MULTI_INTENT_RESOLVE --> S4_DATA_GATE: 存在确定性先后依赖(如 先统计计算->再诊断)
    S3b_MULTI_INTENT_RESOLVE --> F_CLARIFY_INTENT: 存在冲突意图(如 同时新建设计与诊断同一未明实验)

    S4_DATA_GATE --> F_ABORT_INCOMPLETE_INPUT: 缺数且已达最大追问轮次(3)
    S4_DATA_GATE --> F_MISSING_DATA_FEEDBACK: 入口必需信息或数据缺失(强制反馈)
    S4_DATA_GATE --> F_ROUTE_DESIGN: 门禁通过 -> 实验设计状态机
    S4_DATA_GATE --> F_ROUTE_DIAGNOSE: 门禁通过 -> 问题诊断状态机
    S4_DATA_GATE --> F_ROUTE_STAT_CALC: 门禁通过 -> 统计学计算状态机
```

---

## 3. 全路径确定性规则明细

### 3.1 断点恢复与防死循环安全终止（`S1_RESUME_CHECK`）
- 当上一轮因缺失信息/数据进入 `F_MISSING_DATA_FEEDBACK` 时，系统下发 `resume_token` 并持久化当前 `ExperimentContext`、`blocked_node` 与 `clarify_turn` 计数。
- 用户补充文件/外部平台 ID 或文本槽位后，状态机合并新旧上下文，直接跳回原阻塞节点继续校验，不重复走全流程。
- **防死循环终止（`F_ABORT_INCOMPLETE_INPUT`）**：当连续追问/补数轮次超过 `max_clarify_turns = 3` 仍缺少 Hard Required 信息时，强制进入 `F_ABORT_INCOMPLETE_INPUT`，安全终止会话并输出当前已收集上下文摘要与剩余缺失项清单，**严禁静默编造数据继续执行**。

### 3.2 数据加载、脏数据映射确认与归一化（`S2_CONTEXT_LOAD` & `S2b_SCHEMA_CONFIRM`）
- **手动上传路径**：支持 CSV / Excel / JSON / Markdown 文档解析，自动抽取分组表、指标统计量、分天数据、切片数据与实验元信息；若解析报错（编码错误、列名无法映射、空表），强制进入 `F_MISSING_DATA_FEEDBACK`（错误码 `INGEST_PARSE_ERR`），返回标准模板与具体出错行/列。
- **脏数据映射确认门禁（`S2b_SCHEMA_CONFIRM`）**：当手动上传表格存在低置信度列名匹配或单位歧义（如百分比 `38.5` vs `0.385`、金额“分” vs “元”）时，通过 LangGraph `interrupt()` 挂起请用户确认字段映射与单位，确认后再进入 `S3`。
- **外部系统开放接入路径（可插拔 SPI）**：通过标准化 `ExperimentMetaProvider`、`MetricCatalogProvider`、`ExperimentDataProvider` 端口拉取数据（v1 默认对接 `open-ab-platform`，同时支持独立指标系统或上游 Data Agent）；若鉴权失败、实验 ID 不存在或超时，强制进入 `F_MISSING_DATA_FEEDBACK`（错误码 `PLATFORM_AUTH_ERR` / `PLATFORM_NOT_FOUND` / `PLATFORM_TIMEOUT`）。
- **粒度与清洗元信息标注**：加载成功后必须显式标注 `data_granularity ∈ {AGGREGATED, ROW_LEVEL}` 与 `bot_filtered ∈ {true, false, unknown}`，供下游统计与诊断门禁使用。

### 3.3 意图判定优先级与隐式推断（`S3_INTENT_CLASSIFY`）
按以下严格顺序匹配，避免规则冲突：
1. **领域外过滤**：与 A/B 测试、实验设计、统计推断、指标分析均无关联 → `F_OUT_OF_SCOPE`。
2. **纯接入指令**：仅要求上传/绑定/校验数据且未提出设计/计算/诊断诉求 → `F_HANDOFF_INGEST`。
3. **纯知识问答**：无实验上下文且句式为概念/公式/方法论咨询 → `F_HANDOFF_QA`。
4. **多意图检测（`S3b_MULTI_INTENT_RESOLVE`）**：
   - **可串行编排组合**（例如“先帮我算一下 P 值和 CI，再判断能不能上线”）：自动排期为 `INTENT_STAT_CALC` → `INTENT_DIAGNOSE` 流水线，进入 `S4_DATA_GATE` 并合并检查两阶段必需数据。
   - **冲突组合**（例如未指明具体实验时同时要求“从零设计”和“诊断线上异常”）：进入 `F_CLARIFY_INTENT` 请用户二选一或拆分会话。
5. **显式单意图命中**：锁定 `INTENT_DESIGN` / `INTENT_DIAGNOSE` / `INTENT_STAT_CALC` 及子意图 → `S4_DATA_GATE`。
6. **无显式意图但携带实验上下文（确定性推断）**：
   - `stage == DRAFT`（仅有方案/基线/流量，无实验结果数据）→ 推断 `INTENT_DESIGN (DESIGN_REVIEW)`；
   - `stage == CHECKPOINT_AUDIT`（长期 Holdout 或推全后反转桶的周期性复盘数据）→ 按 `topology` / `holdout_spec.holdout_type` 确定性推断 `INTENT_DIAGNOSE (DIAG_HOLDOUT_AUDIT)` 或 `INTENT_DIAGNOSE (DIAG_REVERSE_MONITOR)`；
   - `stage ∈ {RUNNING, ENDED}`（含曝光与指标结果数据）→ 推断 `INTENT_DIAGNOSE (DIAG_DECISION)`；
   - `stage == UNKNOWN`（仅有一组原始数值表，无法判断是基线还是实验结果）→ `F_CLARIFY_INTENT`（请用户确认是做实验设计、统计计算还是实验诊断）。
7. **兜底**：无显式意图且无数据 → `F_CLARIFY_INTENT`（返回固定 4 项功能菜单）。

### 3.4 入口强制门禁（`S4_DATA_GATE`）
- 入口门禁只校验**进入目标状态机所需的最小启动信息**，更细粒度的字段门禁由各子状态机内部节点（`E1` / `D0` / `C3`）二次把关。
- 任一入口必需项缺失 → 强制进入 `F_MISSING_DATA_FEEDBACK`，输出缺失字段、原因与补充指引。

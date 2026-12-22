# open-ab-agent 技术架构与工程实现方案（v1.2）

本文档定义 `open-ab-agent` 的**总体分层架构（洋葱架构 + 六边形端口适配）、技术栈选型（LangGraph 外层编排 + 纯 Python 统计/规则内核）、可插拔外部能力端口（SPI，支持独立指标系统 / Data Agent / BI 看板 / `open-ab-platform`）、脏数据映射确认门禁、确定性图表 IR、LLM 幻觉隔离防火墙及分阶段落地路线**。

---

## 1. 总体架构：洋葱内核 + 六边形端口适配（Hexagonal Architecture）

为兼顾**确定性严谨性**与**多企业异构生态的可扩展性**，系统严格划分为三层：

```mermaid
flowchart TB
    subgraph Adapters_In["外部接入适配器 (Pluggable Inbound / Data Adapters)"]
        A1["ManualUploadAdapter<br/>手动上传 CSV / Excel / JSON / MD"]
        A2["OpenABPlatformAdapter (v1 默认参考实现)<br/>对接 bosiam/open-ab-platform"]
        A3["MetricSystemAdapter<br/>对接独立指标系统 / 指标中台"]
        A4["DataAgentAdapter<br/>对接统一收口数据的 Data Agent (API/MCP)"]
    end

    subgraph Ports["标准化能力端口 (SPI / Ports)"]
        P1["ExperimentMetaProvider<br/>实验元数据 / 分流 / 放量 / 重叠层"]
        P2["MetricCatalogProvider<br/>指标字典 / MVE / 护栏 / 历史基线"]
        P3["ExperimentDataProvider<br/>充分统计量 / 分天趋势 / 切片汇总"]
        P4["VisualizationPublisher<br/>确定性 ChartSpec IR 发布端口"]
        P5["ExperimentActionPort (可选/默认关闭)<br/>ActionProposal 写操作端口"]
    end

    subgraph Runtime["外层编排运行时 (LangGraph StateGraph)"]
        LG["4 大子图 StateGraph<br/>纯 Python Conditional Edges<br/>原生 interrupt() 缺数挂起 + Checkpointer 断点恢复<br/>astream 节点级流式进度"]
    end

    subgraph Core["内层确定性内核 (Zero Framework Dependency, Pure Python)"]
        C1["schemas/ Pydantic v2 契约"]
        C2["core/gates.py & core/rules/<br/>数据门禁 / 诊断规则 / 公式路由"]
        C3["stats/ 纯函数统计内核<br/>NumPy / SciPy / Statsmodels / Polars"]
        C4["viz/chart_spec.py<br/>平台中立的确定性 ChartSpec IR"]
    end

    subgraph Adapters_Out["输出与平台协同适配器 (Outbound Adapters)"]
        O1["OpenABPlatformChartAdapter<br/>收敛至 open-ab-platform 实验报告前端"]
        O2["InlineChartAdapter<br/>对话内联 ECharts / Vega-Lite JSON"]
        O3["MCP Server / FastAPI / CLI"]
        O4["ActionProposal -> open-ab-platform<br/>交由平台实验管理前后端人工确认执行"]
    end

    Adapters_In --> Ports --> Runtime --> Core
    Core --> P4 --> O1
    Core --> P4 --> O2
    Core -.->|ActionProposal| P5 -.-> O4
```

### 1.1 系统边界与三不原则（Scope & Non-Goals）

> **一句话定位**：`open-ab-agent` 是**A/B 实验统计推断、问题诊断与决策编排引擎**，与配套的 `open-ab-platform` 职责彻底正交。

- **`open-ab-platform` 内部职责**：
  1. **实验管理前后端**：实验 CRUD（建单、调流、推全、回滚、关桶、A/B 指标配置）及权限审批流；
  2. **实验报告前后台**：实验报告看板与图表展示（收敛在平台内部）及 L2 充分统计量聚合取数；
  3. **实验分流引擎**：Domain / Layer / Salt 分流管理与瘦曝光日志。
- **`open-ab-agent` 边界之内（核心职责）**：
  - 消费标准化充分统计量契约（及用户离线手动上传的小规模文件）→ 独立派生与强制缺数门禁（断点恢复）→ 确定性统计计算与公式路由 → 分层问题诊断、选层配比与草稿体检 → 输出数值防篡改报告、`ChartSpec` 与 `ActionProposal`。

| 明确不做（Non-Goals / 归属外部） | 归属方 | 与本项目的唯一交接契约 |
| :--- | :--- | :--- |
| **1. 不做在线明细指标查询、数仓 ETL 与 NL2SQL** | 企业数仓 / `open-ab-platform` 实验报告后台 / Data Agent | 在线 SPI 仅交付**充分统计量、分天序列与切片汇总** *(本地手动上传小规模 CSV/Excel 仅作离线分析便利入口)* |
| **2. 不做企业级基础指标创建与口径管理（L1）** | 企业指标中台 | Agent 只读引用标准指标 ID 与口径；A/B 域仅维护统计分布类型（L2 Overlay）与实验护栏角色（L3） |
| **3. 不直接执行线上实验操作与外部看板托管** | `open-ab-platform`（实验管理前后端 & 实验报告前后台） | 核心永远只读：实验变更仅产出 `ActionProposal` 交由平台实验管理经人工确认执行；图表仅产出 `ChartSpec` 收敛至平台实验报告前端或对话内联渲染 |

### 核心设计决策说明

1. **采用 LangGraph 作为外层编排，但内层零框架耦合**：
   - **为什么用 LangGraph**：我们的核心跨切面机制是「任意 `*_DATA_GATE` 缺数 → 挂起反馈 → 持久化状态 → 用户补数后精确断点恢复」，以及 4 个子状态机嵌套与流式进度展示。LangGraph 原生的 `StateGraph` + `interrupt()` / `Command(resume=...)` + `Checkpointer`（`SqliteSaver` / `PostgresSaver` / `RedisSaver`）直接解决了状态快照、子图断点恢复与并发控制，避免重复造轮子。
   - **防踩坑红线**：只使用 LangGraph 的**确定性图编排与 Checkpointer**，**严禁使用 LLM ReAct 自由循环**；所有 `add_conditional_edges` 必须是纯 Python 确定性函数；`schemas/`、`stats/`、`core/rules/` 不得 `import langgraph`，保证单元测试毫秒级运行且未来可零成本替换编排层。
2. **外部依赖按能力拆分为独立端口（Ports & Adapters）**：
   - 不把“实验元数据、指标字典、原始数据、图表渲染”硬耦合在同一个大而全的平台连接器里；
   - **v1 默认参考实现**：通过 `OpenABPlatformAdapter` 对接同项目生态的 [open-ab-platform](https://github.com/bosiam/open-ab-platform)（一次性实现上述全部端口）；
   - **任意组合扩展**：企业落地时可自由组合，例如：`ExperimentMetaProvider → 自建 AB 平台` + `MetricCatalogProvider → 独立指标中台` + `ExperimentDataProvider → Data Agent` + `VisualizationPublisher → BI 看板 / Data Agent`，无需改动一行 FSM 或统计内核代码。

---

## 2. 技术栈选型

| 层级 | 选型 | 选型理由 |
| :--- | :--- | :--- |
| **核心语言** | **Python 3.12+** | 统计与科学计算生态绝对优势，与 Golden Oracle 对齐成本最低 |
| **编排与断点运行时** | **LangGraph (`StateGraph` + `interrupt` + `Checkpointer`)** | 原生支持子图编排、人机缺数中断恢复、时间旅行回放与节点级流式推送 |
| **数据契约与校验** | **Pydantic v2** | 强类型校验、高性能序列化、原生导出 JSON Schema |
| **统计计算内核** | **NumPy + SciPy + Statsmodels** | 覆盖全部解析公式、线性/逻辑回归（HC3）、HAC/CR2 及 `PCG64` 确定性重采样 |
| **大规模明细处理** | **Polars** | 百万行级 `ROW_LEVEL` 明细 CSV/Parquet 惰性流式聚合，防单机 OOM |
| **对外协议与接口** | **FastAPI + MCP (Model Context Protocol) + Typer (CLI)** | 同时支持 HTTP API（SSE）、MCP Server/Client 开放生态与本地 CLI |
| **Checkpointer 与会话记忆** | **SQLite（本地/单机） / Postgres（服务化）** | LangGraph Checkpointer 承接结构化工作态，配合三层会话记忆管理多轮上下文与指代消解 |
| **执行与流式推送** | **FastAPI 异步 + SSE + `asyncio.to_thread`** | 汇总计算 `< 10ms`、百万行 Polars 聚合 1~3s，线程池隔离 CPU 计算 + SSE 推节点进度，不引入 Celery/ARQ 运维负担 |
| **LLM 隔离适配层** | **OpenAI-compatible Structured Output + Jinja2** | 仅用于槽位抽取（含跨轮指代消解）与报告润色；支持无 LLM 纯模板确定性模式（CI 零 Token 消耗） |
| **测试与评测门禁** | **pytest + Hypothesis + L5 LLM Eval + Ruff + Mypy** | L1~L4 确定性覆盖 + L5 抽取层 0% 幻觉率红线门禁 |

---

## 3. 工程目录结构（Repository Layout）

```text
open-ab-agent/
├── pyproject.toml
├── README.md
├── docs/
│   ├── design/                               # 状态机 v1.2 设计、Review 报告与本技术方案
│   └── testing/                              # IAA 自动化测试方案与 70 条用例集
├── src/
│   └── open_ab_agent/
│       ├── schemas/                          # Pydantic v2 强类型契约（零框架依赖）
│       │   ├── context.py                    # ExperimentContext / RampStage / LayerContext / HoldoutSpec / SwitchbackSpec
│       │   ├── semantics.py                  # 轻量指标语义契约（MetricSpec / MetricRelation / DomainPack）
│       │   ├── feedback.py                   # MissingDataFeedback / SchemaConfirmRequest
│       │   ├── stat_result.py                # StatComputationResult / FormulaMetadata
│       │   ├── diagnostic.py                 # DiagnosticFinding / DiagnosticReport
│       │   ├── design.py                     # ExperimentDesignPlan / RiskFinding
│       │   ├── action.py                     # ActionProposal（标准实验操作提案契约，默认只读产出）
│       │   ├── chart_spec.py                 # 平台中立的确定性 ChartSpec IR
│       │   └── config.py                     # GlobalThresholds（27项可配置阈值）
│       ├── ports/                            # 六边形架构标准化 SPI 接口（Protocol / ABC）
│       │   ├── experiment_meta.py            # ExperimentMetaProvider
│       │   ├── metric_catalog.py             # MetricCatalogProvider
│       │   ├── experiment_data.py            # ExperimentDataProvider
│       │   ├── visualization.py              # VisualizationPublisher
│       │   └── experiment_action.py          # ExperimentActionPort（可选写端口，默认不启用）
│       ├── stats/                            # 纯函数无副作用统计计算内核（零框架、零LLM）
│       │   ├── proportion.py / mean.py / ratio.py / quantile.py
│       │   ├── relative_ci.py / cuped.py / multiplicity.py / factorial.py
│       │   ├── sequential.py / cluster_switchback.py / reversal.py / srm.py / power.py
│       ├── core/                             # 纯 Python 确定性规则与门禁（零 LangGraph 依赖）
│       │   ├── gates.py                      # Hard/Soft Missing DataGate、粒度校验与满窗 Cohort 删失门禁
│       │   ├── rules/                        # 意图/设计/公式路由/诊断各层纯函数规则
│       │   └── chart_builder.py              # 从统计/诊断结果确定性生成 ChartSpec IR
│       ├── memory/                           # 多轮会话记忆管理（工作态 / 对话窗口 / 跨会话摘要）
│       │   ├── session_memory.py             # 对话窗口裁剪、大对象引用卸载、跨轮产物索引
│       │   └── history_store.py              # 可选跨会话历史实验结论摘要（SQLite/Postgres）
│       ├── graphs/                           # LangGraph 外层状态图编排（薄封装调用 core/ 和 stats/）
│       │   ├── state.py                      # GraphState (TypedDict / Pydantic)
│       │   ├── intent_graph.py               # 含 S2b_SCHEMA_CONFIRM & interrupt()
│       │   ├── design_graph.py
│       │   ├── stat_calc_graph.py
│       │   ├── diagnostics_graph.py
│       │   └── root_graph.py                 # 顶层主图编排 + Checkpointer 装配
│       ├── adapters/                         # 可插拔适配器实现
│       │   ├── upload/                       # ManualUploadAdapter (CSV/Excel/JSON/MD + Polars)
│       │   ├── open_ab_platform/             # v1 默认参考实现：对接 bosiam/open-ab-platform
│       │   ├── metric_system/                # LocalYamlMetricCatalogAdapter（默认兜底）+ 独立指标系统适配器模板
│       │   ├── data_agent/                   # 上游 Data Agent 适配器（HTTP / MCP Client）
│       │   └── viz/                          # OpenABPlatformChart（平台报告前端）/ Inline（对话内联）
│       ├── domain_packs/                     # 可插拔业务域配置包（静态 YAML，不写死在 FSM 中）
│       │   └── iaa_game.yaml                 # v1 内置 IAA 游戏指标语义字典、默认护栏与排查模板
│       ├── llm/                              # 受限 LLM 幻觉隔离防火墙
│       │   ├── provider.py / slot_extractor.py / report_narrator.py / numeric_fidelity.py
│       ├── mcp_server/                       # 对外暴露 MCP Server（design / stat_calc / diagnose）
│       ├── api/                              # FastAPI（异步 + SSE 流式进度 + Webhook）
│       └── cli/                              # Typer CLI
└── tests/
    ├── unit/stats/                           # L1 Golden Oracle 单测
    ├── unit/rules/                           # L2 纯规则与门禁单测（毫秒级）
    ├── integration/graphs/                   # L3 LangGraph interrupt/resume + Mock Adapter 集成测试
    ├── property/                             # L4 Hypothesis 幂等与对称性测试
    ├── evals/llm_extraction/                 # L5 SlotExtractor 0% 幻觉率离线评测集
    └── fixtures/iaa/                         # 70 条 IAA JSON Fixture
```

---

## 4. 核心工程细节与关键接口契约

### 4.1 可插拔能力端口（`ports/` SPI）

```python
class ExperimentMetaProvider(Protocol):
    async def get_experiment_meta(self, experiment_id: str, ctx: UpstreamContext | None = None) -> ExperimentMeta: ...
    async def get_overlapping_context(self, experiment_id: str, ctx: UpstreamContext | None = None) -> LayerContext | None: ...
    async def list_layers_and_occupancy(self, domain_id: str | None = None, ctx: UpstreamContext | None = None) -> list[LayerOccupancy]: ...

class MetricCatalogProvider(Protocol):
    """可对接：open-ab-platform 指标模块 / 独立指标系统 / Data Agent / 本地配置"""
    async def get_metric_definitions(self, metric_names: list[str], ctx: UpstreamContext | None = None) -> dict[str, MetricSpec]: ...
    async def get_historical_baseline(self, metric_name: str, lookback_days: int = 14, ctx: UpstreamContext | None = None) -> BaselineStats | None: ...

class ExperimentDataProvider(Protocol):
    """可对接：open-ab-platform 数据模块 / Data Agent / 手动上传解析器；在线仅交付充分统计量与聚合切片，支持时间窗与维度过滤下推"""
    async def get_aggregated_metrics(
        self,
        experiment_id: str,
        triggered: bool = False,
        date_range: tuple[str, str] | None = None,
        filters: dict[str, object] | None = None,
        ctx: UpstreamContext | None = None,
    ) -> RuntimeMetricData: ...
    async def get_time_series(
        self,
        experiment_id: str,
        date_range: tuple[str, str] | None = None,
        filters: dict[str, object] | None = None,
        ctx: UpstreamContext | None = None,
    ) -> list[DailyMetricPoint] | None: ...
    async def get_segments(
        self,
        experiment_id: str,
        dims: list[str] | None = None,
        date_range: tuple[str, str] | None = None,
        filters: dict[str, object] | None = None,
        ctx: UpstreamContext | None = None,
    ) -> list[SegmentPoint] | None: ...

class VisualizationPublisher(Protocol):
    """核心内核只产出 ChartSpec IR，由适配器决定发布到 AB 平台 / BI 看板 / Data Agent / 前端内联"""
    async def publish(self, charts: list[ChartSpec], ctx: UpstreamContext | None = None) -> list[PublishedChartRef]: ...

class ExperimentActionPort(Protocol):
    """可选写操作端口（默认不挂载/只读）；仅在人工显式确认 ActionProposal 后由平台适配器或外部 Skill 执行"""
    async def preview_action(self, proposal: ActionProposal, ctx: UpstreamContext) -> ActionDiffPreview: ...
    async def execute_action(self, proposal: ActionProposal, approval_token: str, ctx: UpstreamContext) -> ActionExecutionResult: ...
```

- **与 `open-ab-platform` 的边界（`open-ab-spec` v1）**：
  - `open-ab-platform` 负责：**实验分流引擎**（Domain/Layer/Salt 流量管理与瘦曝光日志）、**实验管理前后端**（实验建单/调流/推全/回滚/关桶及权限审批）、**实验报告前后台**（L2 充分统计量聚合取数与平台内嵌报告看板展示）；
  - `open-ab-agent` 负责：可行性估算与选层配比、草稿上线前体检、确定性统计学计算与公式路由、分层问题诊断归因、多轮缺数门禁、数值防篡改报告与 `ActionProposal` 产出；
  - 两者通过中立版本化的 `open-ab-spec`（OpenAPI 3.1 + MCP）解耦通信。

### 4.2 多轮会话记忆存储设计（`memory/`）

LangGraph 的 Checkpointer 仅解决“单次图执行的断点快照”，而真实的 A/B 分析是跨多轮、跨意图的连续对话（例如：第 1 轮诊断 `exp_101` → 第 2 轮追问“只看老客重算 99% CI” → 第 3 轮基于本次基线和异常去设计下一轮新实验 → 第 4 轮汇总全部结果）。因此会话记忆按职责清晰分为 **三层**：

| 记忆层 | 存储介质与作用域 | 存放内容 | 关键工程约束 |
| :--- | :--- | :--- | :--- |
| **L1 结构化工作态（Working State）** | LangGraph Checkpointer（SQLite / Postgres），按 `thread_id` 跨轮保留 | 当前会话绑定的 `ExperimentContext`、大文件本地/对象引用 ID、历史各轮产出的结构化产物索引（`StatComputationResult` / `DiagnosticReport` / `ExperimentDesignPlan`）、当前 `clarify_turn` | **只存结构化对象与文件引用，严禁把大表格/明细原样塞进 Checkpointer 序列化块或 LLM 消息历史** |
| **L2 对话消息记忆（Dialogue History）** | 随 `thread_id` 持久化，受控滑动窗口（默认最近 8 轮 + 更早轮次结构化摘要） | 用户自然语言提问 + Agent 简洁结论摘要 | 仅供 `SlotExtractor` 做**跨轮指代消解**（如“刚才那个实验”“换成 99% CI”“按刚才的结论重做设计”），不参与统计计算 |
| **L3 跨会话轻量记忆（Cross-Session，可选）** | 极简 SQLite / Postgres 表（可配置开关，默认本地单机开启） | 历史已完成的实验诊断结论摘要、用户常用手动上传列名映射习惯 | 作为外部 `MetricCatalogProvider` 的轻量补充，设计新实验时可提示历史踩坑记录；支持按 `session_id` / TTL 清理 |

- **多轮上下文继承与切换规则**：
  - 同一 `thread_id` 内，用户未上传新文件/未指定新实验 ID 时，自动继承 L1 中当前活跃的 `ExperimentContext`；
  - 若用户在新轮次上传了新实验文件或指定了新 `experiment_id`，将旧实验归档入本会话产物列表 `archived_artifacts` 并切换活跃上下文，同时支持用户通过指代（如“对比刚才两个实验”）回查。

### 4.3 确定性图表中间表示（`ChartSpec IR`）

为避免绑定单一可视化工具并杜绝 LLM 画图幻觉，状态机在诊断/计算完成时确定性生成标准化 `ChartSpec`：
- `time_series_lift`：分天 Lift 曲线 + 95% 置信带 + 异常日标注（新奇效应 / 外部冲击）；
- `forest_plot_ci`：多组 A/B/n 或多维切片的 Lift 与置信区间森林图 + 零线与 MVE 线；
- `srm_distribution`：各组/各放量阶段预期配比 vs 实际流量柱状对比图；
- `factorial_interaction`：2×2 多因素交互折线图（直观呈现交叉交互效应）。

每个 `ChartSpec` 收敛交由 `open-ab-platform` 实验报告前端渲染，或在独立对话场景下输出内联 ECharts/Vega-Lite JSON。

### 4.4 脏数据语义映射确认门禁（`S2b_SCHEMA_CONFIRM`）

针对手动上传场景（CSV/Excel 中英文列名混杂、金额单位“分/元”不明、百分比 `38.5` vs `0.385` 歧义）：
- `file_parser` 完成解析后，若存在低置信度列映射或单位歧义，在进入 `S3` 之前通过 LangGraph `interrupt()` 触发 `S2b_SCHEMA_CONFIRM`，向用户展示识别出的列映射表与推断单位，用户确认或修正后继续流转，防止“算错单位导致 Twyman 误报”。

### 4.5 统计内核数值稳定性与执行模型

- **确定性种子**：所有重采样（Bootstrap / Permutation / Exact RI）均使用 `PCG64` 并基于 `SHA256(f"{experiment_id}:{metric_name}:{path_id}")` 派生种子，保证 100% 幂等。
- **边界防护**：严格拦截 `NaN/Inf`、零方差退化、`|mean_c| < 1e-12` 相对提升除零与 Wilson 区间越界。
- **轻量统一执行模型**：不引入 Celery/ARQ 等重型分布式队列。聚合统计 `< 10ms`、百万行 Polars 聚合与向量化 Bootstrap 仅需 1~3s，统一采用 **FastAPI 异步 + `asyncio.to_thread`（隔离 CPU 密集计算不阻塞事件循环）+ SSE 推送节点进度**；超大体量明细聚合职责归属上游数仓 / `open-ab-platform` / Data Agent，避免把数 GB 原始表拖入 Agent 内存。

### 4.6 LLM 幻觉隔离防火墙 + L5 离线评测红线

1. **抽取隔离（`SlotExtractor`）**：文本未提及的数值字段一律输出 `null` 交由 `*_DATA_GATE` 阻断反馈；通过 **L5 离线评测集**（50+ 真实口语化 IAA 提问）持续回归，红线要求 **数值捏造率 = `0%`**。
2. **计算隔离**：`stats/` 与 `core/rules/` 零 LLM 依赖。
3. **输出隔离（`NumericFidelityChecker`）**：若启用 LLM 润色报告，自动比对润色文本与 FSM 结构化结果中的关键数值和问题码，发现任意篡改立即丢弃并回退至纯确定性 Jinja2 模板输出。

### 4.7 安全、脱敏与上游上下文透传（不做过度 RBAC 设计）

- **不自建多租户 RBAC**：权限控制归属上游实验平台、指标系统或企业网关；Agent 仅通过可选的 `UpstreamContext`（如 `workspace_id / auth_token`）向外部 SPI 透传身份凭据，本地会话仅按 `thread_id` 隔离，审计依靠 `trace_id + route_trace` 日志即可。
- **隐私脱敏与输入安全**：`ROW_LEVEL` 明细中的 `user_id / device_id` 进内存时做单向加盐 SHA-256 脱敏，严禁明文 PII 进入日志或 LLM 上下文；严禁任何 `eval/exec` 动态执行表达式。

### 4.8 轻量指标语义契约、三层指标与数据加工边界及知识库边界

为避免过度设计并严守“确定性优先 + 上游收口数据”的架构红线，系统**不自建重型 BI 语义层**（物理表建模、Join 路径与 NL2SQL 职责归属上游实验平台或 Data Agent），且**严禁将统计公式路由、门禁阈值或诊断规则（`DR01–DR12`、`E001–E505`、`AA01–AA06`）放入向量库靠 RAG 概率召回**。

#### 4.8.1 大数据指标域 vs A/B 统计域：指标语义与数据加工三层正交边界

从统计计算本质出发，大数据/BI 指标关注「聚合后的点估计」，而 A/B 实验关注「以分流单元为中心的抽样分布与方差估计」（大数据里的计数/求和型指标进入 A/B 域前必须按分流单元归一化为均值或比率，不可直接比较绝对总数）。指标归属与数据加工边界严格一一对应：

| 层级 | 归属方 | 指标语义职责 | 对应数据加工职责 | 禁区（严禁越界） |
| :--- | :--- | :--- | :--- | :--- |
| **L1：基础指标与底表层** | **企业大数据数仓 / 指标中台** | 唯一指标 ID、业务口径、底表/SQL、维度、单位与全局血缘（SSOT） | 维护企业现成的 DWD 业务事件明细表、用户维表与大盘指标表（保留原子可加量，**不提前算方差，也不为 A/B 复制数据建大宽表**） | `open-ab-agent` 严禁新建企业基础指标、修改口径或执行数仓建表 DDL |
| **L2：分流单元对齐与两阶段聚合层** | **实验平台（`open-ab-platform`）/ OLAP 引擎 / 上游 Data Agent** *(统计属性优先透传指标中台，缺失时由 A/B 域 Overlay 补全)* | 统计分布类型（`proportion/mean/ratio/quantile`）、分子/分母字段映射、滞后成熟窗口 $W$、截尾/CUPED 协变量绑定 | 仅维护极瘦的实验曝光表（`ab_exposure`），采用**80/20 冷热分层两阶段聚合**：高频核心指标与常用维度 T+1 缓存；临时任意时间段/任意维度下钻由 OLAP 实时 Join 瘦曝光表与现有 L1 DWD 表执行两阶段聚合（Stage 1 按过滤条件 `LEFT JOIN` 并 `GROUP BY group_id, unit_id` 吸收跨天相关性、将计数/求和归一化为单元级数值；Stage 2 按 `group_id` 输出每组 1 行充分统计量 `n/mean/var/cov_xy`）。*(单日活跃指标以按天曝光表作左表，累计留存/LTV 以累计入组表作左表)* | 严禁复制全量业务日志拍 A/B 大宽表；不把数 GB 原始日志拖入 Agent 内存 |
| **L3：实验决策与轻计算层** | **`open-ab-agent`** | 指标在具体实验中的角色（核心/辅助/硬护栏/软护栏）、非劣效边界 $\delta_{\text{NI}}$、业务最小可行效应 `MVE`、多指标决策规则 | 消费 L2 充分统计量（或轻量手动上传明细），执行等价派生（`std→var`、`ROW_LEVEL→cov_xy` 标为无损 `DERIVED_FROM_DATA`；`p+n→x` 标为近似 `DERIVED_APPROX` 并附舍入提示）、精确公式路由、分层诊断与终态决策 | 严禁承担重型 ETL；缺充分统计量时由强制门禁反推上游 L2 补齐 |

在此边界下，仅引入三项最小必要的轻量设计：

1. **轻量指标语义契约（`schemas/semantics.py` + `MetricCatalogProvider`）**：
   - 将现有 `MetricCatalogProvider` SPI 的 `MetricSpec` 契约结构化，并提供默认本地声明式实现 `LocalYamlMetricCatalogAdapter`（无外部指标中台时开箱即用；接入外部指标中台或 `open-ab-platform` 时优先由外部覆盖）。
   - 核心字段：
     ```yaml
     MetricSpec:
       metric_id: string                       # 标准标识，如 ecpm / arpdau / d1_retention / crash_rate
       display_name: string
       aliases: [string]                       # 同义词/常见表头，供 SlotExtractor 消歧与 S2b 自动列映射
       metric_type: proportion | mean | ratio | quantile
       direction: higher_is_better | lower_is_better | neutral
       unit: ratio | percent | currency_usd | currency_cny | currency_fen | ms | sec | count
       numerator_field: string | null          # 比率型指标分子字段（用于自动识别 Delta Method）
       denominator_field: string | null        # 比率型指标分母字段
       cohort_window_days: integer | null      # 滞后成熟窗口 W（非空时自动联动 E006 满窗门禁）
       default_guardrail_kind: hard | soft | null
       default_ni_margin: number | null        # 软护栏默认非劣效边界
       default_mve: number | null              # 默认业务最小可行效应
       decomposition:                          # 可选轻量指标拆解树（用于 E3 代理指标推荐与 D4/D5 归因解释）
         formula_type: product | ratio | sum
         components: [string]                  # 如 arpdau = imp_per_dau * ecpm / 1000
     ```
   - **直接收益**：减少 `S2b_SCHEMA_CONFIRM` 反复弹窗确认、降低 `SlotExtractor` 槽位歧义，并让 `E3` / `C2` / `C3` / `D0` 自动识别比率指标、硬护栏与滞后窗口。
2. **可插拔业务域包（`domain_packs/`）**：
   - 将行业/业务强相关的先验配置（指标语义字典、基线参考、默认护栏组合、常见根因排查建议模板）沉淀为静态声明式 YAML 包（v1 内置 `domain_packs/iaa_game.yaml`，后续可按需扩展电商、推荐、广告投放等域），避免业务特化逻辑写死在 FSM 代码中。
3. **知识库与历史经验边界（Phase 4+ 按需演进，仅作 Advisory）**：
   - **`F_HANDOFF_QA` 概念与规范问答**：通用统计学概念直接由 LLM 回答；针对本系统口径定义与企业私有实验规范，提供轻量 Markdown 文档检索（不强绑重型向量数据库）。
   - **历史实验经验库（基于 L3 `history_store` 演进）**：沉淀团队历史实验结论（特别是 `D5` 产出的 `E503` 异质性切片结论）与复盘文档，支持在 `DESIGN_FEASIBILITY`（`E1/E2`）中推荐高敏受众圈选规则（须附来源实验 ID/文档引用，并联动真实流量量化测算周期），以及在诊断（`D5/D6`）时作为**辅助参考提示（Advisory）**展示，**严禁覆盖或修改确定性 FSM 的问题码与终态判定**。

### 4.9 `Agent + Skill` 实验操作通道与 `ActionProposal` 写边界

为打通“设计 → 建草稿”与“诊断 → 暂停/回滚/调流/推全/关桶”的闭环，同时保持 `open-ab-agent` 核心默认只读、零生产写风险，系统通过 **契约先行 + 执行外置** 预留操作 `open-ab-platform` 的通道：

1. **标准化动作提案契约（`schemas/action.py`）**：
   - 仅在明确终态或合法 A/B 域资源操作请求下产出可选、机器可读的 `ActionProposal`：
     - `F_FEASIBILITY_READY` → `CREATE_EXPERIMENT_DRAFT`（`risk_level: LOW`）
     - A/B 域 L2/L3 指标绑定（基于已有企业基础指标 ID 补充统计类型或护栏配置）→ `BIND_AB_METRIC_PROFILE`（`risk_level: LOW`，严禁触碰 L1 企业底表与口径）
     - `F_ROLLBACK_IMMEDIATELY` → `PAUSE_OR_ROLLBACK`（`risk_level: HIGH`）
     - `F_SHIP_RECOMMENDED` → `SHIP_OR_RAMP_TRAFFIC`（`risk_level: HIGH`）
     - `F_REVERSE_CONFIRMED_CLOSE_BUCKET` → `CLOSE_REVERSE_BUCKET`（`risk_level: HIGH`）
     - `F_HOLDOUT_VALIDATED_REFRESH` → `REFRESH_HOLDOUT_BASELINE`（`risk_level: HIGH`）
   - **未经诊断直连高危操作保护**：若用户跳过诊断直接要求推全/调流/停止线上实验，严禁静默执行；须在 `ActionProposal (risk_level=HIGH, requires_human_confirm=True)` 中附带「未经统计诊断校验警告」并建议先跑快速健康检查。
   - 契约字段：`action_type`、`experiment_id`、`payload_diff`、`risk_level (LOW | HIGH)`、`requires_human_confirm: true`、`idempotency_key`、`rationale_summary`、`warnings`。
2. **双执行通道（读写严格隔离）**：
   - **通道 A（推荐，宿主 `Agent + Skill` 编排态）**：`open-ab-agent` 保持 100% 纯只读（作为 MCP Server / Skill 提供确定性设计、计算与诊断）；宿主 Agent 加载配套的 `open-ab-platform` 操作 Skill（封装平台 API/CLI 调用与人工确认 SOP），直接消费 `ActionProposal` 并在宿主侧完成确认与平台操作。
   - **通道 B（可选，独立服务直连态）**：若需 `open-ab-agent` 自身直连平台执行操作，可通过可选 SPI `ExperimentActionPort` 挂载平台写适配器，并在执行前强制经过 LangGraph `interrupt()` 展示 `ActionDiffPreview` 供人工确认。
3. **生产安全红线**：
   - **严禁静默自动执行**：任何 FSM 终态均不得未经人工显式批准自动触发线上实验变更；
   - **权限与审批归属平台**：所有写操作必须透传用户态 `UpstreamContext` 凭据，由 `open-ab-platform` 侧执行真实 RBAC、审批流与审计校验，并强制校验 `idempotency_key` 防止重复提交。

---

## 5. 分阶段研发落地路线（Implementation Roadmap）

| 阶段 | 核心交付物 | 验收门禁 |
| :--- | :--- | :--- |
| **Phase 1：契约、端口与统计内核** | `pyproject.toml` + `schemas/`（含 `semantics.py` / `action.py` / `ChartSpec` / `HoldoutSpec` / `SwitchbackSpec`）+ `ports/` SPI（含可选 `ExperimentActionPort`）+ `LocalYamlMetricCatalogAdapter` & `domain_packs/iaa_game.yaml` + `stats/` 全部 13 个纯函数模块 | L1 Golden Oracle 单测 100% 通过（对齐 SciPy/Statsmodels，误差 `< 1e-6`） |
| **Phase 2：纯规则内核 + LangGraph 四大图与会话记忆** | `core/gates.py` + `core/rules/` + `memory/`（三层会话记忆）+ `graphs/`（LangGraph `StateGraph` + `interrupt()` + `SqliteSaver`） | 70 条 IAA 自动化测试（L2 + L3 多轮补数与跨轮指代 + L4 幂等对称）100% 通过 |
| **Phase 3：适配器与开放接入** | `ManualUploadAdapter`（Polars + `S2b_SCHEMA_CONFIRM`）+ `OpenABPlatformAdapter`（对接 `open-ab-platform`）+ `InlineChartAdapter` + `MCP Server` + `open-ab-platform` 操作 Skill 衔接规范 | 手动上传与 Mock `open-ab-platform` 端到端全链路集成测试（含 `ActionProposal` 人工确认门禁）通过 |
| **Phase 4：LLM 防火墙与服务化** | `llm/`（`SlotExtractor` + `NumericFidelityChecker` + `F_HANDOFF_QA` 轻量文档检索）+ L5 评测集 + FastAPI（SSE + `to_thread`）+ CLI | L5 评测幻觉率 `0%`；无 LLM 纯确定性模式与 LLM 模式均可独立部署 |

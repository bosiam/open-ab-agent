# M1 最小垂直切片工程规范（Spec-First，编排 + 提示词 + 核心统计）

> **目的**：以「最小可验证增量」先跑通最核心、最高风险的主链路——**入口提示词抽取 → 缺数门禁挂起与断点恢复 → 基础确定性计算与诊断 → 忠实报告输出与数值防篡改**。严格遵循 **Spec → Red-First TDD → Green**，在进入横向扩充前先把编排骨架与提示词质量立住。

---

## 1. 范围边界

### 1.1 本切片包含（IN）
- **工程骨架与核心契约**：`pyproject.toml`（WSL2 原生 `.venv-wsl`）、最小强类型 `schemas/`（实验上下文、缺数反馈、统计结果、诊断报告、全局阈值、IAA 默认指标字典 `iaa_game.yaml`）。
- **查询规范化与轻量召回层（`core/retriever.py`）**：
  - 入口显式产出 `standalone_query`（多轮指代消解 + 新话题禁继承）与 `canonical_query`（基于指标字典对齐标准术语）；
  - 基于 `canonical_query` 的指标语义召回（口语/别名 → 标准 `MetricSpec`）与历史实验高敏受众召回（带出处实验 ID，低于相关性阈值诚实返回空列表，零误召回）。
- **4 个最高频基础统计函数**（直接复用 `SciPy / Statsmodels`）：
  1. 转化率检验（双样本比例 Z 检验 + Wald / Newcombe-Wilson 区间）；
  2. 均值检验（Welch's t 检验，禁用两阶段方差预检）；
  3. 比率指标检验（Delta Method + 相对提升 Delta 置信区间）；
  4. 分流均匀性检验（SRM 卡方检验）。
- **最小主图编排（LangGraph `StateGraph` + `SqliteSaver`）**：
  - 入口会话恢复与轮次拦截（`max_clarify_turns = 3`）；
  - 入口槽位抽取与意图判定（支持无 LLM 纯确定性模式 & 真实 LLM 模式）；
  - 强制缺数门禁（`interrupt()` 挂起 → 下发恢复凭证 → `Command(resume=...)` 从原阻塞节点精准恢复）；
  - 核心统计计算节点 + 最小分层诊断节点（预检 → SRM 拦截 → 指标评估 → 唯一终态）；
  - 出口报告润色与数值一致性防火墙（校验失败自动回退 Jinja2 确定性模板）。

### 1.2 本切片明确不做（OUT，留待后续增量）
- 进阶统计分支（CUPED、多重检验校正、多因素交互、序贯检验、聚类、时空交错、分位数重采样）；
- 外部系统适配器（CSV/Excel 解析、`open-ab-platform` HTTP/MCP 接入、图表发布）；
- FastAPI 服务、CLI 入口与 L3 历史实验检索库。

---

## 2. 核心状态与接口契约

### 2.1 主图状态（`GraphState`）
```python
class GraphState(TypedDict):
    thread_id: str
    trace_id: str
    user_text: str
    clarify_turn: int                           # 连续缺数追问轮次，> 3 触发安全终止
    blocked_node: str | None                    # 上一次挂起的门禁节点，用于断点恢复
    context: ExperimentContext                  # 归一化实验上下文
    intent: Literal["STAT_CALC", "DIAGNOSE", "CLARIFY", "OUT_OF_SCOPE"] | None
    missing_feedback: MissingDataFeedback | None
    stat_results: dict[str, StatComputationResult]
    diagnostic_report: DiagnosticReport | None
    final_narrative: str | None                 # 最终面向用户的可读报告
    narrative_fallback_used: bool               # 是否因数值校验失败回退至纯模板
    route_trace: list[str]                      # 经过的节点轨迹，用于测试断言与审计
```

### 2.2 入口槽位抽取输出契约（`SlotExtractionResult`）
- 由 `SlotExtractor`（LLM Structured Output 或纯确定性抽取器）产出，**严禁包含任何计算结果（如 P 值/CI）**：
  - `standalone_query`: `str`（多轮指代消解后的独立问句；单轮等于原问句，切换新话题时绝不继承旧实验/旧条件）
  - `canonical_query`: `str`（基于 `iaa_game.yaml` 别名表归一化标准术语后的规范问句，供日志与召回复用）
  - `intent_hint`: `STAT_CALC | DIAGNOSE | OUT_OF_SCOPE | UNCLEAR`
  - `metric_names`: `list[str]`（经 `iaa_game.yaml` 别名归一化）
  - `calc_scope`: `list[str] | None`（未提及时为 `None`，由统计节点透明采用默认组合 `lift + p_value + ci`）
  - `extracted_numbers`: `dict[str, float | None]`（**文本未显式出现的数值必须为 `None`**）
  - `is_new_topic`: `bool`（用户切换新实验/新话题时为 `True`，禁止继承上一轮旧条件）
  - `cannot_extract_reason`: `str | None`（显式退出通道：无法判断意图或信息严重残缺时填写原因）

### 2.3 出口数值防篡改校验契约（`NumericFidelityChecker`）
- 输入：`llm_narrative: str` + FSM 产出的确定性结构化结果（`stat_results` / `diagnostic_report`）。
- 校验规则：
  1. 润色文本中出现的关键统计数值（提升率、P 值、置信区间上下限、SRM P 值）与 FSM 结果的绝对/相对误差不得超过显示舍入容差（如 `1e-3`）；
  2. 润色文本不得篡改或反转终态结论方向（如 FSM 判定「实验无效/建议回滚」，文本中严禁出现「建议推全」）；
  3. 任一校验不通过 → **立即丢弃 LLM 文本**，置 `narrative_fallback_used = True`，回退至纯确定性 Jinja2 模板渲染输出。

### 2.4 强制数据门禁定义：先确定性派生，再门禁校验（Derive-Before-Gate）

门禁引擎（`core/gates.py`）采用**两步式统一机制**，确保绝不因“用户给了原始/等价数据但没手填汇总字段”而误拦：

1. **第一步：确定性派生与补全（`normalize_and_derive`）**
   - 按来源记录字段血缘（`USER_PROVIDED | DERIVED_FROM_DATA | DERIVED_APPROX | CATALOG_DEFAULT`），在门禁前优先完成全部可推导字段补全：
     - **用户级明细 → 汇总统计量（无损 `DERIVED_FROM_DATA`）**：存在 `ROW_LEVEL` 明细时，自动推导各组 `n`、`mean`、`variance`、`x/p`、比率分子分母均值/方差与 `cov_xy`，以及按 `entry_date <= end_date - W` 自动过滤满窗 Cohort；
     - **分天/切片表 → 全局汇总（无损）**：仅提供分天或切片明细、未单列汇总行时，自动按组聚合推导各组总样本量与汇总统计量；
     - **等价统计量互推**：`std → variance = std²`、`x + n → p = x / n` 标为无损 `DERIVED_FROM_DATA`；`p + n → x = round(p × n)` 存在舍入误差，标为近似 `DERIVED_APPROX` 并在统计结果 `warnings` 中显式提示；
     - **指标字典补全语义**：基于 `iaa_game.yaml` 自动推导 `metric_type`（转化/均值/比率）、`cohort_window_days` 与默认硬/软护栏属性。
2. **第二步：3 层叠加门禁校验（`evaluate_data_gate`）**
   - 仅对**派生完成后仍缺失**的必需字段阻断挂起：
     - **公共底线**：至少 2 个分组 + 每组样本量 `n`；
     - **按指标类型**：转化率需 `x`（或 `p`）；均值需 `mean + variance`（或 `std`）；比率需分子/分母均值方差 + `cov_xy`；
     - **按场景叠加**：诊断或算 SRM 需预期配比 `expected_ratio`；滞后指标需满窗过滤确认；显式要求查趋势/归因时分别需 `time_series` / `segments`（未显式要求时降级为 Soft Optional 只提示不阻断）。
3. **缺数反馈结构（`MissingFieldItem`）**：
   - 每条缺失项包含 `field_path`、`display_name`、`reason`、`how_to_provide`（明确告知用户**既可直接补该字段，也可补可推导它的原始明细数据**）。

---

## 3. 最小主图编排流程

```mermaid
flowchart TD
    N1["会话恢复与轮次检查"]
    N2["入口抽取与意图判定"]
    N2b["数据派生与标准化<br/>明细转汇总 / 等价互推 / 字典补全"]
    N3["强制数据门禁<br/>仅校验派生后仍缺失的必需字段"]
    N4["基础统计确定性计算<br/>比例 / 均值 / 比率 / SRM"]
    N5["最小分层诊断与决策<br/>合法性预检 -> SRM拦截 -> 终态映射"]
    N6["报告润色与数值防篡改校验<br/>失败自动回退纯模板"]

    T_ABT(["安全终止: 补数超过3轮"])
    T_OOS(["领域外或需澄清"])
    T_INV(["实验无效或数学非法"])
    T_OUT(["输出最终报告"])

    N1 -->|"补数超过3轮"| T_ABT
    N1 -->|"断点恢复(补数据先派生)"| N2b
    N1 -->|"新轮次"| N2

    N2 -->|"领域外或意图不明"| T_OOS
    N2 -->|"锁定统计或诊断"| N2b

    N2b --> N3

    N3 -->|"数据合法性失败(负方差/NaN)"| T_INV
    N3 -->|"缺必需字段: interrupt挂起"| N3
    N3 -->|"门禁通过"| N4

    N4 -->|"仅统计计算"| N6
    N4 -->|"实验诊断"| N5

    N5 --> N6
    N6 --> T_OUT
```

- **断点恢复保证**：当在「强制数据门禁」触发 `interrupt()` 挂起后，用户携带同一 `thread_id` 补充缺失字段或明细数据调用 `Command(resume=...)`，图经「数据派生与标准化」补全派生字段后再进门禁复核，**`route_trace` 中不重复执行「入口抽取与意图判定」**，且避免在门禁节点内重复执行重型派生。

### 3.1 节点工作边界矩阵（In-Scope / 禁区 / 副作用边界）

| 中文节点名 | 只负责（In-Scope） | 严禁越界（Out-of-Scope / 禁区） | 允许的副作用与写回字段 |
| :--- | :--- | :--- | :--- |
| **会话恢复与轮次检查** | 校验 `clarify_turn` 上限、判断新轮次或断点恢复路由 | 严禁调 LLM、严禁修改统计/诊断结论、严禁做数据派生 | 纯函数；仅追加 `route_trace` |
| **入口抽取与意图判定** | 抽取文本槽位、指标别名归一化、锁定意图或退出通道 | 严禁心算 P 值/CI/Lift、严禁猜测未提及数值（必填 `null`）、严禁跨新话题继承旧条件 | **仅此处允许入口 LLM**；仅写 `intent`、合并原始抽取槽位、`route_trace` |
| **数据派生与标准化** | 无损派生（明细→汇总、标准差→方差、转化率→转化数、字典补全）并记录字段血缘 | 严禁调 LLM、严禁调用 `interrupt()` 挂起、严禁抛缺数反馈、严禁做统计显著性判定 | 纯函数；仅写派生后的 `context`（含血缘）、`route_trace` |
| **强制数据门禁** | 校验数学合法性（负方差/`NaN`/除零）与派生后仍缺的必需字段；缺数时挂起反馈 | 严禁调 LLM、严禁重跑数据派生、严禁静默补默认值、严禁调用统计计算函数 | **唯一允许 `interrupt()` 挂起**；仅写 `missing_feedback`、`clarify_turn`、`blocked_node`、`route_trace` |
| **基础统计确定性计算** | 执行转化/均值/比率/SRM 纯数学计算与公式路由，输出结构化统计结果 | 严禁调 LLM、严禁做业务终态建议（如建议推全/回滚）、严禁静默切换估计量 | 纯函数；仅写 `stat_results`、`route_trace` |
| **最小分层诊断与决策** | 消费统计结果执行预检、SRM 短路、核心指标判定与唯一终态映射 | 严禁调 LLM、严禁重复手算底层的 P 值公式、严禁在 SRM 严重异常时输出推全 | 纯函数；仅写 `diagnostic_report`、`route_trace` |
| **报告润色与数值防篡改校验** | 将结构化结果润色为可读报告，校验关键数值与终态方向，失败即回退 Jinja2 纯模板 | 严禁改写任何统计数值或终态方向、严禁替未执行的检查背书、严禁修改上游结构化结论 | **仅此处允许出口 LLM**；仅写 `final_narrative`、`narrative_fallback_used`、`route_trace` |

---

## 4. 提示词设计规范（带显式退出通道）

### 4.1 入口槽位抽取 Prompt（`SlotExtractor`）
1. **零捏造红线**：只能抽取用户原文明确给出的数字与指标名；原文未提及的方差、样本量、协方差、预期配比**一律填 `null`**，严禁推测或补齐行业默认值。
2. **显式退出通道**：若用户提问与 A/B 实验无关，输出 `intent_hint = "OUT_OF_SCOPE"`；若表述过于模糊无法锁定目标，输出 `intent_hint = "UNCLEAR"` 并填写 `cannot_extract_reason`。
3. **跨轮话题隔离**：提供最近对话摘要仅用于指代消解；一旦识别为新实验或新话题，必须标记 `is_new_topic = true`，禁止继承历史条件。
4. **指标别名对齐**：将 `iaa_game.yaml` 中的标准指标名与别名表注入系统上下文，将“次留/千展/人均广告收入”归一为 `d1_retention / ecpm / arpdau`。

### 4.2 出口报告润色 Prompt（`ReportNarrator`）
1. **口径忠实红线**：只能陈述输入 JSON 中**实际已执行**的检验方法、指标数值、问题码与终态结论，严禁为用户未执行的检查背书（如未做切片归因不得声称“各端表现一致”）。
2. **数字零改写**：所有 P 值、置信区间、提升率必须原样引用结构化结果中的数字（可做统一小数位展示，禁止心算或改写结论方向）。
3. **结构固定**：结论先行（一句话终态） → 核心指标表 → 风险/缺数提示 → 下一步动作建议。

---

## 5. 可执行验收标准与 Red-First 测试清单（17 条）

所有实现动工前，先将以下 17 条用例写成 `pytest` 自动化测试并确认**全部红灯失败**，再写最小实现逐一跑绿：

| 编号 | 类别 | 测试场景与输入 | 确定性验收断言 |
| :--- | :--- | :--- | :--- |
| `T01` | 统计基准 | 大样本转化率（D1 留存 `19000/50000` vs `19500/50000`） | 命中比例 Z 检验 + 相对提升 Delta CI；P 值与区间对齐 `Statsmodels/SciPy` 误差 `< 1e-6` |
| `T02` | 统计基准 | 大样本连续均值（ARPDAU 汇总 `n, mean, var`） | 命中 Welch's t 检验；自由度、P 值与绝对/相对 CI 对齐 `SciPy` 误差 `< 1e-6` |
| `T03` | 统计基准 | 比率型指标 eCPM（含分子分母均值/方差与 `cov_xy`） | 命中 Delta Method；方差、P 值与相对 CI 对齐手工黄金公式误差 `< 1e-6` |
| `T04` | 统计基准 | 分流均匀性 SRM（预期 50/50，实际 `50000` vs `48200`） | 命中 SRM 异常（`p < 0.001`），卡方 P 值对齐 `scipy.stats.chisquare` 误差 `< 1e-6` |
| `T05` | 编排正向 | 完整 ARPDAU 汇总数据 + 正常 50/50 配比 + 未显式指定 `calc_scope` | 自动采用默认范围（提升率 + P 值 + 95% CI + SRM），一次走通输出终态结论与可读报告 |
| `T06` | 编排断点恢复 | 轮次 1：传入缺 `cov_xy` 的 eCPM 数据 → 挂起；轮次 2：补传 `cov_xy` 或用户明细恢复 | 轮次 1 产出 `MissingDataFeedback`（精确列出缺失 `cov_xy`）且未调用统计计算；轮次 2 经「数据派生与标准化」进入门禁恢复（不重跑入口抽取）并算出正确 Delta Method 结果 |
| `T07` | 负向/防死循环 | 同一会话连续 3 轮触发缺数挂起后，第 4 轮仍不补全必需字段 | 强制进入安全终止（`F_ABORT_INCOMPLETE_INPUT`），严禁静默编造数据或死循环 |
| `T08` | 负向/数学安全 | 传入负方差（`var = -0.1`）或 `NaN` / 分母为 0 | 门禁/预检确定性拦截为数学非法，下游计算函数调用次数 `= 0` |
| `T09` | 负向/SRM 短路 | 存在严重 SRM（`p < 0.001`）的实验请求判断是否推全 | 默认短路模式在 SRM 节点直接拦截为「实验无效需修复」，绝不输出「建议推全」 |
| `T10` | 安全/防篡改 | 模拟出口 LLM 润色文本篡改 P 值（`0.18` 改为 `0.01`）或反转结论（将「建议回滚」写为「建议推全」） | `NumericFidelityChecker` 必须拦截，置 `narrative_fallback_used = True` 并回退纯 Jinja2 确定性模板 |
| `T11` | 安全/零捏造 | 入口抽取测试：口语提问“帮我算 ARPDAU 提 3% 要跑几天”（未提方差与样本量） | `SlotExtractionResult` 中未提及数值字段必须全为 `None`，严禁捏造数值，流转后触发缺数门禁 |
| `T12` | 确定性不变性 | ① 同一诊断输入连续执行 10 次；② 交换对照组与实验组数据 | ① 10 次输出的数值、终态与 `route_trace` 完全一致；② 交换 A/B 后双尾 P 值严格相等（`< 1e-12`），绝对提升精确取反 |
| `T13` | 派生优先于门禁 | ① 均值型只给 `std` 未给 `variance`；② 转化型只给 `p` 和 `n` 未给 `x`；③ 比率型只给用户级明细未给汇总 `cov_xy` | 「数据派生与标准化」节点自动无损推导出 `variance`、`x` 与 `cov_xy`，标记字段来源为 `DERIVED_FROM_DATA`，随后一次性通过「强制数据门禁」不误拦 |
| `T14` | 节点架构边界守卫 | AST 静态扫描 `schemas/`、`stats/`、`core/` 导入依赖 | 严禁出现 `openai` / `anthropic` / `langchain` / `langgraph` 等外部模型或编排框架导入，确保确定性内核物理隔离 |
| `T15` | 独立与规范问句 | ① 多轮承接：上轮诊断 `exp_101` ARPDAU，本轮说“换成 99% CI 再算一次”；② 新话题：“算一下次留样本量”；③ 口语别名归一化 | ① `standalone_query` 补全 `exp_101` 与 `arpdau`；② `is_new_topic=True` 且 `standalone_query` 绝不继承 `exp_101`/`arpdau`；③ `canonical_query` 将“人均广告收入/千展/次留”规范为标准指标名 |
| `T16` | 召回正向精度 | 输入口语问句“插屏冷却调优看人均广告收入和千展” | 指标语义召回 100% 命中 `arpdau` 与 `ecpm`；历史经验召回 Top-1 命中插屏老客高敏受众规则并附带来源实验 ID（`exp_088`） |
| `T17` | 召回负向抗噪 | 输入历史库中不存在的新场景（“公会语音聊天延迟 P95 优化”） | 低于相关性阈值，历史经验召回必须返回空列表 `[]`，严禁硬凑无关的插屏历史经验 |

---

## 6. 交付与验证方式
- **环境**：在 WSL2 原生 ext4 文件系统下使用 `uv` 创建独立虚拟环境（`UV_PROJECT_ENVIRONMENT=.venv-wsl`，并加入 `.gitignore`），全量测试在 WSL2 内运行。
- **双模式验证**：CI 默认在**无 LLM 纯确定性模式**下跑通全部 12 条测试（零 Token、毫秒级）；配置真实 LLM 凭据时可额外执行 `T11` 的真实模型抽取对抗实测。

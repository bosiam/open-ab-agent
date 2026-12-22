# open-ab-agent

<p><img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11+"/> <img src="https://img.shields.io/badge/Orchestration-LangGraph-1C3C3C" alt="LangGraph"/> <img src="https://img.shields.io/badge/Stats-SciPy%20%2F%20Statsmodels-013243" alt="SciPy & Statsmodels"/> <img src="https://github.com/bosiam/open-ab-agent/actions/workflows/ci.yml/badge.svg" alt="CI"/></p>

`open-ab-agent` 是一个面向 A/B 测试场景的**确定性优先（Deterministic-First）智能体**，专注于**实验可行性估算与选层配比、草稿上线前体检、统计学确定性计算与实验问题分层诊断**。

项目以 **LLM 负责受限抽取与表达 + 确定性状态机（FSM）与纯 Python 统计内核负责决策与计算** 为核心原则，避免通用 ReAct/RAG Agent 在实验决策中常见的数值幻觉、路径飘忽与口径漂移。

---

## 为什么需要 `open-ab-agent`（对比传统非 Agent 流程）

| 实验环节 | 传统非 Agent 流程（手工算账 + 静态平台看板） | `open-ab-agent` 确定性智能体解法 |
| :--- | :--- | :--- |
| **实验排期与选层配比** | 人工写 SQL 查近 14 天方差与触发率、翻样本量计算器、在平台逐层核对剩余流量与冲突实验，耗时且易漏 | 自动拉取历史基线、触发率、全量层占用与历史高敏受众复盘，直接产出「互斥/正交选层 + 流量梯度 + 多组 $\sqrt{K}:1$ 最优配比」与建单提案 |
| **上线前配置排雷** | 依赖资深分析师人肉评审，容易漏掉旧桶未换 Salt、曝光级比率指标误配均值检验、Holdout 错放单层等隐蔽坑 | 绑定平台草稿一键执行 12 项确定性硬伤体检，上线前拦截高代价配置错误 |
| **统计计算与缺数处理** | 静态脚本遇缺字段直接报错，或被人用近似公式硬算（如 eCPM 误用普通 Z 检验）；多轮补数需反复重跑 | **先独立派生再强制门禁（Derive-Before-Gate）**：可从 `std`/明细无损推导的自动补全（`p+n→x` 标注近似派生与舍入提示），真缺项通过 LangGraph `interrupt()` 挂起并在补数后原节点恢复；按指标与分布精确路由公式 |
| **实验诊断与归因** | 平台看板只给大盘 P 值：灰度放量易报假 SRM、硬/软护栏混在一起、指标下跌后仍需人工逐维切片排查 | 按因果层级自动执行分段放量 SRM、平台报表复算对账、硬护栏一票否决、触发稀释与多维切片归因，输出唯一可审计终态 |
| **可信度与平台操作闭环** | 静态报表无可执行闭环；若直接用通用聊天机器人总结，又存在数值幻觉与误操作线上流量风险 | **核心零 LLM + 数值防篡改防火墙 + `ActionProposal`**：10 次运行 bit-level 一致，出口篡改数值或结论自动回退纯模板；核心默认只读，写操作经人工确认后由 `open-ab-platform` Skill 执行 |

更深入的工程权衡（如禁用 ReAct、独立派生避开 `interrupt()` 重放、拒用 RAG 替代确定性规则）详见 [关键架构决策记录（ADR）](./docs/design/architecture-decisions.md)。

---

## 总体架构

![open-ab-agent 总体分层架构](./docs/assets/architecture_overview.svg)

---

## 1 分钟本地运行（Quickstart）

> 说明：以下 Quickstart 与单测以离线确定性模式运行（直接注入结构化上下文），用于验证核心状态机、派生门禁、统计计算与数值防篡改防火墙；生产自由文本交互接入 OpenAI-compatible LLM 完成槽位抽取与报告润色。

```bash
# 1. 安装依赖（推荐使用 uv；Windows + WSL2 建议在 WSL 原生目录使用独立 .venv-wsl）
uv sync --extra dev

# 2. 运行 M1 全量自动化测试（34 条：统计基准、Hypothesis 属性、派生门禁、断点恢复、防篡改、召回与审计回归）
uv run pytest -v tests/m1

# 3. 运行一键端到端演示脚本（缺 cov_xy 挂起恢复 / SRM 自动短路 / LLM 篡改拦截回退）
uv run python examples/demo_m1_walkthrough.py
```

实跑终端录屏（`examples/demo_m1_walkthrough.py` 离线确定性模式真实输出）：

![M1 端到端实跑演示：缺数挂起恢复 / SRM 短路 / 防篡改回退](./docs/assets/demos/demo_m1_terminal_walkthrough.gif)

---

## 核心能力与当前交付进度

| 能力模块 | 当前状态 | 核心覆盖内容 |
| :--- | :--- | :--- |
| **M1 最小垂直切片（主链路可运行）** | **已实现并通过 34 条测试** | 强类型契约 + IAA 指标字典（`iaa_game.yaml`）；转化/均值/比率/SRM 统计核（对齐 `SciPy/Statsmodels` `< 1e-6` + Hypothesis 对称/缩放不变性）；独立派生 + 强制门禁；LangGraph 7 节点主图与 `interrupt()` 断点恢复；`standalone_query` / `canonical_query` + 轻量召回；全量数值白名单防篡改防火墙与 AST 边界守卫 |
| **M2 进阶统计与全量诊断规则** | 规格已定稿（待迭代） | 灰度放量分段 SRM 与阶段分层汇总、CUPED（含比率线性化）、多重检验校正、多因素交互、序贯（GST/mSPRT）、聚类/Switchback、多维切片归因、长期 Holdout 与反转桶闭环 |
| **M3 数据接入与平台开放集成** | 规格已定稿（待迭代） | 手动上传 CSV/Excel（Polars + 脏列名确认）、`open-ab-platform` 只读 SPI + 全量层占用选层配比、图表 IR、`MCP Server` 与操作 Skill 衔接 |
| **M4 LLM 接入与服务化** | 规格已定稿（待迭代） | OpenAI-compatible 结构化抽取 + L5 0% 幻觉率离线评测集、FastAPI（SSE + `to_thread`）、Typer CLI |

---

## 典型验收 Case 流转演示（IAA 游戏场景）

> 说明：以下动图对应 [IAA 自动化测试用例集（74 条）](./docs/testing/test-cases-iaa-v1.md) 中的代表性确定性状态机流转路径。

### 1. 比率指标缺数强制门禁 → 断点恢复 → Delta Method 精确计算（`TC-E2E-01` / `TC-STAT-09`）

![Case 1: 比率指标缺数门禁与断点恢复](./docs/assets/demos/demo_01_data_gate_delta_method.gif)

### 2. 灰度放量分段 SRM 防误报 + IAA 变现与留存权衡归因（`TC-DIAG-05` / `TC-DIAG-09` / `TC-DIAG-12`）

![Case 2: 灰度放量分段 SRM 与变现留存权衡](./docs/assets/demos/demo_02_rampup_srm_tradeoff.gif)

### 3. 外部实验平台报表复算对账（`E005`）与 A/A 校验（`TC-DIAG-17` / `TC-DIAG-18`）

![Case 3: 外部平台报表对账与 A/A 校验](./docs/assets/demos/demo_03_platform_reconcile_aa.gif)

---

## 设计与测试文档导航

- **架构与决策**
  - [关键架构决策记录（ADR）](./docs/design/architecture-decisions.md)
  - [技术架构与工程实现方案](./docs/design/technical-architecture-v1.md)（洋葱内核 + 六边形 SPI、三层记忆、轻量指标语义、`ActionProposal` 写边界）
  - [业界论文与最佳实践 Review 报告](./docs/design/review-v1-industry-benchmark.md)
- **核心状态机规格（纯中文流程图 + 逐节点契约表）**
  - [核心状态机总体设计方案](./docs/design/fsm-design-v1.md)
  - [01 - 意图识别状态机](./docs/design/01-intent-fsm.md)
  - [02 - 查数估算、选层配比与草稿体检状态机](./docs/design/02-design-fsm.md)
  - [03 - 统计学计算状态机](./docs/design/03-stat-calc-fsm.md)
  - [04 - 问题诊断状态机](./docs/design/04-diagnostics-fsm.md)
- **工程 Spec 与自动化测试**
  - [M1 最小垂直切片工程规范（Spec-First）](./docs/specs/m1-vertical-slice-spec.md)
  - [自动化测试方案（L1–L5 分层门禁）](./docs/testing/test-plan-v1.md)
  - [IAA 游戏场景自动化测试用例集（74 条）](./docs/testing/test-cases-iaa-v1.md)

## 生态关联

- [open-ab-platform](https://github.com/bosiam/open-ab-platform)：配套的开源 A/B 实验平台项目，通过标准化只读 SPI 与 `ActionProposal` + Skill 协同覆盖实验管理、选层排期、上线前体检与自动诊断。

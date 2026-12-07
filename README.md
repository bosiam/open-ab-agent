# open-ab-agent

`open-ab-agent` 是一个面向 A/B 测试场景的智能体项目，专注于 **A/B 实验设计** 与 **实验诊断**，旨在帮助产品、算法与数据团队更高效、科学地制定实验方案、排查实验异常并做出可靠决策。

## 核心能力

### 1. A/B 实验设计（Experiment Design）

- **实验假设与指标体系构建**：围绕业务目标明确实验假设，梳理核心指标、辅助指标与护栏指标（Guardrail Metrics），界定实验成功标准。
- **样本量与周期估算**：结合基线指标表现、最小可检测效应（MDE）、显著性水平与统计功效（Power），估算所需样本量、分流比例及合理观测周期。
- **分流与实验结构建议**：提供分流单元选择、分层正交/互斥策略、受众圈选与灰度放量建议，降低实验间相互干扰。
- **方案风险前置评审**：在实验上线前识别常见设计隐患（如样本量不足、指标口径模糊、多重检验风险、周期未覆盖完整业务波动等），输出优化建议。

### 2. A/B 实验诊断（Experiment Diagnostics）

- **实验健康度与数据质量检查**：诊断样本比例不匹配（SRM）、A/A 检验异常、曝光或埋点缺失、流量污染与分流偏差等问题。
- **统计有效性与偏差识别**：识别早停（Peeking）、新奇效应（Novelty Effect）、离群值扰动、网络效应及护栏指标劣化等影响结论可信度的因素。
- **多维下钻与波动归因**：结合人群、版本、渠道、地域等维度进行异质性分析，定位指标异常波动的根因。
- **结构化诊断结论与建议**：整合分析证据，输出清晰的诊断报告与后续动作建议（继续观察、调整配置、排查数据或终止回滚）。

### 3. 统计学计算（Statistical Computation）

- **用户自定义计算范围**：支持由用户按需指定计算项，包括 P 值（Z 检验 / Welch's t 检验 / Delta Method / 非参数检验）、置信区间（CI）、绝对/相对提升（Lift）、样本量与统计功效（Power）、SRM 卡方检验、CUPED 方差缩减、多重检验校正（Bonferroni / BH-FDR）、分位数检验及序贯检验等。
- **统一数据输入与确定性内核**：直接消费手动上传或外部实验平台接入的指标统计量/明细数据，按指标类型自动匹配检验方法并输出结构化计算结果与元数据。

## 信息输入与接入方式

`open-ab-agent` 支持灵活的数据与上下文输入方式，既适合单次离线分析，也支持与企业现有实验体系深度集成：

- **手动上传**：支持用户直接手动上传实验相关的各类信息，包括实验背景与方案文档、指标定义与历史基线数据、分流配置、实验结果报表及明细/聚合数据文件等，无需对接外部系统即可快速开展实验设计、诊断与统计计算。
- **开放接入外部实验平台**：支持通过开放接入的方式，将外部 A/B 实验平台（如 [open-ab-platform](https://github.com/bosiam/open-ab-platform)、自建实验平台或第三方实验平台）中的全量实验信息与数据（实验元数据、配置与分流信息、指标口径、实验报表及监控指标等）统一接入，实现自动化上下文获取与持续诊断。

## 核心架构设计

为保证实验决策的严谨性、可复现性与零幻觉，`open-ab-agent` 采用 **LLM 负责抽取与表达 + 确定性状态机（FSM）负责决策与流转** 的架构，由四大确定性状态机协同组成，并在各关键节点强制内置**缺失信息/数据反馈门禁（Mandatory Data Gate）**：

- **意图识别状态机（Intent Recognition FSM）**：穷举所有用户输入形态、多意图串行/冲突处理、生命周期隐式推断与断点恢复机制。
- **实验设计状态机（Experiment Design FSM）**：覆盖新建/样本量估算/方案评审路径、拓扑与分流单元选型（A/B、A/B/n、多因素、聚类/Switchback）、指标体系校验与上线前风险评审。
- **统计学计算状态机（Statistical Computation FSM）**：按「计算范围 → 实验拓扑 → 指标类型 → 数据门禁 → 样本量与分布特征 → 精确公式路由」流转，完整覆盖转化/均值/比率/分位数指标的大/小样本公式切换、多重对比（Dunnett / Games-Howell / Holm-Bonferroni / BH-FDR）、多因素交互（ANOVA / Logistic / 简单效应）、CUPED 与序贯检验（mSPRT / O'Brien-Fleming）。
- **问题诊断状态机（Experiment Diagnostics FSM）**：按因果层级逐层排查并支持短路/全量双模式，覆盖 SRM 根因细分树、统计有效性、时间趋势、核心×护栏指标矩阵及多维切片归因。

详细设计文档：
- [核心状态机总体设计方案（v1.1）](./docs/design/fsm-design-v1.md)
  - [01 - 意图识别状态机详细设计](./docs/design/01-intent-fsm.md)
  - [02 - 实验设计状态机详细设计](./docs/design/02-design-fsm.md)
  - [03 - 统计学计算状态机详细设计](./docs/design/03-stat-calc-fsm.md)
  - [04 - 问题诊断状态机详细设计](./docs/design/04-diagnostics-fsm.md)
  - [业界论文与最佳实践 Review 报告](./docs/design/review-v1-industry-benchmark.md)
  - [技术架构与工程实现方案（v1.1）](./docs/design/technical-architecture-v1.md)
- 自动化测试方案与用例（IAA 游戏场景）：
  - [自动化测试方案（v1）](./docs/testing/test-plan-v1.md)
  - [IAA 游戏场景自动化测试用例集（57 条）](./docs/testing/test-cases-iaa-v1.md)

## 典型验收 Case 流转演示（IAA 游戏场景）

> 说明：以下动图为基于 `v1.1` 验收规格制作的**确定性状态机流转可视化演示**，对应 [IAA 自动化测试用例集（57 条）](./docs/testing/test-cases-iaa-v1.md) 中的代表性验收路径（代码与自动化测试落地后将同步补充实跑录屏）。

### 1. 比率指标缺数强制门禁 → 断点恢复 → Delta Method 精确计算（`TC-E2E-01` / `TC-STAT-09`）

![Case 1: 比率指标缺数门禁与断点恢复](./docs/assets/demos/demo_01_data_gate_delta_method.gif)

### 2. 灰度放量分段 SRM 防误报 + IAA 变现与留存权衡归因（`TC-DIAG-05` / `TC-DIAG-09` / `TC-DIAG-12`）

![Case 2: 灰度放量分段 SRM 与变现留存权衡](./docs/assets/demos/demo_02_rampup_srm_tradeoff.gif)

### 3. 外部实验平台报表复算对账（`E005`）与 A/A 校验（`TC-DIAG-17` / `TC-DIAG-18`）

![Case 3: 外部平台报表对账与 A/A 校验](./docs/assets/demos/demo_03_platform_reconcile_aa.gif)

## 生态关联

- [open-ab-platform](https://github.com/bosiam/open-ab-platform)：配套的开源 A/B 实验平台项目，可与 `open-ab-agent` 协同打造覆盖实验管理、智能设计与自动诊断的完整 A/B 测试工作流。

## 项目状态

本项目目前处于早期初始化与规划阶段，核心能力与模块正在陆续建设中。欢迎提出想法、反馈需求或参与共建。

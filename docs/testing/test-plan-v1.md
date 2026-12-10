# open-ab-agent 自动化测试方案（v1.2，侧重 IAA 游戏场景）

本文档定义 `open-ab-agent` 的自动化测试体系、覆盖率门禁、IAA（In-App Advertising，广告变现）游戏业务测试基准及 Fixture 数据规范，作为后续自动化测试开发的唯一准绳。

> **契约对齐说明**：本测试方案与测试用例与升级后的 **v1.2 状态机设计文档**（已合入 [业界 Review 报告](../design/review-v1-industry-benchmark.md) 全部 P0/P1/P2 项及 **Holdout / Reverse Experiment / Reversal / Switchback / 滞后指标满窗 Cohort 右删失门禁** 全部升级项）保持 100% 同步对齐，涵盖灰度放量分段 SRM、均值检验估计量保护、Relative Lift Delta CI、比率型线性化 CUPED、硬/软护栏、触发稀释、Twyman 定律、跨层交互、数据粒度门禁及长期 Holdout/反转桶闭环。

---

## 1. 测试分层架构（Test Pyramid）

```mermaid
flowchart TB
    L4["L4 属性与不变性测试 (Property-Based / Invariant)<br/>幂等性 / 对照实验组对称性 / 单调性 / 抗脏数据"]
    L3["L3 端到端多轮闭环测试 (E2E Multi-Turn)<br/>手动上传 & 平台接入 -> 缺数门禁 -> resume_token 恢复 -> 终态输出"]
    L2["L2 状态机路径与门禁测试 (FSM Transition & Gate)<br/>100% 状态节点、转移边、问题码与强制缺失反馈覆盖"]
    L1["L1 统计计算内核单测 (Statistical Kernel + Golden Oracle)<br/>对照 SciPy / Statsmodels / R 基准验证公式精度（误差 < 1e-6）"]

    L1 --> L2 --> L3 --> L4
```

| 层级 | 测试对象 | 自动化框架建议 | 核心验收标准 |
| :--- | :--- | :--- | :--- |
| **L1 统计内核** | Z/Welch's t/Fisher/Delta/Wilson/Bootstrap/CUPED/ANOVA/Logistic/Dunnett/Holm/BH-FDR/mSPRT/O'Brien-Fleming/CR2/HAC/Stratified RI/2×2 Crossover | `pytest` + `scipy` / `statsmodels` Golden Oracle | 数值精度相对误差 `< 1e-6`（Bootstrap 与 RI 类固定随机种子 `seed=42` 精确复现） |
| **L2 状态机引擎** | 意图识别、实验设计、统计学计算、问题诊断 4 大 FSM | `pytest` 参数化表格驱动（JSON Fixture） | 状态节点覆盖率 **100%**；转移边覆盖率 **100%**；`*_DATA_GATE` 阻断覆盖率 **100%** |
| **L3 端到端集成** | 输入归一化（CSV/JSON/Mock 外部平台）+ 多轮追问 + `resume_token` 断点恢复 | `pytest` + Mock Platform Connector | 每次阻断均产出合法 `MissingDataFeedback`；补数后精准从原阻塞节点恢复 |
| **L4 属性与不变性** | 确定性、对称性、抗异常输入 | `pytest` + `hypothesis` | 同一输入重复执行 10 次输出完全一致；交换 A/B 组双尾 P 值严格相等、Lift 精确取反 |

---

## 2. IAA 游戏核心业务场景与指标字典

IAA 游戏（休闲、超休闲、中度混合变现）是 A/B 测试最复杂且最具代表性的场景之一，天然集中了**比率指标、极端重尾/零膨胀、变现与留存权衡、灰度放量、低触发率、SDK 局部故障与广告疲劳**等几乎所有工业界难题。

### 2.1 IAA 核心测试指标基线

| 指标名称 | 英文/字段标识 | 指标类型 | 典型 IAA 业务特征与统计难点 | 测试基线参考值 |
| :--- | :--- | :--- | :--- | :--- |
| **次日/七日留存率** | `d1_retention` / `d7_retention` | `proportion` | 二项转化型；通常作为核心指标或软护栏，存在滞后性（D7/D30 须满窗 Cohort 对齐防右删失） | D1: `38.0%`，D7: `12.5%` |
| **激励视频渗透率** | `rv_penetration` | `proportion` | 二项转化型；常受新入口**新奇效应**影响 | `45.0%` |
| **ARPDAU（人均广告收入）** | `arpdau` | `mean` | 连续重尾 + 轻度零膨胀（重度广告用户 Top 0.1% 贡献 30%+ 收入） | 均值 `$0.085`，标准差 `$0.210` |
| **人均激励视频观看次数** | `rv_views_per_dau` | `mean` | 连续偏态分布；易受广告疲劳或奖励额度影响 | 均值 `3.2`，标准差 `4.8` |
| **广告 eCPM（千次展示收入）** | `ecpm` | `ratio` | **比率型**（$\frac{\sum \text{Rev}_i}{\sum \text{Imp}_i} \times 1000$），必须走 Delta Method | `$12.50` |
| **广告填充率 / 展示率** | `ad_fill_rate` / `ad_show_rate` | `ratio` | **比率型**（分母为广告请求/填充数，非用户数），常因 SDK Bug 局部暴跌 | 填充率 `86.0%`，展示率 `72.0%` |
| **单日人均在线时长** | `session_duration_sec` | `mean` | 连续重尾；常作为插屏加密实验的**软护栏** | 均值 `920s`，标准差 `1150s` |
| **广告加载耗时 P95** | `ad_load_p95_ms` | `quantile` | **分位数型**；需明细或抽样分布计算 | `1850ms` |
| **Crash 率 / ANR 率** | `crash_rate` / `anr_rate` | `proportion` | **极端低比例（`< 1%`）** + **硬护栏**，CI 必须走 Newcombe-Wilson Score CI | Crash: `0.35%`，ANR: `0.18%` |

### 2.2 IAA 典型实验场景覆盖矩阵

1. **插屏广告冷却时间调优**（A/B/n 多组对比：`30s` / `45s` / `60s` vs 对照 `90s`）→ 变现 vs 留存权衡、多重对比校正。
2. **激励视频复活入口 × 奖励倍率全因子实验**（2×2 多因素）→ 交互效应与简单效应分析。
3. **第 10 关失败复活激励改版**（低触发率 8%）→ 反事实触发分析与效应稀释诊断。
4. **聚合广告 SDK 升级 / 竞价底价（Bidding Floor）调整** → 比率指标 eCPM、硬护栏 Crash/ANR、灰度放量（`1%→10%→50%`）分段 SRM 与 iOS/Android 单版本局部故障定位。
5. **新激励场景（体力/皮肤试用）上线** → 新奇效应衰减与 7 天完整周期校验。
6. **广告变现层 × 关卡难度层重叠实验** → Google 重叠实验跨层交互诊断。
7. **广告变现业务线 Q3 全局 Holdout（3%）与推全后反转桶（5%）** → Baseline Domain 隔离、滞后指标满窗 Cohort 右删失门禁（`E006`）、不对称小桶 CUPED、角色方向锁定、`E101e/E104/E409` 及专属终态复盘。
8. **广告竞价底价 / 双边运力 Switchback 与正向 A/B 对调验证（Reversal）** → 分层随机化与 Burn-in 窗口、时段固定效应 + HAC / 分层精确 RI、$W_{t-1}$ 残留检验（`E305`）及两阶段正反一致性检验（`E306`）。

---

## 3. 自动化测试 Fixture 统一格式规范

所有测试用例（见 [test-cases-iaa-v1.md](./test-cases-iaa-v1.md)）落地自动化时，统一使用 JSON Fixture 驱动 `pytest`，结构如下：

```json
{
  "case_id": "TC-STAT-09",
  "suite": "stat_calc",
  "title": "IAA 比率型指标 eCPM 缺失协方差触发强制数据门禁",
  "tags": ["p0", "iaa", "ratio", "data_gate"],
  "input": {
    "user_text": "帮我计算这批广告数据的 eCPM 的 P 值和 95% 置信区间",
    "source_type": "manual_upload",
    "data_granularity": "AGGREGATED",
    "context": {
      "stat_request": { "calc_scope": ["p_value", "ci"], "alternative": "two_sided", "confidence_level": 0.95 },
      "runtime_data": {
        "metrics": {
          "ecpm": {
            "metric_type": "ratio",
            "cells": {
              "control": { "n": 50000, "numerator_mean": 0.085, "numerator_var": 0.044, "denominator_mean": 6.8, "denominator_var": 32.1 },
              "treatment": { "n": 50120, "numerator_mean": 0.089, "numerator_var": 0.046, "denominator_mean": 6.9, "denominator_var": 33.0 }
            }
          }
        }
      }
    }
  },
  "expected": {
    "terminal_state": "F_MISSING_DATA_FEEDBACK",
    "blocked_node": "C3_DATA_GATE",
    "missing_required_fields": [
      "runtime_data.metrics.ecpm.cells.control.cov_xy",
      "runtime_data.metrics.ecpm.cells.treatment.cov_xy"
    ],
    "route_trace_contains": ["C0_SCOPE_RESOLVE", "C1_TOPOLOGY_DETECT", "C2_METRIC_TYPE_DETECT", "C3_DATA_GATE"],
    "resume_token_present": true
  }
}
```

---

## 4. 覆盖率与发布门禁（CI Gate）

- **P0 用例通过率**：`100%`（任何 P0 统计公式或强制门禁失败直接阻断合并）。
- **状态机结构覆盖**：四大 FSM 所有状态节点 `100%`、所有转移边 `100%`、所有错误码/问题码 `100%`。
- **静默降级零容忍**：所有 Hard Missing 用例均须断言**未触发任何下游计算函数（Call Count = 0）**且返回非空 `MissingDataFeedback`。
- **数值精度回归**：L1 Golden Oracle 误差阈值 `rel_tol = 1e-6`（解析公式）/ `seed=42` 精确快照（重采样方法）。
- **设计变更优先同步测试（Design-Change → Test-First Sync）**：凡设计文档发生节点拆分/增删、门禁规则、状态流转或数据契约变更，必须当次优先评估并同步更新 `docs/specs/`、`docs/testing/test-cases-iaa-v1.md` 及对应自动化测试，严禁设计文档变更而测试规格滞后。

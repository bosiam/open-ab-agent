# open-ab-agent 代码审计报告独立复核报告

| 项 | 内容 |
| :--- | :--- |
| 复核日期 | 2026-12-11 |
| 复核对象 | `open-ab-agent` 工作区 HEAD `32c25f7`（`main`，干净）；审计报告声明的 `824bc9a` 为其父提交 |
| 被复核文档 | `docs/design/code-audit-2026-12-11.md`、`scripts/audit_findings_probe.py` |
| 复核环境 | WSL2 / Ubuntu-24.04 / Python 3.12.3 / `.venv-wsl` |
| 复核方法 | 实跑探针脚本 + 逐条读码定位因果 + 交叉检索配置/文档/测试 + 复跑基线 |
| 基线复验 | `pytest tests/m1 -q` → 17 passed；`ruff check src tests` → All checks passed（与原报告一致） |

---

## 一、总体结论

**原审计报告的主结论成立，但存在 3 处需要修正的事实性偏差。**

19 条缺陷中，**18 条完全证实，1 条（P2-17）核心结论成立、证据性子陈述不成立**。10 个行为探针全部实跑复现，输出与报告记录一致。原报告的核心判断——"6 个确定性缺陷会直接产出错误决策，且现有 17 条测试全部覆盖不到"——经独立验证成立。

| 判定 | 条数 | 条目 |
| :--- | :--- | :--- |
| 完全证实 | 18 | P0-1～P0-6、P1-7～P1-14、P2-15/16/18/19 |
| 部分证实（核心成立、证据有误） | 1 | P2-17 |
| 证伪 | 0 | — |

需要修正的原报告偏差：

1. **审计对象 commit 已滞后一个提交**：报告写 `824bc9a`，实际 HEAD 为 `32c25f7`。但 `git diff --stat 824bc9a HEAD` 显示后者仅新增了审计报告与探针脚本两个文件，`src/` 与 `tests/` 完全一致，故代码层结论不受影响。
2. **探针数量自述不一致**：报告方法段落写"编写 6 组行为探针脚本"，实际脚本含 10 个探针函数，报告"复现方式"段落也列了 10 条映射。
3. **P2-17 的 `.mypy_cache` 证据不存在**：工作区无该目录（仅有 `.pytest_cache`、`.ruff_cache`、`.venv-wsl`），"本地跑过 mypy"的推断无事实依据；但"无 mypy 配置、ruff 未固化 lint 规则"的结论成立。

---

## 二、P0 逐条复核：6 条全部证实

### P0-1 `direction` 字段从未被读取 —— 完全证实

- 代码证据：`src/open_ab_agent/core/diagnostics.py:47-48` 直接以 `r.absolute_lift < 0` 判定负向退化，全路径无方向修正；`domain_packs/iaa_game.yaml:96/104` 明确标注 `crash_rate` / `anr_rate` 为 `lower_is_better` 且 `default_guardrail_kind: hard`；`schemas/semantics.py:24` 定义了 `MetricSpec.direction`，`normalize_and_derive` 只消费 `metric_type` 与 `cohort_window_days`，方向字段被加载后丢弃。
- 实跑证据：崩溃率 0.008→0.006，p=8.138e-08，终态 `F_ROLLBACK_IMMEDIATELY`。
- 结论：护栏指标改善被判为回归，且真实劣化（lift > 0）会被判为 `F_SHIP_RECOMMENDED`。这是全部条目中代价最高的错误，原报告优先级判断正确。

### P0-2 alpha 双轨 —— 完全证实

- `graphs/root_graph.py:159`：`alpha = 1.0 - ctx.stat_request.confidence_level`；`core/diagnostics.py:46`：`alpha = ctx.design_spec.alpha or cfg.default_alpha`；`schemas/context.py:72` 中 `DesignSpec.alpha` 默认 0.05。
- 全仓检索未发现任何把 `confidence_level` 回写 `design_spec.alpha` 的代码。99% 置信请求下统计层用 0.01、诊断层用 0.05，同一报告内可出现"CI 跨 0 但判显著"。

### P0-3 单侧 p 值 + 双侧 CI 临界值 —— 完全证实

- `stats/mean.py:58`、`stats/proportion.py:68`、`stats/ratio.py:64` 三处均无条件使用 `alpha / 2.0` 计算临界值，而 p 值走 `alternative` 单侧分支。
- 实跑证据：n=1000 时单侧 p=0.0446、CI=[-0.00261, 0.03661] 含 0，口径冲突成立。
- **补充发现**（原报告未明确列出）：`alternative` 参数不仅无抽取入口（`slot_extractor.py:158-165` 只抽取 variance / sample_size / confidence_level），且三处统计函数对未知取值静默降级为双侧（`mean.py:31`、`proportion.py:40`、`ratio.py:58-63`）。这使单侧分支同时具备"无入口"与"拼错也无声降级"两种契约失效。

### P0-4 `quantile` 指标静默丢失 —— 完全证实

- `schemas/context.py:19` 定义 `MetricType.QUANTILE`；`core/gates.py:236` 只检查 `metric_type is None`，不校验取值是否受支持；`graphs/root_graph.py:168-207` 仅三种类型分支。
- 实跑证据：门禁 `passed=True, missing_required=0`，而 `stat_results` 不会产生该指标条目。

### P0-5 多臂实验静默截断 —— 完全证实

- `graphs/root_graph.py:26-32` 的 `_pick_two_arms` 取 control + 第一个非 control；`core/gates.py:225` 只校验 `len(cells) < 2`，无臂数上界校验。三臂输入实跑丢弃 `exp_b`，无告警。

### P0-6 负方差被静默抹平为 0 —— 完全证实（代码层面），触发条件需限定

- `stats/ratio.py:47-48` 的 `max(var_rc, 0.0)` / `max(var_rt, 0.0)` 确实存在；实跑得到 p=1.0、CI=(0.0, 0.0)。
- **限定条件**：该探针使用量纲明显错误的 `cov_c=100.0` 作为输入。若协方差由 `normalize_and_derive` 从原始明细正确计算（`np.cov`），负值不应出现。因此严重性取决于上游数据质量。但"把输入错误静默转换为业务结论"的设计缺陷成立，修复建议（负值抛错）合理。

---

## 三、P1 逐条复核：8 条全部证实

| 条目 | 判定 | 关键证据 |
| :--- | :--- | :--- |
| P1-7 补数路径走死 | 完全证实 | `gates.py:336-358` 仅支持 6 段 cell 路径与 `design_spec.expected_ratio`；门禁要求 4 段 `metric_type` 路径（`gates.py:236-244`）；补丁被静默丢弃，实跑三轮后必然 `F_ABORT_INCOMPLETE_INPUT`。 |
| P1-8 数值防篡改覆盖不足 | 完全证实 | `numeric_fidelity.py:69-90` 只校验 P 值与结论方向；实跑篡改提升率/CI 未被拦截（`fallback_used=False`），科学计数法诚实文本被误判回退。 |
| P1-9 结论方向靠裸子串 | 完全证实（代码逻辑） | `numeric_fidelity.py:83-90` 的 `"建议推全" in llm_text` 会对"不建议推全"误判；`"可以放量"` 等合法表述绕过检查。原脚本无独立探针，但代码逻辑足以定论。 |
| P1-10 模板写死 95% | 完全证实 | `numeric_fidelity.py:34` 字面量 `95%绝对CI`；`render_deterministic_template` 无 `confidence_level` 参数。 |
| P1-11 p→x 非无损 | 完全证实 | `gates.py:136-140` 用 `round(p * n)` 反推并标记 `DERIVED_FROM_DATA`；实跑偏差 49。`technical-architecture-v1.md:281` 明确把 `p+n→x` 写成"无损等价派生"，文档承诺被证伪。 |
| P1-12 `calc_scope` 只写不读 | 完全证实 | 全仓检索仅命中抽取、写入与默认值填充（`slot_extractor.py:167-181`、`root_graph.py:64-65/153-157`），`stat_compute_node` 无消费。 |
| P1-13 `thresholds` 未使用 | 完全证实 | `gates.py:206` 丢弃参数，`missing_optional` 在 209 行初始化后从未 append，三层门禁实为两层。 |
| P1-14 SRM 分母数据来源 | 完全证实（条件性） | `gates.py:143-147` 在 group 缺失时把 `cell.n` 反填为 `groups[g].sample_size`，`root_graph.py:210-221` 以此为 SRM 观察值。**限定条件**：若数据接入层显式提供 `groups[g].sample_size`，反填不会发生；风险仅在缺该字段时触发。 |

---

## 四、P2 逐条复核：4 条证实，1 条部分证实

| 条目 | 判定 | 关键证据 |
| :--- | :--- | :--- |
| P2-15 没有 CI | 完全证实 | 仓库无 `.github/workflows`；`README.md:3` 徽章 `Tests-17%20M1%20Passing` 为静态图片 URL。 |
| P2-16 依赖声明与运行不一致 | 完全证实 | `pyproject.toml:18` `langgraph>=0.2` 无上界（`uv.lock` 锁 1.3.1）；:19 `langgraph-checkpoint-sqlite` 在 src/tests/examples 中零引用；:25 `hypothesis` 在测试中零引用。 |
| P2-17 类型检查未固化 | **部分证实** | 成立部分：`pyproject.toml` 无 `[tool.mypy]`、无 `[tool.ruff.lint] select`。**不成立部分**：工作区不存在 `.mypy_cache`，"本地跑过 mypy"无证据；现存缓存为 `.pytest_cache` 与 `.ruff_cache`。 |
| P2-18 规格外终态 | 完全证实 | `root_graph.py:260` 兜底为 `F_STAT_RESULT`；`_TERMINAL_ZH_MAP`（`numeric_fidelity.py:20-27`）及设计文档（排除审计报告本身）均无该枚举。复核中曾怀疑设计文档含该值，经定位确认命中来自审计报告文件自身，原判定无误。 |
| P2-19 测试盲区覆盖全部 P0 | 完全证实 | 17 条测试 t01～t17；关键词检索显示 `alternative` 仅以 `"two_sided"` 出现在黄金值测试，`direction` / `quantile` / 多臂 / 4 段 patch / 科学计数法均零命中。防火墙测试 T10 只覆盖 P 值篡改与结论反转，与 P1-8 一致。 |

---

## 五、对原报告修复顺序建议的复核意见

原报告的 11 步修复顺序整体合理，前 6 条属于确定性修复的判断成立。补充两点：

1. **P0-1 应与回归测试同批提交**：方向语义修复会改变现有黄金值测试的预期终态，需同步核对 `test_stats_golden.py` 与 `test_graph_orchestration.py` 中依赖 `absolute_lift` 符号的断言。
2. **P0-3 应先决定产品口径再改代码**：单侧检验目前无用户输入入口。直接改 CI 临界值会产生一个用户无法触发的行为变更；更低成本的方案是先删除单侧分支或在抽取层补齐入口，二者需明确取舍，不宜只改统计函数。

---

## 六、复核结论

- 项目地基判断成立：统计内核为纯函数、AST 守卫有效、17 条测试与 ruff 基线复验通过。
- 缺陷清单可信：18/19 完全证实，1 条证据瑕疵不改变结论；原报告可用于指导修复排期。
- 主要风险不在"代码不能跑"，而在"能跑、测试全绿、但会输出错误决策"——P0-1 与 P0-6 是典型的静默错误路径，应优先处理。
- 建议将本复核报告与探针脚本一同入库，并在修复时按 P0 逐条补回归测试（红→绿），使"17 passed"从覆盖度指标转变为正确性指标。

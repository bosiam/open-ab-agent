# open-ab-agent 代码审计报告（M1 交付态）

| 项 | 内容 |
| :--- | :--- |
| 审计日期 | 2026-12-11 |
| 审计对象 | `bosiam/open-ab-agent` @ `824bc9a`（main，工作区干净） |
| 代码规模 | `src/` 约 1,800 行，`tests/` 约 720 行，`docs/` 约 2,040 行 |
| 运行环境 | WSL2 / Python 3.12 / `.venv-wsl`；langgraph 1.3.1、pydantic 2.14.4、scipy 1.18.1、statsmodels 0.15.0、numpy 2.5.5 |
| 基线状态 | `pytest tests/m1 -q` → **17 passed**；`ruff check src tests` → **All checks passed** |
| 审计方法 | 通读 `src/` 全部模块 + 跑通现有测试 + 编写 6 组行为探针脚本实跑验证（不依赖读码推断） |

## 结论摘要

地基是成立的：统计内核是纯函数、AST 静态守卫锁死了核心包对 LLM/LangGraph 的依赖、17 条测试真实通过、wheel 打包正确携带了 `domain_packs/iaa_game.yaml`。

问题集中在两类：

1. **6 个确定性缺陷会直接产出错误决策**，且现有 17 条测试全部覆盖不到（所以能全绿）。
2. **文档承诺与代码实现存在落差**，尤其是"无损推导""数值防篡改""补数后原节点恢复"三条对外叙事。

| 等级 | 条数 | 判定标准 | 现有测试能否发现 |
| :--- | :--- | :--- | :--- |
| P0 | 6 | 会输出错误统计结论或错误终态 | 全部否 |
| P1 | 8 | 声明与实现不符 / 流程走死 / 静默丢失 | 全部否 |
| P2 | 5 | 工程化与可维护性 | 否 |

---

# P0 会直接输出错误决策的缺陷

## P0-1 `direction` 字段从未被读取，lower_is_better 指标判反

**证据**

- `src/open_ab_agent/domain_packs/iaa_game.yaml` 中 `crash_rate`、`anr_rate` 标注 `direction: lower_is_better`。
- `grep -rn "direction" src/` 的结果只命中 yaml 与两处 docstring，**没有任何代码读取该字段**。
- `core/diagnostics.py:47-48` 一律按"p 显著且 lift < 0 → 负向退化"判定：

```python
any_sig_neg = any(r.p_value < alpha and r.absolute_lift < 0 for r in primary_results)
any_sig_pos = any(r.p_value < alpha and r.absolute_lift > 0 for r in primary_results)
```

**实跑探针输出**

```
[1] lower_is_better 指标（crash_rate 下降）诊断结论
  crash_rate: 对照=0.008 实验=0.006, p=8.138e-08, lift=-0.00200
  诊断终态 = F_ROLLBACK_IMMEDIATELY
```

崩溃率从 0.8% 降到 0.6%（下降 25%，p=8.1e-08）被判为"核心指标显著负向退化，建议立即回滚实验"。护栏指标（crash_rate / anr_rate 都标 `default_guardrail_kind: hard`）恰恰是最不该判反的一类。

**影响**：护栏指标改善被当成回归，可能误停正确实验；反过来真的劣化（crash 上升 → lift > 0）会被判为 `F_SHIP_RECOMMENDED`，属于最高代价的错误。

**修复**：把 `MetricSpec.direction` 注入诊断，统一改用带符号效应 `signed_effect = lift * (+1 if higher_is_better else -1)`，`any_sig_neg/pos` 全部基于 `signed_effect`。

## P0-2 alpha 双轨，报告自相矛盾

**证据**

- `graphs/root_graph.py:159`：`alpha = 1.0 - ctx.stat_request.confidence_level`（随用户置信度变化）。
- `core/diagnostics.py:46`：`alpha = ctx.design_spec.alpha or cfg.default_alpha`（默认写死 0.05）。

**影响**：用户要 99% 区间时，CI 用 `alpha=0.01`，显著性判定仍用 `0.05`。会出现在同一份报告里"CI 跨 0"但诊断结论为"显著"的矛盾输出，也会出现相反情况。两个 alpha 来源不合并，任何置信度 ≠ 95% 的请求都不可信。

**修复**：以 `stat_request.confidence_level` 为唯一真源，在 `entry_extract` / `stat_compute` 阶段回写 `design_spec.alpha = 1 - confidence_level`，诊断只读这一个值。

## P0-3 单侧检验：p 值单侧、CI 用双侧临界值

**证据**

- `stats/mean.py:58`：`t_crit = t.ppf(1.0 - alpha / 2.0, df=df)`
- `stats/proportion.py:68`：`z_crit = norm.ppf(1.0 - alpha / 2.0)`
- `stats/ratio.py:64`：同上
- 三处 p 值都支持 `alternative="greater"/"less"`，CI 却永远是双侧临界值。

**实跑探针输出**

```
[4b] 单侧 alternative=greater 时 p<0.05 但双侧 CI 跨 0
n=1000 单侧p=0.0446 CI=[-0.00261, 0.03661] CI含0=True
n=2000 单侧p=0.0081 CI=[0.00314, 0.03086] CI含0=False
```

n=1000 场景：p=0.0446 判"显著"，同一份结果里的 95% CI 却包含 0。

**附带问题**：`StatRequest.alternative` 默认 `two_sided`，`slot_extractor` 从不解析"单侧/更大/更小/方向"这类表述，所以单侧分支目前是**有代码无入口**的死逻辑——要么补齐抽取入口并按单侧口径算 CI，要么删掉单侧分支。

## P0-4 `quantile` 指标被门禁放行后静默丢失

**证据**

- `schemas/context.py:19` 定义了 `MetricType.QUANTILE`。
- `core/gates.py` 的类型分支只有 `PROPORTION / MEAN / RATIO`，`QUANTILE` 不匹配任何 `elif`，因此只要 `n` 就算通过。
- `graphs/root_graph.py:168/178/190` 的 `stat_compute_node` 同样只有三种分支，`QUANTILE` 不会产生 `stat_results` 条目。

**实跑探针输出**

```
[5] quantile 指标：门禁是否放行 / 是否有统计结果
  门禁 passed=True missing=0  (仅凭 n 即放行)
  stat_compute 中无 QUANTILE 分支 -> 该指标不会出现在 stat_results 中，静默丢失
```

**影响**：用户提交 P90 时长这类指标，门禁说"数据齐了"，报告里却没有这个指标，也没有任何提示——属于最坏的一类失败（无报错、无结果）。

**修复**：短期在门禁里对 `QUANTILE` 显式拒收并给出 `T-2 分位数检验待 M2 支持` 的说明；中期补 `quantile` 路由（bootstrap / 分位数 CI）。

## P0-5 多臂实验被静默截断

**证据**：`graphs/root_graph.py:26`

```python
def _pick_two_arms(cells: dict[str, Any]) -> tuple[str, str]:
    keys = list(cells.keys())
    if "control" in cells:
        ctrl = "control"
        treat = next(k for k in keys if k != "control")
        return ctrl, treat
    return keys[0], keys[1]
```

**影响**：`A/A/B`、`A/B/C` 三组实验只取 control + 第一个非 control，第三组直接丢弃，门禁也不校验臂数；结果是一份"看起来正常"的两组结论，没有任何提示。

**修复**：门禁新增"臂数 > 2 需显式指定对比臂"的硬性检查；`design_spec` 增 `compare_arm`，缺省时报错而非静默取第一个。

## P0-6 负方差被静默抹平为 0

**证据**：`stats/ratio.py:47-48`

```python
var_rc = max(var_rc, 0.0)
var_rt = max(var_rt, 0.0)
```

**影响**：协方差传入量纲错误（例如 `cov_xy` 传的是相关系数而非协方差）时，`var_rc` 算出负值被抹成 0，`se=0` 触发 `z=0, p=1.0` 分支，输出"完全无差异"，把数据错误变成了业务结论。这是静默失败里最难排查的一种。

**修复**：`var < -eps` 直接抛 `ValueError`，并纳入 `F_CALC_INVALID` 通道；仅允许 `|var| <= eps` 的浮点误差归零。

---

# P1 声明与实现不符

## P1-7 补数流程存在补不通的字段，必然走死

**证据**：`core/gates.py:344` `apply_context_patch` 只处理两种路径：

- 6 段 cell 路径 `runtime_data.metrics.{m}.cells.{g}.{field}`
- `design_spec.expected_ratio`

而门禁会要求 4 段路径 `runtime_data.metrics.{m}.metric_type`，该补丁被**静默丢弃且不抛异常**。

**实跑探针输出**

```
[6] resume patch 能否补齐门禁要求的 metric_type
  门禁要求的字段: ['runtime_data.metrics.custom_metric.metric_type']
  打补丁后 metric_type = None  (补丁被静默丢弃，无报错)
  再次门禁仍缺: ['runtime_data.metrics.custom_metric.metric_type'] -> 三轮后必然 F_ABORT
```

**影响**：任何不在 `iaa_game.yaml` 里的自定义指标，都必然进入 `F_ABORT_INCOMPLETE_INPUT`，用户无论在补数界面里怎么填都补不上。这与 README "真缺项通过 `interrupt()` 挂起并在补数后原节点恢复"的叙事直接冲突。

**修复**：(a) 支持 4 段元数据路径与 5 段 groups 路径；(b) 未识别的 patch 路径必须抛错或至少写 `unapplied_patches` 并回传给前端，不允许静默吞掉。

## P1-8 数值防篡改的实际覆盖远小于宣称

**证据**：`llm/numeric_fidelity.py` 只做两件事——校验 P 值、校验结论方向。绝对值提升、相对提升、CI 上下界、均值，全部不校验。

**实跑探针输出**

```
[3b] 只篡改提升率/区间（不动 P 值）是否会回退
  fallback_used=False  (真值相对提升 1.18%、CI 跨 0，文本 3.5% 未被拦)
```

文本写"提升 3.5%、95% 置信区间 [0.030, 0.040]"（真值 1.18%、CI 跨 0），系统照单全收。

**同时存在反向误判**：`numeric_fidelity.py:71` 的正则 `([0-9]+(?:\.[0-9]+)?)` 不认科学计数法

```
[3] 数值防火墙：科学计数法 / 绝对值篡改
  诚实文本使用科学计数法 -> fallback_used=True violations=['P值篡改: 文本=3.2, 实际=[3.2e-05]']
```

诚实的 `P值为 3.2e-05` 被解析成 `3.2` 去比对 `3.2e-05`，触发错误回退。

**修复**：把校验从"文本正则"改成"结构化数字白名单 + 数值容差匹配"——从 `StatComputationResult` 生成所有合法数字集合（含相对/绝对提升、CI 端点），文本中出现的任何数值必须命中该集合，未命中即回退。正则需支持 `e` 记数法。

## P1-9 结论方向校验靠裸子串，双向都可能错

**证据**：`llm/numeric_fidelity.py:80-90` 用 `"建议推全" in llm_text` 之类的子串判断。

**影响**：`不建议推全`、`暂缓推全` 会命中"建议推全"被误判为方向反转；`可以放量`、`可全量` 这类合法同义表述又会绕过检查。

**修复**：改为"必须包含终态对应的规范结论短语"的白名单制（正向约束），而不是反向禁词匹配。

## P1-10 模板写死 "95%绝对CI"

**证据**：`llm/numeric_fidelity.py:34` 的 Jinja2 模板中是字面量 `95%绝对CI`。

**实跑探针输出**

```
[7] 99% 置信水平下的模板文案
- 指标 arpdau（...）：对照=0.085，实验=0.086，绝对提升=0.001，P值=0.18，95%绝对CI=[-0.0005, 0.0025]
```

数字是 99% 口径算的，标签写着 95%——数字对、标签错，是最容易骗过自己和用户的一类错误。

**修复**：模板接收 `confidence_level` 渲染标签；`check_and_render_narrative` 传入 `ctx.stat_request.confidence_level`。

## P1-11 "无损推导"对 p→x 不成立

**证据**：`core/gates.py` 中 `cell.x = round(cell.p * cell.n)`，并标记 `FieldSource.DERIVED_FROM_DATA`。

**实跑探针输出**

```
[2] p -> x 反推是否“无损”
  真实 x=123451, 平台回传 p=0.1235 -> 派生 x=123500 (偏差 49)
```

平台按 4 位小数回传转化率（常见做法），1,000,000 量级样本反推转化数偏 49，边界样本足以翻转显著性。`x → p` 方向同样是精度截断。

**修复**：区分 `DERIVED_FROM_DATA`（std↔variance，真无损）与 `DERIVED_APPROX`（p↔x，带精度损失）。派生 x 时同时记录 `x_precision_error ≈ n * 1e-4`，在报告中显式声明"转化数为反推值，误差 ±50"，并在 p 值落在 `[alpha ± 误差带]` 时降级为"结论不稳定"。

## P1-12 `calc_scope` 只写不读

**证据**：`llm/slot_extractor.py:167-181` 抽取 `calc_scope`，`graphs/root_graph.py:64-65` 写入 `ctx.stat_request.calc_scope`，`root_graph.py:153-157` 补默认值，但 `stat_compute_node` 从不读它。

**影响**：用户明确说"只看 p 值"，系统仍然全量计算并全量输出，意图契约是假的。

**修复**：`stat_compute` 按 scope 裁剪计算与输出；或删除该字段，不要留空壳契约。

## P1-13 门禁的 `thresholds` 参数完全未使用，第二层门禁未实现

**证据**：`core/gates.py:206` `_ = thresholds or GlobalThresholds()`；`missing_optional` 在所有分支里恒为空列表。

**影响**：`DataGateResult` 声明了三层结构，实际只有"必填缺失 + 数学有效性"两层；`GlobalThresholds` 的 27 个阈值里，门禁真正消费的为零。

**修复**：接上 `min_sample_normal_approx`、`extreme_proportion_bounds` 等阈值到可选提示（`missing_optional`），或把 `thresholds` 参数与 `missing_optional` 一起删掉，保持契约诚实。

## P1-14 SRM 的分母取错数据来源

**证据**：`core/gates.py:143` 在 derive 阶段把某个 metric 的 `cell.n` 反填进 `runtime_data.groups[g].sample_size`；`root_graph.py` 的 SRM 分支随后用 `runtime_data.groups` 作为观察值。

**影响**：SRM 校验的是"某一个指标的样本量分布"，而不是分流桶曝光数。多指标分母不同时（eCPM 只对曝光用户计算、D1 留存对全量用户计算），SRM 结果取决于"哪个指标先被处理"，结论不可解释。

**修复**：SRM 只接受显式曝光计数（`runtime_data.groups[g].sample_size` 由数据接入层直接提供），禁止从 metric cell 反填；缺失时按"无法校验 SRM"处理而非用替代值。

---

# P2 工程化

## P2-15 没有 CI

仓库无 `.github/workflows`，17 条测试与 ruff 全靠本地手动执行；README 徽章 `Tests-17 Passing` 是写死的静态图片，测试数量一变就失真。

**修复**：加最小 workflow——`uv sync --extra dev && uv run ruff check && uv run pytest -q`，徽章改为动态 badge。

## P2-16 依赖声明与实际运行不一致

- `pyproject.toml` 声明 `langgraph>=0.2`，实际跑在 **1.3.1**，无上界；`uv.lock` 是唯一护栏，`pip install .` 可能解析到未来不兼容的大版本。
- `langgraph-checkpoint-sqlite` 声明但未使用（示例与测试都只用 `MemorySaver`）。
- `hypothesis` 在 dev 依赖里，但 `tests/` 中零属性测试。

**修复**：`langgraph>=1.3,<2`；删除未使用依赖；要么补 property-based 测试（正好适合统计函数的对称性/单调性），要么移除 hypothesis。

## P2-17 类型检查未固化

磁盘上有 `.mypy_cache`，说明本地跑过 mypy，但 `pyproject.toml` 无 mypy 配置、CI 无该环节。ruff 只跑默认规则集，没有 `[tool.ruff.lint] select`，等于只做了语法与未使用变量检查。

**修复**：加 `[tool.mypy] strict` 子集 + `[tool.ruff.lint] select = ["E","F","I","B","UP","SIM"]`，进 CI。

## P2-18 代码产生规格外终态

`narrate_and_verify_node` 在 STAT_CALC 路径用 `state.get("terminal_state") or "F_STAT_RESULT"`，但设计文档的终态集合与 `_TERMINAL_ZH_MAP` 都没有 `F_STAT_RESULT`。

**影响**：文档与代码的终态枚举不一致，前端若按文档枚举做分支会漏处理。

**修复**：把 `F_STAT_RESULT` 补进文档与映射表，或在 STAT_CALC 路径改用已有终态。

## P2-19 测试盲区正好覆盖全部 P0

17 条测试覆盖了：默认 scope 完成链路、缺 `cov_xy` 挂起恢复、超轮次安全终止、严重 SRM 短路、确定性与 A/B 对称性、统计黄金值、派生门禁、AST 边界守卫、召回与防火墙。

未覆盖：`direction` 语义、单侧 CI 口径、`QUANTILE` 路由、多臂截断、4 段 patch 路径、科学计数法。**P0 全部落在这个盲区里**，所以 17 条全绿并不代表正确性达标。

**修复**：按本报告每条 P0 配一条回归测试（红→绿），先把当前错误行为固化成失败用例。

---

# 复现方式

本报告中每条缺陷都有对应的可执行探针，脚本已随报告入库（只读，不修改仓库状态）：

```bash
cd ~/bigdata-agent/open-ab-agent
PYTHONPATH=src .venv-wsl/bin/python scripts/audit_findings_probe.py
```

覆盖关系：`P0-1` direction、`P0-2` alpha 双轨、`P0-3` 单侧 CI、`P0-4` quantile、`P0-5` 多臂、`P0-6` 负方差、`P1-7` patch 路径、`P1-8` 防火墙、`P1-10` 模板标签、`P1-11` p→x 精度。

关键片段（P0-1 最小复现）：

```python
from open_ab_agent.core.diagnostics import run_minimal_diagnostics
from open_ab_agent.schemas.context import DesignSpec, ExperimentContext, MetricCell, MetricData, MetricType, RuntimeData
from open_ab_agent.stats import proportion

ctx = ExperimentContext(
    experiment_id="exp-crash",
    design_spec=DesignSpec(primary_metrics=["crash_rate"]),
    runtime_data=RuntimeData(metrics={"crash_rate": MetricData(
        metric_type=MetricType.PROPORTION,
        cells={"control": MetricCell(n=100000, x=800), "treatment": MetricCell(n=100000, x=600)},
    )}),
)
res = proportion.two_sample_proportion_test(100000, 800, 100000, 600, metric_name="crash_rate")
print(run_minimal_diagnostics(ctx, {"crash_rate": res}, None).terminal_state)
# 实际输出: F_ROLLBACK_IMMEDIATELY  （崩溃率下降 25%，应为正向）
```

---

# 修复顺序建议

| 优先级 | 条目 | 理由 | 预估工作量 |
| :--- | :--- | :--- | :--- |
| 1 | P0-1 direction | 护栏判反，代价最高 | 0.5 天（含回归测试） |
| 2 | P0-2 alpha 单一真源 | 置信度 ≠ 95% 的所有请求都不可信 | 0.5 天 |
| 3 | P0-4 quantile 显式拒收 | 静默无结果，最坏失败类型 | 0.5 天（拒收）/ 3 天（实现） |
| 4 | P1-7 patch 路径 | 自定义指标补数必然走死 | 1 天 |
| 5 | P0-6 负方差报错 | 数据错误 → 假阴性结论 | 0.5 天 |
| 6 | P0-5 多臂校验 | 静默截断 | 0.5 天 |
| 7 | P1-8 数值防火墙重构 | 对外可信度叙事的核心 | 2 天 |
| 8 | P1-11 派生精度标注 | 同上 | 1 天 |
| 9 | P1-14 SRM 数据来源 | 诊断结论可解释性 | 1 天 |
| 10 | P2-15/16/17 CI 与依赖 | 防回归基础设施 | 0.5 天 |
| 11 | P1-9/10/12/13、P0-3、P2-18/19 | 口径与契约清理 | 2 天 |

> 前 6 条都属于"改完当天就能上回归测试"的确定性修复，建议作为一次独立的 `fix(m1): correctness` 提交，与本报告一起入库。
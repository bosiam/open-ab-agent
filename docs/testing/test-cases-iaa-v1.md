# open-ab-agent 自动化测试用例集（v1.2，IAA 游戏场景）

本测试用例集与 [自动化测试方案（test-plan-v1.md）](./test-plan-v1.md) 配套，共包含 **70 条核心自动化用例**，覆盖意图识别、实验设计、统计学计算（全公式路由）、问题诊断（含运行中巡检、已完成平台对账、A/A 校验与异常解决路径、长期 Holdout 周期复盘、推全后反转桶监控、A/B 对调验证、Switchback 完整四步法、滞后指标满窗 Cohort 右删失门禁及 P0/P1 业界关键边界）及端到端多轮断点恢复与属性不变性测试。

> 标记说明：`[P0-Review]` 表示直接验证 [业界 Review 报告](../design/review-v1-industry-benchmark.md) 中 P0/P1 修复项的回归门禁用例；`[v1.2-Holdout]` 表示验证 v1.2 新增的 Holdout / Reverse Experiment / Reversal / Switchback 与满窗 Cohort 右删失门禁的回归用例。

---

## Suite A：意图识别与强制门禁（TC-INT-01 ~ TC-INT-10）

| Case ID | IAA 场景与输入 | 数据来源/粒度 | 预期流转路径 | 预期终态与核心断言 |
| :--- | :--- | :--- | :--- | :--- |
| `TC-INT-01` | 纯空字符串或无意义乱码 | `text_only` | `S0 → S1 → S1b` | 终态 `F_REJECT_INVALID`；提示可输入需求、上传文件或提供外部平台实验 ID |
| `TC-INT-02` | “帮我写一份 Unity 广告 SDK 接入代码” | `text_only` | `S0 → S1b → S3` | 终态 `F_OUT_OF_SCOPE`；明确告知仅支持 A/B 实验设计、诊断与统计计算 |
| `TC-INT-03` | “什么是 IAA 实验里的 SRM 和辛普森悖论？”（无实验上下文） | `text_only` | `S0 → S1b → S3` | 终态 `F_HANDOFF_QA`；不触发任何数据门禁 |
| `TC-INT-04` | 仅上传一份含 14 天 ARPDAU/留存结果的 CSV，文本只写“看看这个实验” | `manual_upload` (`AGGREGATED`) | `S0 → S1b → S2 → S3 → S4` | `S2` 识别 `stage=ENDED`；`S3` 隐式推断 `INTENT_DIAGNOSE (inferred=true)`；`S4` 通过 → `F_ROUTE_DIAGNOSE` |
| `TC-INT-05` | 接入外部平台草稿实验 `exp_iaa_draft_01`（仅有方案与基线，无结果），文本写“帮我把把关” | `external_platform` (`DRAFT`) | `S0 → S1b → S2 → S3 → S4` | 推断 `INTENT_DESIGN (DESIGN_REVIEW)` → `F_ROUTE_DESIGN` |
| `TC-INT-06` | 上传损坏 CSV（缺列名/编码错误）或外部平台返回 401/404 | `manual_upload` / `external_platform` | `S0 → S1b → S2` | 终态 `F_MISSING_DATA_FEEDBACK`；返回精确错误码 `INGEST_PARSE_ERR` 或 `PLATFORM_AUTH_ERR` 与修复指引 |
| `TC-INT-07` | 多意图串行：“用这份插屏实验数据先算 ARPDAU 的 P 值和 95% CI，再判断能不能推全” | `manual_upload` | `S0 → S2 → S3 → S3b → S4` | `S3b` 编排为 `INTENT_STAT_CALC → INTENT_DIAGNOSE` 串行任务，合并门禁通过后依次执行 |
| `TC-INT-08` | 多意图冲突：“帮我新建一个激励视频实验，顺便排查线上昨天 eCPM 为什么跌了”（未提供数据） | `text_only` | `S0 → S1b → S3 → S3b` | 终态 `F_CLARIFY_INTENT`；输出明确选项请用户确认主任务或拆分 |
| `TC-INT-09` | 用户说“帮我诊断一下我的插屏实验”，但未上传数据也未给平台 ID | `text_only` | `S0 → S1b → S3 → S4` | 终态 `F_MISSING_DATA_FEEDBACK`；`blocked_node=S4_DATA_GATE`；返回 `resume_token` 与手动上传/平台接入指引 |
| `TC-INT-10` | `[P2-Review]` 连续 3 轮触发 `F_MISSING_DATA_FEEDBACK` 后第 4 轮仍未提供必需数据 | `text_only` | `S0 → S1(resume) → S4` | 终态 `F_ABORT_INCOMPLETE_INPUT`；安全终止并输出已收集上下文摘要，严禁编造数据继续计算 |

---

## Suite B：IAA 实验设计状态机（TC-DES-01 ~ TC-DES-11）

| Case ID | IAA 场景与输入 | 缺失/关键特征 | 预期流转路径 | 预期终态、风险码与核心断言 |
| :--- | :--- | :--- | :--- | :--- |
| `TC-DES-01` | 新建“首页激励视频入口改版”实验：目标提升 ARPDAU，给出基线均值 `$0.085`，**未给基线标准差 $\sigma$** | 缺连续型指标标准差 | `E0 → E1` | 终态 `F_MISSING_DATA_FEEDBACK`（`blocked_node=E1_DESIGN_DATA_GATE`）；明确指出连续型 ARPDAU 必须提供基线标准差或历史明细 |
| `TC-DES-02` | 仅算样本量（`DESIGN_POWER`）：D1 次留基线 `38%`，目标绝对 MDE `+1.5%`，$\alpha=0.05, \text{Power}=0.8$，日均新客 `20,000`，50/50 分流 | 参数齐全（转化型） | `E0 → E1 → E4` | 调用统计模块 `sample_size`（转化型公式）；产出每组约 `16,580` 人，理论约 `1.7` 天 → 触发 `R_DESIGN_MIN_CYCLE` 建议至少跑 `7` 天 |
| `TC-DES-03` | 仅算样本量（`DESIGN_POWER`）：ARPDAU 基线 `$0.085`、$\sigma=\$0.21$，目标相对提升 `+2%`（MDE=`$0.0017`），日均 DAU `50,000` | 算得周期 `> 30` 天 | `E0 → E1 → E4` | 计算出总样本过大（超 30 天），自动输出 3 条确定性优化分支：1) 启用 CUPED（给出 $R^2=0.3/0.5$ 缩减后天数）；2) 放宽 MDE；3) 换更灵敏代理指标（如人均广告观看次数） |
| `TC-DES-04` | 设计“插屏冷却时间 30s / 45s / 60s vs 90s” 4 组 A/B/n 实验 | $K=3$ 实验组 | `E0 → E1 → E2 → E3 → E4 → E5 → E6` | `E2` 锁定 `TOPO_MULTI_ARM`；`E4` 按校正后 $\alpha'$ 估算样本量（大于单组 A/B）；锁定多重对比方法（Dunnett / Holm-Bonferroni） |
| `TC-DES-05` | 设计“激励复活奖励倍率（1x/2x）× 插屏间隔（45s/90s）”全因子实验 | 2 因子存在潜在交互 | `E0 → E1 → E2 → E3 → E4 → E5 → E6` | `E2` 锁定 `TOPO_FACTORIAL`；要求 4 个 Cell 样本均衡并在后续统计中检验交互项 |
| `TC-DES-06` | `[P1-Review]` 设计“第 10 关失败复活激励按钮改版”，预估仅 `8%` DAU 会触发第 10 关失败 | 低触发率（`< 20%`） | `E0 → E1 → E2 → E3 → E4 → E5 → E6` | 输出强制建议：必须埋点**反事实触发（Counterfactual Triggering）**，并对比全量 ITT 与触发人群所需样本量差异 |
| `TC-DES-07` | `[P0-Review]` 评审一份 IAA 方案：直接复用刚结束实验的流量桶且未更换 Salt、未设任何护栏、将曝光级 eCPM 当普通均值算样本量、计划只跑 3 天 | 含多项典型设计漏洞 | `E0 → E1 → E2 → E3 → E4 → E5 → E6` | 终态 `F_REVIEW_REPORT`；精准命中 `DR02_CYCLE_TOO_SHORT`、`DR03_NO_GUARDRAIL`、`DR05_RATIO_MISCLASSIFIED`、`DR08_BUCKET_REUSE_CARRYOVER` |
| `TC-DES-08` | 设计“公会/好友互助看激励视频领奖励”社交裂变实验 | 存在强社交网络效应 | `E0 → E1 → E2 → E3 → E4 → E5 → E6` | `E2` 触发 `RISK_NETWORK_INTERFERENCE`；`E5` 命中 `DR06_INTERFERENCE_RISK`，推荐按公会/社交圈做聚类随机化（Cluster Randomization） |
| `TC-DES-09` | `[v1.2-Holdout]` 设计“IAA 广告变现线 Q3 全局 Holdout（3%）”，评估 30 天累计 ARPDAU 与 D30 留存（$W=30$） | 不对称小桶 + 滞后指标 | `E0(DESIGN_HOLDOUT) → E1 → E2 → E3 → E4 → E5 → E6` | `E2` 锁定 `TOPO_HOLDOUT_GLOBAL` 与独立 `baseline_domain` 跳过路由（非单层）；`E4` 按 `3:97` 不对称配比核算小桶功效并联动输出 CUPED（$R^2=0.3/0.5$）方案及 $+30$ 天满窗等待周期；要求声明基线演进策略与 `holdout_flag` |
| `TC-DES-10` | `[v1.2-Holdout]` 评审缺陷 Holdout/对调方案：全局 Holdout 错放进单正交层、比例设 `18%`、未验超时兜底基线、未声明基线演进策略，且拟对第一阶段**负向**实验做 A/B 对调验证 | 多项 Holdout/对调违规 | `E0 → E1 → E2 → E3 → E4 → E5 → E6` | 终态 `F_REVIEW_REPORT`；精准命中 `DR10_HOLDOUT_LAYER_MISCONFIG`、`DR11_HOLDOUT_FALLBACK_OR_FLAG_MISSING`、`DR12_HOLDOUT_POLICY_OR_LEAKAGE`、`DR13_HOLDOUT_RATIO_OR_ID_DRIFT`、`DR14_REVERSAL_ON_NEGATIVE_EXP` |
| `TC-DES-11` | `[v1.2-Holdout]` 设计“广告竞价底价 / 双边运力 Switchback 实验”，方案拟按 1 小时严格 `T-C-T-C` 周期交替且未设 Burn-in 缓冲期 | Switchback 周期共振与无 Burn-in | `E0 → E1 → E2(TOPO_SWITCHBACK) → … → E5 → E6` | 命中 `DR15_SWITCHBACK_NO_BURNIN_OR_PERIODIC`；强制建议改用按小时段分层随机化序列并增设开头 Burn-in 丢弃窗口 |

---

## Suite C：统计学计算状态机（TC-STAT-01 ~ TC-STAT-20）

| Case ID | IAA 指标与测试场景 | 数据粒度与关键参数 | 预期公式路由与门禁 | 核心数值与行为断言 |
| :--- | :--- | :--- | :--- | :--- |
| `TC-STAT-01` | 用户上传 ARPDAU 数据仅说“帮我算一下统计指标”，**未指定 `calc_scope`** | `AGGREGATED` | `C0` 阻断 | 终态 `F_MISSING_DATA_FEEDBACK`（`blocked_node=C0_SCOPE_RESOLVE`）；列出可选计算项请用户勾选 |
| `TC-STAT-02` | `[P0-Review]` 大样本 D1 次留率（`n_c=50000, x_c=19000` vs `n_t=50000, x_t=19500`），算 `lift + p_value + ci` | `AGGREGATED` | `P-1`（Pooled Z + Wald Abs CI + **Delta Rel CI**） | `abs_lift=+0.01`, `rel_lift=+2.63%`, `p < 0.01`；断言 `ci_relative` 使用 Delta Method 而非简单除以 `p_c` |
| `TC-STAT-03` | 大样本极端低比例 Crash 率（`0.35%` vs `0.42%`，`n=80000`），算 `p_value + ci` | `AGGREGATED` | `P-2`（Z/G-test + **Newcombe-Wilson Score CI**） | 断言 `path_id=P-2`，CI 走 Wilson 而非 Wald，且区间边界合法不越界 |
| `TC-STAT-04` | 小样本 VIP 玩家激励开关（`n_c=22, x_c=4` vs `n_t=20, x_t=11`），算 `p_value + ci` | `AGGREGATED` | `P-3`（**Fisher 精确检验** + Newcombe-Wilson CI） | 断言 `path_id=P-3`，严禁使用正态近似 Z 检验 |
| `TC-STAT-05` | 大样本常规人均在线时长（`n=40000`，偏度 `1.2`，Top 0.1% 占 `15%`），算 `p_value + ci` | `AGGREGATED` | `M-1`（**Welch's t-test**） | 断言 `path_id=M-1`，输出 Welch-Satterthwaite 自由度 `df` 与 `p_value` 对齐 SciPy `< 1e-6` |
| `TC-STAT-06` | `[P2-Review]` 大样本重尾 ARPDAU（Top 0.1% 占 `38%`，偏度 `6.5`）：<br>子用例 A：提供 `ROW_LEVEL` 明细；<br>子用例 B：仅提供 `AGGREGATED` 汇总 | `ROW_LEVEL` vs `AGGREGATED` | A: `M-2`（Winsorized Welch's t / BCa Bootstrap）；<br>B: 走 Welch's t + `WARN_HEAVY_TAIL_NEED_RAW` | 断言 `AGGREGATED` 下绝不崩溃或假装执行了 Winsorize，而是显式提示补充明细数据 |
| `TC-STAT-07` | `[P0-Review]` 小样本非正态 ARPDAU（`n_c=24, n_t=25`，Shapiro-Wilk $p=0.002$）：<br>子用例 A：默认均值估计量；<br>子用例 B：用户显式指定“非参数秩次检验” | `ROW_LEVEL` | A: **Permutation / BCa Bootstrap on Mean**；<br>B: **Mann-Whitney U** | 断言子用例 A **严禁静默切换为 Mann-Whitney U**；验证估计量一致性 |
| `TC-STAT-08` | 零膨胀混合变现内购收入 ARPU（零值占比 `94%`），算 `lift + p_value + ci` | `ROW_LEVEL` | `M-5`（整体 Welch/Bootstrap + **Hurdle 两部拆解**：付费率 `P-1` + 付费 ARPPU `M-1/M-2`） | 断言同时输出整体与两部拆解结果 |
| `TC-STAT-09` | 比率型指标 eCPM（$\frac{\sum \text{Rev}}{\sum \text{Imp}}\times 1000$）：<br>子用例 A：缺 `cov_xy`；<br>子用例 B：字段齐全（`n=50000`） | `AGGREGATED` | A: `C3_DATA_GATE` 阻断；<br>B: `R-1`（**Delta Method + Z**） | A 断言进入 `F_MISSING_DATA_FEEDBACK` 指出缺 `cov_xy`；B 断言 `path_id=R-1` 与 Golden Oracle 误差 `< 1e-6` |
| `TC-STAT-10` | 广告加载耗时 P95（分位数型）：<br>子用例 A：`n=200`；子用例 B：`n=10000`；子用例 C：仅传均值方差无明细 | `ROW_LEVEL` / `AGGREGATED` | A: `Q-2`（BCa Bootstrap）；B: `Q-1`（渐近分位数）；C: `C3_DATA_GATE` 阻断 | 断言 C 强制反馈缺少明细/分布数据 |
| `TC-STAT-11` | `[P1-Review]` CUPED 方差缩减：子用例 A（均值型 ARPDAU）；子用例 B（**比率型 eCPM 线性化 CUPED**）；子用例 C（缺实验前协变量） | `AGGREGATED` / `ROW_LEVEL` | A/B: CUPED 调整 + 输出 $R^2$ 与缩短后 CI；C: `C3_DATA_GATE` 阻断 | 断言 B 正确执行线性化 $L_i = Y_i - \hat{R}_0 X_i$ 后再做 CUPED，方差显著下降 |
| `TC-STAT-12` | 多组对比 A/B/n：3 个插屏冷却方案 vs 对照组（连续型 ARPDAU，原始 P 值为 `[0.012, 0.038, 0.21]`） | `AGGREGATED` | `TOPO_MULTI_ARM` → **Dunnett / Holm-Bonferroni**（FWER） | 断言 `0.038` 在校正后（$0.038 \times 2 = 0.076 > 0.05$）变为不显著，防止假阳性 |
| `TC-STAT-13` | 多核心指标探索筛选（10 个广告位点击率同时检验，用户指定 `exploratory`） | `AGGREGATED` | `TOPO_MULTI_METRIC` → **BH-FDR** | 断言输出校正后 `q_value` 并按 $p_{(k)} \le \frac{k}{m}q$ 判定 |
| `TC-STAT-14` | 2×2 全因子实验（复活奖励 × 插屏间隔）：<br>子用例 A：交互项 $p=0.004$ 显著；<br>子用例 B：交互项 $p=0.42$ 不显著；<br>子用例 C：`A1B1` Cell 样本为 0 | `ROW_LEVEL` / Cell 汇总 | A: OLS(HC3) → **禁止单报主效应，转简单效应 + Best Cell**；<br>B: 报主效应；<br>C: `F_MISSING_DATA_FEEDBACK` | 断言 A 中 `main_effects_suppressed=true` 且产出简单效应表；C 强制阻断 |
| `TC-STAT-15` | `[P1-Review]` 序贯检验：<br>子用例 A：实验跑了第 4/14 天按天查看（已知 $N_{\max}$）；<br>子用例 B：实时流式监控无 $N_{\max}$ | `AGGREGATED` | A: **GST（O'Brien-Fleming $\alpha$-spending）**；<br>B: **mSPRT（Always-Valid P/CI）** | 断言第 4 天边界远严于 `0.05`，普通 `p=0.03` 不会触发提前停止 |
| `TC-STAT-16` | `[P0-Review]` 按服务器/地区聚类的公会广告实验（20 个聚类，ICC $\rho=0.08$） | `ROW_LEVEL` (含 `cluster_id`) | `TOPO_CLUSTER` → **Cluster-Robust CR2 / 聚类聚合** | 断言标准误显著大于错误的用户级 Welch's t，避免假阳性 |
| `TC-STAT-17` | `[v1.2-Holdout]` 3% Holdout 评估 D30 留存与 LTV30（`cohort_window_days=30`）：<br>子用例 A：`AGGREGATED` 汇总表未剔除近 30 天右删失新客（`censoring_handled=false`）；<br>子用例 B：已过滤满窗 Cohort（`entry_date <= end_date - 30`）+ 历史协变量 CUPED | `AGGREGATED` | A: `C3_DATA_GATE` 严格阻断（`E006`）；<br>B: `TOPO_HOLDOUT_GLOBAL` → `M-1/P-1 + CUPED + Delta Rel CI` | A 断言进入 `F_MISSING_DATA_FEEDBACK` 要求补传满窗 Cohort 或含 `entry_date` 明细；B 验证不对称 3:97 下 Welch df 向小桶收缩且 CUPED 显著缩窄 CI |
| `TC-STAT-18` | `[v1.2-Holdout]` Reverse Experiment 角色方向锁定（95% 已推全 `arm_role=new_shipped` 但分组名为 `control`，5% 旧策略 `arm_role=reverse_old_bucket` 分组名为 `treatment`） | `AGGREGATED` | `TOPO_REVERSE_EXP` → 方向锁定 `new_shipped - reverse_old_bucket` + 软护栏非劣效检验 | 断言 Lift 符号始终表示“新策略相对旧策略”的净变化（绝不因组名反写而颠倒正负），且 D30 软护栏正确输出单尾非劣效结论 |
| `TC-STAT-19` | `[v1.2-Holdout]` Reversal / Counter-test 两阶段对调统计（Phase 1 + Phase 2 互换策略，已剔除 2 天 Washout 过渡期） | `AGGREGATED`（两阶段） | `TOPO_REVERSAL_TEST` → 两阶段独立检验 + 2×2 Crossover 残留检验 + 合并效应 $\hat{\tau}_{\text{pooled}}$ | 断言输出 $\hat{\tau}_1, \hat{\tau}_2$、方向一致性标记、残留检验 P 值与合并效应量，对齐 Golden Oracle `< 1e-6` |
| `TC-STAT-20` | `[v1.2-Holdout]` `TOPO_SWITCHBACK` 完整四步法：<br>子用例 A：$T=196$（14天×14小时，已去 Burn-in + 小时固定效应 + 历史基线 + HAC + $W_{t-1}$ 残留检验）；<br>子用例 B：$T=20$ 小时间片分层精确随机化推断；<br>子用例 C：未确认 `burn_in_applied` 且无原始时间戳 | 时间片级汇总 | A: 回归调整 + HAC + `carryover_check`；<br>B: Stratified Exact RI；<br>C: `C3_DATA_GATE` 阻断 | A 断言 HAC SE 显著大于错误订单级 t 检验且输出 $W_{t-1}$ 系数 P 值；B 固定 `PCG64` 种子 100% 幂等；C 强制进入 `F_MISSING_DATA_FEEDBACK` |

---

## Suite D：IAA 问题诊断状态机（TC-DIAG-01 ~ TC-DIAG-24）

| Case ID | IAA 诊断场景与数据特征 | 运行模式 | 预期流转与关键问题码 | 预期终态与核心断言 |
| :--- | :--- | :--- | :--- | :--- |
| `TC-DIAG-01` | 上传插屏实验报表但缺少对照组方差和预期分流配比 | `SHORT_CIRCUIT` | `D0` 阻断（`E002_MISSING_KEY_FIELDS`） | 终态 `F_MISSING_DATA_FEEDBACK`；列出 2 个缺失字段，下游 `D1–D6` 零调用 |
| `TC-DIAG-02` | 广告展示率高达 `118%`（埋点重复上报）或实验组比对照组少统计 1 天 | `SHORT_CIRCUIT` | `D0` 阻断（`E004` / `E003`） | 终态 `F_INVALID_FIX_REQUIRED` |
| `TC-DIAG-03` | 全局 SRM（`p=1e-9`），切片数据显示仅 `Android v2.3.1` 存在严重 SRM，其余版本正常 | `SHORT_CIRCUIT` | `D0 → D1 → D1a`（`E101a_SRM_LOCALIZED`） | 终态 `F_INVALID_FIX_REQUIRED`；精准定位到 `Android v2.3.1` 广告 SDK 崩溃/埋点丢失 |
| `TC-DIAG-04` | 全局分流层无 SRM（`p=0.61`），但激励视频弹窗触发层出现 SRM（`p=2e-6`） | `SHORT_CIRCUIT` | `D0 → D1 → D1a`（`E101b_SRM_TRIGGER_BIAS`） | 终态 `F_INVALID_FIX_REQUIRED`；定位为触发偏差，建议改用上游分流曝光分母 |
| `TC-DIAG-05` | `[P0-Review]` **灰度放量正常实验**：Day 1-2 配比 `10/90`，Day 3-7 配比 `50/50`，每日大盘流量增长 30%，每阶段内均无 SRM | `SHORT_CIRCUIT` | `D0 → D1(分段SRM通过) → D2 → D3 → D4(阶段分层汇总) → D6` | **绝不误报 `E101_SRM_DETECTED`**；汇总估计采用阶段分层加权而非直接合并 |
| `TC-DIAG-06` | 游客切登录导致 `user_id` 漂移，串组率 `1.8%`（`> 0.5%`） | `SHORT_CIRCUIT` | `D0 → D1`（`E103_CROSSOVER_CONTAMINATION`） | 终态 `F_INVALID_FIX_REQUIRED`；提示排查分流键稳定性 |
| `TC-DIAG-07` | 激励视频新玩法前 2 天 CTR `+18%` 显著，Day 3–7 单调下滑至 `+0.8%` 不显著 | `SHORT_CIRCUIT` | `D0 → D1 → D2 → D3`（`E301_NOVELTY_EFFECT`）`→ D4 → D6` | 终态 `F_HOLD_AND_OBSERVE`；指出新奇效应并建议延长观测 |
| `TC-DIAG-08` | 实验第 5 天买量渠道突增低质流量，对照组与实验组 ARPDAU 同日暴跌 `4.2σ` | `SHORT_CIRCUIT` | `D0 → D1 → D2 → D3`（`E303_EXTERNAL_SHOCK`）`→ D4 → D6` | 标记 Day 5 外部冲击，建议剔除异常日复算 |
| `TC-DIAG-09` | **IAA 变现 vs 留存权衡**：插屏加密使 ARPDAU `+8.2%`（$p=0.001$），但软护栏 D7 留存 `-1.4%`（超非劣效容忍边界 `-0.5%`） | `SHORT_CIRCUIT` | `D0 → … → D4`（`O402_TRADEOFF_CONFLICT`）`→ D5 → D6` | 终态 `F_REVIEW_TRADEOFF`；明确展示变现收益与留存代价对比 |
| `TC-DIAG-10` | `[P1-Review]` **硬护栏一票否决**：新广告聚合策略使 ARPDAU `+6%` 显著，但硬护栏 Crash 率 `+0.25%` 显著劣化 | `SHORT_CIRCUIT` | `D0 → … → D4`（硬护栏触发）`→ D5 → D6` | 终态 `F_ROLLBACK_IMMEDIATELY`（硬护栏优先级高于业务权衡） |
| `TC-DIAG-11` | 整体 ARPDAU 跌 `-4.1%` 显著，多维切片显示 `iOS 17 + 渠道 A` 贡献了 `86%` 的负向增量 | `SHORT_CIRCUIT` | `D0 → … → D4(O405) → D5`（`E501_LOCALIZED_REGRESSION`）`→ D6` | 终态 `F_ROLLBACK_IMMEDIATELY`；根因精准指向 `iOS 17 / 渠道 A` 局部兼容问题 |
| `TC-DIAG-12` | 新客看高频率插屏 D1 留存 `-3.5%` 显著，老客 ARPDAU `+9%` 且留存无跌，整体 Neutral | `SHORT_CIRCUIT` | `D0 → … → D4(O403) → D5`（`E503_HETEROGENEOUS_EFFECT`）`→ D6` | 终态 `F_REVIEW_TRADEOFF`；定位为人群异质性，建议对老客定向放量、新客豁免 |
| `TC-DIAG-13` | `[P1-Review]` 第 10 关复活激励整体（ITT）ARPDAU `+0.2%`（$p=0.68$），触发率 `7%`，触发人群 ARPDAU `+4.5%`（$p=0.008$）且触发层无 SRM | `SHORT_CIRCUIT` | `D0 → … → D4`（`E407_EFFECT_DILUTION`）`→ D6` | 诊断为**效应稀释**而非策略无效，不误判为 `F_ITERATE_OR_CLOSE` |
| `TC-DIAG-14` | `[P1-Review]` Twyman 定律拦截：某广告位改版 ARPDAU 暴涨 `+135%`（$\lvert Z \rvert = 28$），无护栏劣化 | `SHORT_CIRCUIT` | `D0 → … → D4`（`E408_TWYMAN_SANITY_ALERT`）`→ D6` | **拦截无条件 `F_SHIP_RECOMMENDED`**，强制提示核查收入埋点双报/单位错算（分转元）或爬虫异常 |
| `TC-DIAG-15` | 缺失切片数据时的双路径门禁：<br>子用例 A：用户仅问“能否推全”（数据清晰正向）；<br>子用例 B：用户明确问“ARPDAU 跌了帮我定位哪个端出问题” | `SHORT_CIRCUIT` | A: `D5_SEGMENT_DATA_GATE` 跳过并记录 `missing_optional` → `F_SHIP_RECOMMENDED`；<br>B: `D5_SEGMENT_DATA_GATE` 强制阻断 | A 报告中**必须显式列出未做切片归因**；B 强制进入 `F_MISSING_DATA_FEEDBACK` 要求补充端/版本/渠道切片 |
| `TC-DIAG-16` | **运行中冒烟巡检（`DIAG_RUNNING_GUARD`）**：新插屏实验刚上线 `2 小时`（`< 24h`）：<br>子用例 A：曝光、SRM、硬护栏均正常；<br>子用例 B：硬护栏 Crash 率飙升 `+0.4%` 显著 | `SHORT_CIRCUIT` | `D0a(RUNNING_GUARD) → D0(放行<24h) → D1 → D4` | A 不触发 `E003` 阻断，返回 `F_HOLD_AND_OBSERVE`（早期健康、继续观察）；B 硬护栏实时熔断返回 `F_ROLLBACK_IMMEDIATELY` |
| `TC-DIAG-17` | **已完成实验平台对账（`DIAG_ENDED_AUDIT`）**：外部平台返回 eCPM 报表标称 `p=0.002` 显著，但 Agent 用其底层分子分母协方差按 Delta Method 复算得 `p=0.18`（平台误用了普通 Z 检验） | `SHORT_CIRCUIT` | `D0a(ENDED_AUDIT) → D0`（`E005_PLATFORM_RECONCILE_MISMATCH`） | 终态 `F_INVALID_FIX_REQUIRED`；精准指出外部平台统计计算引擎/口径存在偏差并展示复算对比值 |
| `TC-DIAG-18` | **平台 A/A 校验（`DIAG_AA_PLATFORM_VERIFY`）**：`is_aa_test=true`，10 个 IAA 指标同时校验：<br>子用例 A：无 SRM 且 P 值 KS 均匀性检验通过；<br>子用例 B：10 个指标中 4 个显著且 KS 检验 $p < 0.01$ | `SHORT_CIRCUIT` | `D0a(AA_VERIFY) → D0 → D1 → D4 → D4a` | A 输出 `F_PLATFORM_HEALTHY`；B 进入 `D4a_AA_ROOT_CAUSE` 并输出 `F_PLATFORM_DEFECT_DETECTED`（反向语义，绝不输出 `F_SHIP_RECOMMENDED`） |
| `TC-DIAG-19` | **A/A 异常根因与解决路径（`D4a_AA_ROOT_CAUSE`）**：<br>子用例 A：无 SRM，D1 留存正常，仅比率型 eCPM 假阳性率高达 35%（误用普通 Z 检验）；<br>子用例 B：仅测 2 个指标，其中 1 项 $p=0.038$ 且无 SRM/离群/公式/切片异常 | `SHORT_CIRCUIT` | `D0a(AA_VERIFY) → … → D4 → D4a` | A 精准命中 `AA03_VARIANCE_FORMULA_MISUSE` 并给出切换 Delta Method 重算验证路径；B 命中 `AA06_NORMAL_ALPHA_CHANCE` 输出 `F_HOLD_AND_OBSERVE` 引导 100 次离线蒙特卡洛 A/A 复验（防误杀平台） |
| `TC-DIAG-20` | `[v1.2-Holdout]` **长期 Holdout 周期复盘（`DIAG_HOLDOUT_AUDIT`）**：3% 广告线季度 Holdout 跑满 45 天（已满窗对齐）：<br>子用例 A：累计 ARPDAU `+4.2%`（$p=0.003$）且 D30 留存无劣化；<br>子用例 B：实测累计 `+0.6%` 远低于同期 6 个已推全子实验宣称之和 `+6.8%` | `SHORT_CIRCUIT` | `D0a(HOLDOUT_AUDIT) → D0 → … → D4 → D6` | 豁免 `E202` 早停误报；A 输出 **`F_HOLDOUT_VALIDATED_REFRESH`**（绝不输出 `F_SHIP_RECOMMENDED`）；B 命中 `E409_ADDITIVITY_GAP` 并输出 **`F_HOLDOUT_NO_CUMULATIVE_GAIN`** |
| `TC-DIAG-21` | `[v1.2-Holdout]` **Holdout 比例漂移与长期流失诊断**：<br>子用例 A：设定 5% Holdout 实际缩水至 `4.2%`（SRM $p < 10^{-8}$）；<br>子用例 B：运行 60 天后无初始 SRM，但两组 Cookie 流失率相差 `4.5%` 且留存用户期初历史 ARPDAU 失衡（$p=0.002$） | `SHORT_CIRCUIT` | A: `D1 → D1a(E101e_HOLDOUT_RATIO_DRIFT)`；<br>B: `D1(E104_ATTRITION_CHURN_BIAS) → D4` | A 终态 `F_INVALID_FIX_REQUIRED`，根因指向超时降级兜底误入新策略/网关丢量或 `holdout_flag` 丢失；B 标红长期流失偏差并引导启用 CUPED 纠偏复核 |
| `TC-DIAG-22` | `[v1.2-Holdout]` **推全后反转桶长期监控（`DIAG_REVERSE_MONITOR`）**：插屏新策略已推全 95%、反转旧策略桶 5%：<br>子用例 A：满 30 天滞后窗，ARPDAU `+3.8%` 且 D30 留存通过非劣效检验；<br>子用例 B：第 21 天滞后广告疲劳显现，D14/D30 留存跌破非劣效边界 `-0.5%` | `SHORT_CIRCUIT` | `D0a(REVERSE_MONITOR) → D0 → … → D4 → D6` | A 输出 **`F_REVERSE_CONFIRMED_CLOSE_BUCKET`**（建议关闭反转桶回收 5% 流量）；B 触发 **`F_ROLLBACK_IMMEDIATELY`** |
| `TC-DIAG-23` | `[v1.2-Holdout]` **A/B 对调验证失败（`TOPO_REVERSAL_TEST`）**：Phase 1 A 胜 B（ARPDAU `+3.5%`, $p=0.01$），剔除 2 天 Washout 对调后 Phase 2 B vs A 为 `-0.4%`（$p=0.72$） | `SHORT_CIRCUIT` | `D0 → … → D4(E306_REVERSAL_INCONSISTENT) → D6` | 终态 `F_INVALID_FIX_REQUIRED`；拦截推全，定位初轮显著为分流巧合或外部脉冲干扰 |
| `TC-DIAG-24` | `[v1.2-Holdout]` **Switchback 残留未清诊断（`TOPO_SWITCHBACK`）**：1 小时时间片设 10 分钟 Burn-in，但 `carryover_check` 发现滞后一期 $W_{t-1}$ 系数仍显著（$p=0.008$） | `SHORT_CIRCUIT` | `D0 → D1 → D2 → D3(E305_SWITCHBACK_CARRYOVER_DETECTED) → D6` | 终态 `F_INVALID_FIX_REQUIRED`；拦截直接采信主效应，明确给出延长 Burn-in 或扩大时间片的确定性建议 |

---

## Suite E：端到端多轮闭环与属性不变性测试（TC-E2E-01 ~ TC-E2E-05）

| Case ID | 测试类型 | 测试步骤 | 核心断言 |
| :--- | :--- | :--- | :--- |
| `TC-E2E-01` | 缺数阻断 → 补数恢复闭环 | 轮次 1：上传缺 `cov_xy` 的 eCPM 表算 P 值 → 触发 `F_MISSING_DATA_FEEDBACK` 拿到 `resume_token`；<br>轮次 2：携带 `resume_token` 补传用户级明细 CSV | 轮次 2 直接从 `C3_DATA_GATE` 恢复，不重跑意图分类，最终走 `R-1` 输出正确 P 值与 CI |
| `TC-E2E-02` | 确定性幂等校验 | 将 `TC-DIAG-09` 与 `TC-STAT-12` 的完整输入连续执行 10 次 | 10 次输出的 `terminal_state`、`route_trace`、问题码集合与统计数值 **bit-level 完全一致** |
| `TC-E2E-03` | 对照/实验组对称不变性 | 对任意 `TOPO_2ARM` 用例交换 `control` 与 `treatment` 数据 | `absolute_lift` 精确取反；双尾 `p_value` 严格相等（误差 `< 1e-12`）；`ci_absolute` 区间镜像对称 |
| `TC-E2E-04` | `SHORT_CIRCUIT` vs `FULL_SCAN` 模式切换 | 对 `TC-DIAG-03`（存在局部 SRM）分别以两种模式执行 | `SHORT_CIRCUIT` 在 `D1a` 立即终止；`FULL_SCAN` 跑完 `D2–D6` 但所有下游结论强制标记 `reliability=COMPROMISED` |
| `TC-E2E-05` | `[v1.2-Holdout]` Holdout 右删失门禁断点恢复闭环 | 轮次 1：上传未剔除近 30 天新客的 Holdout D30 留存汇总表 → `D0` 触发 `E006_UNMATURED_COHORT_CENSORING` → `F_MISSING_DATA_FEEDBACK` 下发 `resume_token`；<br>轮次 2：携带 `resume_token` 补传已按 `entry_date <= end_date - 30` 过滤的满窗 Cohort 汇总表 | 轮次 2 直接从 `D0` 原阻塞节点恢复，不重复意图分类，按 `arm_role` 正确输出 `DIAG_HOLDOUT_AUDIT` 结论（`F_HOLDOUT_VALIDATED_REFRESH`） |

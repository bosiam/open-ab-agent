# open-ab-agent 项目协作与研发约定

1. **设计变更先同步测试（Design-Change → Test-First Sync）**
   - 凡修改 `docs/design/` 或 `docs/specs/` 中的节点拆分、状态流转、门禁条件、提示词契约或数据结构，**必须优先检查并当次同步更新 `docs/testing/` 测试用例与自动化测试**，严禁设计先改、测试规格滞后。
2. **Spec 先行与 Red-First TDD**
   - 改动系统行为前先对齐可执行 Spec（含负向/安全用例）；动代码前先写红灯测试并运行确认失败，再写最小实现跑绿。
3. **图表与沟通去编码化**
   - 所有状态机 Mermaid 图节点与边标签使用**纯中文业务名称**，工程编码仅保留在正文规格表最后一列供代码与测试断言使用；日常讨论统一使用中文名称。
4. **确定性核心边界**
   - `schemas/`、`stats/`、`core/` 严禁依赖 LLM SDK；数据门禁采用「先独立节点确定性派生（`normalize_and_derive`），再纯校验门禁（`evaluate_data_gate`）」，避免 `interrupt()` 重放重复计算；出口润色必须过数值一致性校验，失败即回退确定性模板。
5. **WSL2 原生环境**
   - 在 WSL2 原生 ext4 文件系统下使用独立虚拟环境（`UV_PROJECT_ENVIRONMENT=.venv-wsl`，已忽略入库）运行 `pytest` 与 SQLite。

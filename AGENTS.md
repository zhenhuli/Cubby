# AGENTS.md

本项目由 AI 辅助开发。开始任何任务前必须：

1. 阅读 `docs/design/01-AI开发治理.md` 与 `docs/adr/decisions.md` 中与任务相关的记录；
2. 阅读与任务相关的 `docs/design/02`–`docs/design/08` 章节及 `contracts/schema/` 对应 Schema；
3. 按 `docs/design/01` 的流程与硬约束执行：需求不明确先问清楚，收到明确动手指令后按
   “读契约与现状 → 简短计划 → 小步实现 → 自验 → 交付并自动 git commit”完成；
4. 验证入口：`python scripts/verify.py`（提交前全量必须通过）、
   `python scripts/verify.py --quick`（开发中快速检查）；
5. 规则只在 `docs/` 中维护，本文件不复述；冲突时按 `docs/design/01` 的优先级处理。

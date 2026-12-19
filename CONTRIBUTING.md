# 贡献指南（Contributing to Cubby）

中文 | [English](CONTRIBUTING.en.md)

感谢你愿意改进 Cubby。本文说明如何搭建开发环境、代码与测试要求，以及提交改动的方式。参与本项目即表示你同意遵守 [行为准则](CODE_OF_CONDUCT.md)，并同意你的贡献以 [MIT 许可证](LICENSE) 发布。

## 开始之前

- **语言**：项目以中文为主，Issue、PR 与评论用中文或英文都可以；文档默认中文。
- **先开 Issue 讨论的情况**：新增或替换依赖；修改 `contracts/schema/*.json` 或 `contracts/guides/*.md`；修改 MCP 工具、REST 端点或 CLI 参数；修改数据表结构或迁移；调整检索权重、模型或向量拼装；改变产品边界或新增部署形态。先开 Issue 对齐方案再动手，避免 PR 返工。
- **可以直接提 PR 的情况**：明确的 bug 修复、补测试、文档修正、不改行为的小范围重构。
- **安全漏洞**：不要公开开 Issue，按 [SECURITY.md](SECURITY.md) 私下报告。

## 开发环境

要求：Python 3.11+；Windows 或 macOS。

```text
git clone https://github.com/zhenhuli/Cubby.git
cd Cubby

# Windows PowerShell：初始化并进入开发终端
.\scripts\setup-dev.ps1
pwsh -NoExit -File .\scripts\dev-shell.ps1

# macOS / Linux
bash scripts/setup-dev.sh
. scripts/dev-shell.sh
```

进入开发终端（已激活 `.venv` 且 `CUBBY_ENV=dev`）后，首次需指定开发数据目录：

```text
cubby home set <开发数据目录>
```

开发环境与正式环境完全隔离：数据目录指针（`home-dev.json`）、配置与默认端口（`8865/8866`）互不影响，可同时运行；更细的说明（IDE 终端、direnv、双环境规则）见 [docs/install.md](docs/install.md) 第 3 节。项目结构与分层先看 [docs/architecture.md](docs/architecture.md)。

## 验证门禁

提交前必须让全量门禁通过（离线可跑，不下载模型）：

```text
python scripts/verify.py           # 全量：文档/契约/静态检查 + pytest + 覆盖率门槛
python scripts/verify.py --quick   # 开发中快速检查：文档/契约/静态检查
```

- 全量必须通过才能提交；`--quick` 只用于开发中的快速反馈。
- 门禁不可为了变绿而削弱：不得跳过测试、降低覆盖率门槛、改检查规则绕过（确需调整必须先开 Issue 讨论并写入决策记录）。
- 目前仓库没有针对 Pull Request 的 CI，PR 前请在本机跑全量 `verify.py`，并在 PR 描述里写明结果。

## 代码要求

完整规则见 [docs/design/01-AI开发治理.md](docs/design/01-AI开发治理.md) 第 3 节，要点：

- **单向分层**：`interfaces → services → storage / embedding / retrieval / auth`，禁止反向依赖；SQL 只出现在 `storage/`；校验只有一份实现（`validation/`），接口层不重复写校验。
- **规模**：单文件目标 ≤400 行，超过 600 行直接失败；单函数 ≤50 行、圈复杂度 ≤12、嵌套 ≤3 层。
- **类型与风格**：Python 3.11+；`mypy --strict cubby_library` 全通过；`ruff check` 与 `ruff format` 通过（行宽 120）；禁止裸 `except`、未使用导入 / 变量、吞异常。
- **错误**：业务错误统一抛 `CubbyError(code, message, hint, details)`，`code` 与设计文档 `docs/03` 第 5 节一致；接口层统一转错误对象，不返回堆栈，不静默 `pass`。
- **命名与注释**：标识符英文；注释与 docstring 用中文，解释“为什么 / 边界”。
- **配置与数据**：配置只在启动时校验一次、未知键报错；SQL 参数化；迁移只前进并在迁移前备份。
- **依赖**：保持精简，只允许 `scripts/verify.py` 中 `ALLOWED_RUNTIME_DEPS` / `ALLOWED_DEV_DEPS` 列出的依赖；新增依赖须先开 Issue 同意并写决策记录。
- **前端**：`cubby_library/static/index.html` 为单文件原生 HTML/CSS/JS，无框架、无 CDN、无外链脚本 / 字体；用户内容一律按纯文本渲染；不放宽 CSP。
- **跨平台**：路径用 `pathlib`，对象 key 用正斜杠；不写死盘符或大小写假设；外部子进程仅 Windows 传 `CREATE_NO_WINDOW`；Windows 与 macOS 都要能跑。

## 测试

- 目录：`tests/unit`（单元）、`tests/integration`（集成）、`tests/contract`（契约）、`tests/security`（安全）、`tests/journeys`（P0 用户旅程）、`tests/concurrency`、`tests/faults`。
- 新增或修改行为必须补对应测试；优先使用真实 SQLite 与临时目录，不过度 mock 核心业务逻辑。
- 自动化测试一律使用临时目录与合成数据、离线可跑、不下载模型（模型路用确定性假编码器）；**不得把真实数据、真实令牌、本机绝对路径带进测试、文档或提交**。
- 覆盖率门槛：整体分支覆盖率 ≥85%，`validation` / `storage` / `retrieval` / `embedding` / `auth` 五组各 ≥90%；默认不用 `pragma: no cover` 规避。
- 涉及界面或接口的改动，请在本地真实启动一次服务做冒烟（要点见 `docs/07` 第 1 节）。
- 测试分层、P0 旅程清单与性能基线见 [docs/design/07-工程质量与验收.md](docs/design/07-工程质量与验收.md)。

## 契约、文档与决策记录

- **单一真源**：字段与接口契约只改 `contracts/schema/*.json`；Agent 指南只改 `contracts/guides/*.md`；设计文档讲语义并引用章节，不复制 Schema。
- **同步文档**：接口、字段、配置或行为变化时，在同一提交内更新对应设计规格（`docs/03` / `04` / `05` 等）。
- **决策记录**：需要留档的设计取舍在 [docs/adr/decisions.md](docs/adr/decisions.md) 末尾追加，不得改写旧记录；格式为 `## D-NNN 标题`，下含 `- 日期`、`- 决策`、`- 原因`、`- 影响`，新记录必须接着当前最大编号续编；取代旧决策时在条目中注明。
- **文档地图与写作约定**：见 [docs/README.md](docs/README.md)。门禁会检查相对链接、索引、决策编号、占位与敏感信息。
- **更新日志**：用户可见的变化在 [CHANGELOG.md](CHANGELOG.md) 的 `[Unreleased]` 下按 Added / Changed / Fixed 记录；发布时再确定版本号与日期。

## 提交信息与 PR

- **提交信息**：推荐 Conventional Commits 前缀加中文描述，例如 `feat: MCP 新增 xxx 工具`、`fix: 并发检索时排序不稳定`、`docs: 补充安装说明`、`refactor: ...`、`test: ...`、`chore: ...`；破坏性变更在正文注明 `BREAKING CHANGE:`（或使用 `feat!:` / `fix!:`）。
- 一个 PR 聚焦一件事；不顺手重构无关代码，不提交临时或调试文件。
- 按 PR 模板填写：改动说明、关联 Issue、验证方式与结果、文档 / 契约同步情况、未做或已知问题。
- 维护者可能会请求修改；合并后的用户可见变化随下一个版本进入 CHANGELOG。

## 提交前自查

- [ ] 只改了任务相关文件，无临时 / 调试文件
- [ ] 行为改动有对应测试
- [ ] `python scripts/verify.py` 全量通过（在 PR 中写明）
- [ ] 接口 / 字段 / 行为变化已同步设计文档与契约，必要时追加决策记录
- [ ] 无真实令牌、真实库数据、本机绝对路径进入代码、测试、文档或提交
- [ ] 涉及界面或接口时已在本地真实启动冒烟
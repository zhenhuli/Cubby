# Cubby 文档地图

这里是 Cubby 的文档中心。按你的身份选一条阅读路径即可；设计规格按编号 `01`–`08` 组织在 `docs/design/`，决策记录在 `docs/adr/decisions.md`，其他文档里出现的「03 §5」即指 [03-资产模型与数据契约.md](design/03-资产模型与数据契约.md) 第 5 节。

## 我想……

### 安装、使用或部署 Cubby（用户 / 管理员）

1. [README.md](https://github.com/zhenhuli/Cubby/blob/main/README.md)（或 [English](https://github.com/zhenhuli/Cubby/blob/main/README.en.md)）：定位、特性、快速开始
2. [install.md](install.md)：安装、数据目录、模型拉取、启停、局域网开放、开发模式、备份恢复、排障
3. [04-接口与WebUI.md](design/04-接口与WebUI.md)：MCP 工具、REST、CLI、Web UI 页面
4. [02-产品定位与范围.md](design/02-产品定位与范围.md)：适用范围、边界与「不做什么」

### 参与开发（贡献者）

1. [CONTRIBUTING.md](https://github.com/zhenhuli/Cubby/blob/main/CONTRIBUTING.md)（[English](https://github.com/zhenhuli/Cubby/blob/main/CONTRIBUTING.en.md)）：开发环境、验证门禁、代码规范、提交与 PR 流程
2. [architecture.md](architecture.md)：一页看懂组件、请求流与模块边界
3. [01-AI开发治理.md](design/01-AI开发治理.md)：工程规范细则、门禁与文档治理（含维护者与 AI 协作者约定）
4. [07-工程质量与验收.md](design/07-工程质量与验收.md)：测试分层、覆盖率口径、性能基线与发布验收
5. 需要改哪块再看对应的设计规格（见下表）

### 了解设计细节或历史（维护者 / 深入贡献者）

| 编号 | 文档 | 内容 | 主要读者 |
| --- | --- | --- | --- |
| 01 | [01-AI开发治理.md](design/01-AI开发治理.md) | 规则优先级与硬约束、改动流程、代码干净标准、门禁、文档治理；含 AI 辅助开发约定 | 维护者、AI 协作者 |
| 02 | [02-产品定位与范围.md](design/02-产品定位与范围.md) | 定位、原则、目标用户与规模、场景、不做什么、词表规则、成功标准 | 所有人 |
| 03 | [03-资产模型与数据契约.md](design/03-资产模型与数据契约.md) | 资产模型、字段契约、数据目录与配置、SQLite 表结构、错误码、安全与写入流程 | 后端贡献者 |
| 04 | [04-接口与WebUI.md](design/04-接口与WebUI.md) | 端口与文件通道、14 个 MCP 工具、REST 端点、CLI、Web UI 页面规格 | 接口 / 前端贡献者 |
| 05 | [05-检索与向量.md](design/05-检索与向量.md) | 文本拼装、四路召回与融合重排、传图搜图、模型交付与降级、评测调优 | 检索贡献者 |
| 06 | [06-AI素材治理.md](design/06-AI素材治理.md) | 巡检流程、权限划分、审计、健康度与用量、词表角色 | 后端贡献者 |
| 07 | [07-工程质量与验收.md](design/07-工程质量与验收.md) | 测试分层与 P0 旅程、覆盖率口径、性能基线、缺陷分级与发布验收 | 贡献者、维护者 |
| 08 | [08-重构计划与文档规范.md](design/08-重构计划与文档规范.md) | 仓库目录结构、数据目录、安装/打包、重构阶段（历史计划）、AGENTS.md | 维护者 |

其他文档：

- [architecture.md](architecture.md)：架构概览（先读这个，再按需查 03 / 04 / 05）
- [install.md](install.md)：安装与运维详解
- [adr/decisions.md](adr/decisions.md)：决策记录（ADR 式流水，按时间顺序追加，含被后续取代的旧决策；**新贡献者不必通读**，想查某个「为什么」时再搜）
- [CHANGELOG.md](https://github.com/zhenhuli/Cubby/blob/main/CHANGELOG.md)：面向用户的版本变更日志
- [CONTRIBUTING.md](https://github.com/zhenhuli/Cubby/blob/main/CONTRIBUTING.md) / [CONTRIBUTING.en.md](https://github.com/zhenhuli/Cubby/blob/main/CONTRIBUTING.en.md)、[SECURITY.md](https://github.com/zhenhuli/Cubby/blob/main/SECURITY.md)、[CODE_OF_CONDUCT.md](https://github.com/zhenhuli/Cubby/blob/main/CODE_OF_CONDUCT.md)

## 文档约定

- **单一真源**：字段与接口 Schema 只认 `contracts/schema/*.json`，Agent 指南只认 `contracts/guides/*.md`；设计文档讲语义并引用章节，不复制 Schema。
- **编号规则**：`01`–`08` 是设计规格，标题带编号、随版本同步；非编号文档（`README.md`、`architecture.md`、`install.md`）是用户与贡献者文档，不加编号。
- **目录结构**：`docs/` 根放用户与贡献者文档（`README.md`、`architecture.md`、`install.md`），`docs/design/` 放设计规格 `01`–`08`，`docs/adr/decisions.md` 放决策记录。
- **变更同步**：设计规格变更时在同一提交内更新文档，并在 [adr/decisions.md](adr/decisions.md) 追加一条 `D-NNN` 记录（只追加、不改写旧记录、编号连续）。
- **更新日志**：用户可见的版本变化写进 [CHANGELOG.md](https://github.com/zhenhuli/Cubby/blob/main/CHANGELOG.md)（Keep a Changelog 格式）。
- **语言**：文档以中文为主，接受英文 Issue / PR；对外入口另有英文 README 与 CONTRIBUTING。
- **自动检查**：`python scripts/verify.py --quick` 校验文档索引、相对链接可达、决策编号连续，以及无 TODO / 占位、无本机路径与密钥泄漏。
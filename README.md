# Cubby

中文 | [English](README.en.md)

[![Version](https://img.shields.io/badge/version-0.3.0-blue.svg)](CHANGELOG.md)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS-lightgrey.svg)

**Cubby 是面向 Agent 的本机 / 局域网小型全能素材库。** 你把素材交给 Agent，Agent 通过 MCP 完成理解、整理、入库与检索；Cubby 本身不调用大模型、不做媒体处理，只专注四件事：**严格入库校验、字段化存储、向量计算、混合检索**。支持 Windows 与 macOS，适合通过 Agent 管理素材的个人与小团队。

## 核心特性

- **Agent 原生（MCP）**：内置 14 个 MCP 工具（`streamable-http`）。Agent 自己取契约（`get_contract`）、查重、申请上传、入库、检索（含传图搜图）与下载；字段不全被拒时按逐字段错误提示自我修正，不需要人手工填表，也不需要读源码。
- **严格入库校验**：`caption` / `description` / `tags` 必填并有长度限制；视频必传封面与时长/尺寸，音频 `voice` 必传逐字稿；信息不完整直接拒绝，避免“存进去却搜不到”。强制去重，同一内容只存一份。
- **四路混合检索**：标签 + SQLite FTS5 全文 + 中文文本语义（`bge-small-zh-v1.5`）+ 图像语义（Chinese-CLIP，支持以文搜图、以文搜视频封面），RRF 融合后重排；同时支持传图搜图（上传参考图或 Web UI 选择图片，按画面相似度找回图片与视频封面，查询图不入库；`match_mode` 可选默认同场景 `similar_scene` 或近似同款 `near_duplicate`）。文本检索内置自然语言切词、词表别名原词保留加法扩展与多视图文本向量融合，Agent 可显式传入 `query_variants`（同义改写补充召回，不改硬过滤）、`exclude_terms`（负向词排除）与 `exclude_asset_ids`（排除已看素材）；每条结果带命中原因，模型缺失或向量未就绪时自动降级并在 `notes` 说明。
- **局域网共享与权限**：只读 / 读写多令牌 + 内置「本机」主人令牌；读写令牌只能修改自己创建的素材；误删默认归档、可恢复，彻底删除仅主人可做且需二次确认；令牌页一键「复制 MCP 配置」发给同事或 Agent。
- **程序与数据分离**：不设默认数据目录，首次由用户指定；升级或重装程序自动沿用；正式环境与开发环境的数据目录、端口与配置完全隔离，可同时运行。
- **轻量、自持、可离线**：数据库与对象文件都在本地（SQLite + 对象目录）；单文件 Web UI，无 CDN、无外部字体/脚本、无遥测；仓库与发布包不内置模型，按需拉取或从本地目录复制。

## 工作方式

```text
Agent / CLI / 浏览器
   │  MCP（/mcp，Bearer 令牌）· Web UI 与 REST（/、/api/*，Cookie 会话）· 签名文件通道（8766）
   ▼
Cubby 主服务（8765）
   ├─ 严格校验 → SQLite（资产、FTS5、向量）+ 对象存储（data/objects）
   └─ 本地 ONNX 模型（models/，模型卡可切换）：默认 bge-small-zh-v1.5（文本）· Chinese-CLIP（图像）
```

## 快速开始

前置条件：Python 3.11+（Windows 安装时勾选 Add python.exe to PATH；macOS 可用 `brew install python`）。

> 面向 Agent：安装前先确认用户要使用正式环境还是开发环境，并询问该环境希望把 Cubby 数据保存在哪个目录（不要默认放 C 盘）；安装后在对应环境执行一次 `cubby home set <目录>` 保存。

1. 安装（推荐 pipx 独立环境，命令全局可用且不污染系统 Python）：

   ```text
   pipx install https://github.com/zhenhuli/Cubby/releases/download/v0.3.0/cubby_library-0.3.0-py3-none-any.whl
   ```

   没有 pipx 先安装：Windows 执行 `py -m pip install --user pipx`，macOS 执行 `brew install pipx`，然后 `pipx ensurepath` 并重开终端。网络慢时在安装命令末尾加 `--pip-args="-i https://pypi.tuna.tsinghua.edu.cn/simple"`。也可下载 Release 的 `Cubby-0.3.0.zip` 源码包安装（`pipx install <解压目录>`）。

2. 指定数据目录（必须且只需一次）：

   ```text
   cubby home set D:\CubbyData
   ```

   macOS 示例：`cubby home set ~/CubbyData`。请选空间充足的目录，不要把大量数据放在空间紧张的 C 盘。

3. 拉取检索模型（不拉也能用，会自动降级为标签 + 全文检索）：

   ```text
   cubby models pull
   ```

4. 启动桌面应用窗口：

   ```text
   cubby desktop
   ```

   Windows 上 `cubby desktop` 会自动转交 `pythonw` 无控制台运行并立即返回终端，不会保留黑色 `cubby.exe` 控制台窗；标准 `pip install` 还会生成等价 GUI 入口 `cubbyw`（pipx 安装直接用 `cubby desktop` 即可）。

5. 窗口自动以主人身份登录。进入「令牌管理」页，在「本机内置令牌」卡片点**复制 MCP 配置**发给本机的 Agent；需要给局域网同事使用时，先切到「局域网模式」，再新建只读/读写令牌并复制 MCP 配置（配置地址会自动使用局域网地址）。

升级用 `pipx install --force <新 wheel 的 URL 或路径>`，会自动沿用已保存的数据目录。更多细节（源码 zip / 源码安装、卸载、双环境隔离、`serve` 参数、配置优先级、模型镜像与离线复制、排障）见 [docs/install.md](docs/install.md)。

## 接入 Agent（MCP）

- **服务地址**：本机 `http://127.0.0.1:8765/mcp`；局域网 `http://<主机IP>:8765/mcp`（需以 `cubby serve --host 0.0.0.0` 启动，或配置 `server.host`）。
- **鉴权**：`/mcp` 只认 `Authorization: Bearer <令牌>`，不按来源 IP 免令牌。令牌页可一键复制 MCP 配置：本机内置令牌固定使用本机回环地址，局域网模式下的普通令牌自动使用局域网地址（含服务地址与 Bearer 令牌）；本机模式不创建普通令牌。
- **起步**：接入后先调用 `get_contract` 读取契约、指南与词表，再开始入库或检索。

等价的客户端配置片段（具体格式以你使用的 MCP 客户端为准）：

```json
{
  "mcpServers": {
    "cubby": {
      "url": "http://127.0.0.1:8765/mcp",
      "headers": {
        "Authorization": "Bearer <令牌>"
      }
    }
  }
}
```

14 个工具：`get_contract`、`library_health`、`find_duplicate`、`get_upload_url`、`create_asset`、`get_asset`、`update_asset`、`search_assets`、`search_by_image`、`archive_asset`、`restore_asset`、`delete_asset`、`get_download_url`、`update_vocabulary`。各工具权限、参数与副作用见 [docs/design/04-接口与WebUI.md](docs/design/04-接口与WebUI.md)。

## CLI 速查

| 命令 | 作用 |
| --- | --- |
| `cubby desktop` | 桌面应用模式：打开应用窗口并启动服务，关闭窗口即停止服务（Windows 自动转交 `pythonw` 无控制台运行） |
| `cubbyw` | 标准安装生成的 Windows GUI 入口：等价于 `cubby desktop`，不弹黑色控制台窗（pipx 下直接使用 `cubby desktop`） |
| `cubby serve` | 前台启动服务（`--host`、`--port`、`--file-port`、`--no-browser` 等） |
| `cubby home set <目录>` / `cubby home show [--json]` | 设置 / 查看当前环境的数据目录指针 |
| `cubby models pull [text\|image\|all\|<模型名>] [--from <目录>]` | 拉取或从本地目录复制检索模型（内置名或自定义模型名均可） |
| `cubby models list [--json]` | 查看内置与已安装模型（模态、架构、维度、是否可用，含 `multilingual-e5-small` / `bge-m3` 可选卡） |
| `cubby doctor` | 自检：Python、依赖、数据目录、端口、模型与向量运行时 |
| `cubby upload <文件> --caption ... --description ... --tags ...` | 人工上传并入库（自动查重、上传原文件与封面/代理、创建资产） |
| `cubby download <asset_id> [-o <路径>] [--variant original\|preview\|proxy]` | 下载原文件 / 预览 / 代理 |

远程调用 `upload` / `download` 时追加 `--server http://<主机>:8765 --token <令牌>`（显式指定 `--server` 时不需要本地已设置数据目录）。完整参数见 [docs/design/04-接口与WebUI.md](docs/design/04-接口与WebUI.md)。

## 适用规模与边界

- **适用规模**：单库 ≤ 50,000 条资产、局域网同时 10–20 人；超出建议使用商业素材库。
- **目标用户**：通过 Agent 入库和检索的独立创作者、1–10 人小团队、5–20 人共用一台常开电脑的小公司。

不做的事：

| 不做 | 说明 |
| --- | --- |
| 媒体生产处理 | 不剪辑、不转码、不抽帧、不生成缩略图与代理文件（封面与代理由调用方/CLI 上传） |
| 库侧 AI | 不调用大模型，不内置 OCR / ASR / 人脸识别；内容理解由 Agent 完成 |
| 公网与云 | 不做公网暴露、云同步、对象存储、分布式部署，仅本机 / 局域网 |
| 多账号体系 | 不做多账号 / RBAC / LDAP，只有本机主人 + 只读/读写令牌 |
| Web UI 上传 | 入库只经 MCP / CLI；Web UI 用于浏览、治理、健康度与令牌管理 |

## 架构与技术栈

- **分层**：接口层（MCP / REST / CLI）→ 应用服务层（资产、检索、鉴权、治理）→ 存储与模型层（SQLite、对象存储、向量、ONNX），单向依赖。
- **技术栈**：Python 3.11+、Starlette、Uvicorn、SQLite（FTS5 trigram）、ONNX Runtime；Web UI 为单文件原生 HTML / CSS / JS。
- **模型**：默认 `bge-small-zh-v1.5`（文本向量）与 `chinese-clip-vit-b16`（图像向量），不随仓库与发布包分发，存放在数据目录的 `models/` 下。模型规格由模型卡（`model.json`）数据化：可用内置可选卡（`multilingual-e5-small`、`bge-m3`），或把自己的 ONNX 模型与 `model.json` 放进 `models/<模型名>/` 后在 `config/cubby.json` 切换（不改代码，见 [docs/design/05-检索与向量.md](docs/design/05-检索与向量.md) §4）。
- **端口**：主服务 `8765`（MCP + REST + Web UI），文件通道 `8766`（限时签名上传 / 下载）；开发环境默认 `8865 / 8866`。
- **数据目录**：`data/`、`config/`、`logs/`、`models/`，由 `cubby home set` 指定，没有隐式默认位置。

设计细节见下方文档索引。

## 开发与贡献

```text
git clone https://github.com/zhenhuli/Cubby.git
.\scripts\setup-dev.ps1                     # macOS / Linux：bash scripts/setup-dev.sh
pwsh -NoExit -File .\scripts\dev-shell.ps1  # 进入开发终端；macOS / Linux：. scripts/dev-shell.sh
cubby home set <开发数据目录>                # 在开发终端中执行一次
python scripts/verify.py                    # 全量门禁；开发中可用 python scripts/verify.py --quick
```

开发环境与正式环境完全隔离：独立数据目录指针（`home-dev.json`）与默认端口 `8865/8866`，由开发终端脚本设置 `CUBBY_ENV=dev` 选择，不改动正式环境的数据与令牌。提交前请让 `python scripts/verify.py` 全量通过。开发流程、代码与测试要求、PR 规范见[贡献指南](CONTRIBUTING.md)（[English](CONTRIBUTING.en.md)），文档地图见 [docs/README.md](docs/README.md)，架构概览见 [docs/architecture.md](docs/architecture.md)；参与即表示同意遵守[行为准则](CODE_OF_CONDUCT.md)。欢迎提 Issue 和 PR，安全漏洞请按 [SECURITY.md](SECURITY.md) 私下报告。

## 评测与性能

- **检索评测**：`python scripts/eval_retrieval.py` 在真实模型 golden 集合上输出 Recall@10 与 MRR（首轮基线见 [docs/adr/decisions.md](docs/adr/decisions.md) D-046）。
- **性能基准**：`python scripts/bench.py --mode fake|real --assets 50000`。v0.1 时代历史参考基线（D-051）：Windows 热检索 p95 约 109 ms、混合并发检索 p95 约 1180 ms、RSS 约 276 MB；macOS 热检索 p95 约 48 ms、混合并发检索 p95 约 1480 ms、RSS 约 676 MB。**当前 Phase 3 + D-104 同机实测基线（D-105，Windows i5-12400F）**：硬目标 9/9 全达标、混合错误率 0，`fake` 热检索 p95 约 198–233 ms、混合检索 p95 约 1233–1553 ms、RSS 约 278–279 MB；`real` 热检索 p95 约 324–355 ms、RSS 约 624 MB（同机背靠背相对改造起点 `v0.2.0` 大样本热检索 p95 涨幅 +13.3%，内存变化 ≤0.8%，详见 D-105 与 `docs/design/07` §3）。
- 性能基准、真实模型评测与人工浏览器验收不进入 `verify.py`；指标目标与验收标准见 [docs/design/07-工程质量与验收.md](docs/design/07-工程质量与验收.md)。

## 文档索引

入口与贡献者文档：

| 文档 | 内容 |
| --- | --- |
| [docs/README.md](docs/README.md) | 文档地图：按身份选择阅读路径（用户 / 贡献者 / 设计细节） |
| [docs/architecture.md](docs/architecture.md) | 架构概览：组件、请求流、模块边界与关键设计取舍 |
| [docs/install.md](docs/install.md) | 安装与运维详解：pipx / 源码安装、升级卸载、双环境隔离、启停、模型拉取、备份恢复、评测脚本与排障 |
| [CONTRIBUTING.md](CONTRIBUTING.md) / [English](CONTRIBUTING.en.md) | 贡献指南：开发环境、验证门禁、代码与测试要求、提交与 PR 流程 |
| [SECURITY.md](SECURITY.md) | 安全策略与漏洞私下报告渠道 |
| [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) | 行为准则 |
| [CHANGELOG.md](CHANGELOG.md) | 版本变更日志（Keep a Changelog） |

设计规格与历史记录：

| 文档 | 内容 |
| --- | --- |
| [docs/design/01-AI开发治理.md](docs/design/01-AI开发治理.md) | 工程规范与 AI 辅助开发治理：硬约束、改动流程、代码干净标准、门禁、文档治理 |
| [docs/design/02-产品定位与范围.md](docs/design/02-产品定位与范围.md) | 产品定位、原则、目标用户与规模、核心场景、不做的事、词表规则、成功标准 |
| [docs/design/03-资产模型与数据契约.md](docs/design/03-资产模型与数据契约.md) | 统一资产模型、字段契约与严格校验、数据目录、配置、SQLite 表结构、错误码、安全 |
| [docs/design/04-接口与WebUI.md](docs/design/04-接口与WebUI.md) | 服务端口与文件通道、MCP 工具集（14 个）、REST 端点、CLI、Web UI 页面规格 |
| [docs/design/05-检索与向量.md](docs/design/05-检索与向量.md) | 文本拼装、四路召回与融合重排、传图搜图、模型交付与降级、评测调优 |
| [docs/design/06-AI素材治理.md](docs/design/06-AI素材治理.md) | 人驱动巡检、主机/令牌权限划分、审计与只读健康度/用量 |
| [docs/design/07-工程质量与验收.md](docs/design/07-工程质量与验收.md) | 测试分层与 P0 旅程、覆盖率与门禁、性能基线、缺陷分级与发布验收 |
| [docs/design/08-重构计划与文档规范.md](docs/design/08-重构计划与文档规范.md) | 仓库目录结构、数据目录、安装/启停/打包、重构阶段（历史计划）、AGENTS.md |
| [docs/adr/decisions.md](docs/adr/decisions.md) | 决策记录（ADR 式流水，只追加不改写） |

## 许可证

[MIT](LICENSE) © 2026 Cubby contributors
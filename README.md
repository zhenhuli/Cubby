# Cubby

> 状态：阶段 6 Windows 与 macOS 发布候选验收均通过（2026-12-18，含 Windows 清理环境 wheel 安装与打包修复、macOS 实机全流程验收），并新增轻量 Agent 安装套件、Agent 启停与模式切换，详见发布说明与决策记录。  
> 更新：2026-12-18

Cubby 是面向个人、小团队与小公司的本机 / 局域网小型全能素材库：以 Agent（MCP）为主要入口，库端专注严格入库校验、存储、向量计算与检索；程序与运行数据同目录（`CUBBY_HOME`），支持 Windows 与 macOS。

**适用上限**：单库 ≤5 万条资产、局域网同时 10–20 人；超出建议使用商业素材库。

## 安装与启动

### 1. 安装

- **交给 Agent 安装（推荐）**：取 `Cubby-<版本>-agent-kit.zip`（仓库根执行 `python scripts/build_agent_kit.py` 可在 `dist/` 生成），解压后让 Agent 按包内 `AGENT-INSTALL.md` 操作：
  - 先检测：`python install.py --check --json`（检查 Python 3.11+、wheel、安装目录与快捷方式目标；Python 版本不足时输出安装提示并以非 0 退出，Agent 据此先装 Python）；
  - 再安装：`python install.py --json [--pull-models] [--start]`（可加 `--index-url <镜像>`）。脚本在每用户安装根（Windows `%LOCALAPPDATA%\Cubby`，macOS `~/Library/Application Support/Cubby`）创建虚拟环境、用 pip 安装依赖（默认源失败自动回退清华镜像）、生成启动器并创建桌面与开始菜单 `Cubby` 快捷方式；`--pull-models` 拉取 ONNX 模型、`--start` 安装后启动；`--no-shortcuts` 不创建快捷方式。重复执行安全。
- 环境要求：Python 3.11+（Windows 安装时勾选 Add python.exe to PATH；macOS 可用 `brew install python` 或从 python.org 安装）。
- 手工安装（已有 Python 3.11+）：在仓库根执行 `pip install .`（网络慢时可使用 PyPI 国内镜像：`pip install -i https://pypi.tuna.tsinghua.edu.cn/simple .`）。
- 运行 `cubby doctor` 自检 Python、依赖、目录写权限、配置、端口与模型/向量运行时；缺模型或缺 `onnxruntime` 只显示 WARN 与补齐命令，不阻塞启动。
- 仓库与发布物不包含模型权重、虚拟环境与运行数据；首次运行自动创建 `data/ config/ logs/ models/`，不覆盖已有配置。

### 2. 启动与停止

- **Agent 控制启停（推荐）**：
  - `cubby start [--mode local|lan] [--port <n>] [--file-port <n>] [--timeout <秒>] [--json]`：后台（分离进程）启动桌面窗口服务并等待 `/health` 就绪；`--mode` 先写入配置再启动。已运行同模式只输出状态，指定不同模式则原地切换。
  - `cubby status [--json]` 查看运行状态、模式与访问地址；`cubby stop` 优雅停止服务并等待端口释放；`cubby restart [--mode local|lan]` 重启；`cubby mode local|lan` 运行中原地重启并切换模式（WebUI 窗口保持打开），未运行只写配置、下次启动生效。实例状态记录在 `<运行根>/data/instance.json`。
- 桌面应用模式（推荐给人）：安装套件创建的桌面/开始菜单 `Cubby` 快捷方式，或源码仓库的 `launchers/Cubby.vbs`（Windows）/ `launchers/Cubby.app`（macOS），等价命令行 `cubby desktop`。不出现控制台黑窗；启动后出现独立的 Cubby 应用窗口（本机 Edge/Chrome 应用窗口模式），**关闭窗口即停止服务**（窗口在=服务在），最小化到任务栏时服务继续运行；已有 Cubby 在本机运行时再次双击只提示不重复启动。
  - 窗口只在主人机本机弹出并固定访问 `http://127.0.0.1:8765/`（主人免登录）；服务是否对局域网开放由配置 `server.host`（或 `--host`、`cubby mode`、WebUI“服务设置”页）决定，设为 `0.0.0.0` 后局域网同事照旧通过 `http://<主机IP>:8765/`（令牌登录）与 `/mcp` 访问。
- 命令行：`cubby serve`（或 `python -m cubby_library serve`），前台运行，`Ctrl+C` 优雅停止；默认主服务 `8765`、文件通道 `8766`，参数 `--host/--port/--file-port/--home/--no-browser` 可覆盖配置，优先级 CLI > `CUBBY_*` 环境变量 > `config/cubby.json` > 默认值。启动后默认自动打开本机浏览器（`--no-browser` 可关闭）。
- 双击/命令行启动脚本（两平台各一套，适用于源码仓库）：
  - 本机模式：`launchers/start-local.cmd`（Windows）或 `launchers/start-local.command`（macOS），绑定 `127.0.0.1`，默认端口 `8765/8766`，本机主人免登录；
  - 局域网模式：`launchers/start-lan.cmd` / `launchers/start-lan.command`，绑定 `0.0.0.0`，启动时打印本机与局域网访问地址并自动打开本机浏览器；
  - 关闭脚本窗口或按 `Ctrl+C` 即停止；脚本会检查 Python 版本并给出中文安装/升级提示。
- 开发环境：`scripts/dev-env.cmd` / `scripts/dev-env.sh`，设置 `CUBBY_HOME=<repo>/dev-env`，使用端口 `8865/8866`。

### 3. 拉取模型

- `cubby models pull [text|image|all] [--from <本地模型目录>] [--home <运行根>]`。
- 默认在线从 huggingface / hf-mirror 拉取 `bge-small-zh-v1.5` 与 `chinese-clip-vit-b16`；离线可 `--from` 指定包含模型子目录的父目录或单个模型目录。模型先校验必需文件/JSON/ONNX 再原子替换，失败保留旧模型；启动服务不会自动联网下载模型。
- 缺少 `onnxruntime`/`numpy`/`tokenizers` 时服务仍可启动，向量状态为 `unavailable` 并自动降级为标签/全文检索；补齐后执行 `cubby models pull` 并在 Web UI 健康度页或 `POST /api/vector/reindex` 重算。

## Web UI

- 本机回环访问 `http://127.0.0.1:8765/` 自动为主人模式，免登录；局域网访问先显示登录页，输入主机在“令牌管理”页创建的访问令牌登录。
- 页面：素材库（搜索/过滤/排序/分页/网格列表/卡片）、素材详情（媒体预览、原文件与代理切换、字段展示、编辑校验错误逐字段展示、归档/恢复、归档后主机输入 `asset_id` 二次确认彻底删除）、健康度（总览/模型与向量/完整性/标签，主机可重算向量）、词表（仅主人，分组标签/别名/禁用词编辑）、审计与用量（仅主人，审计按动作与日期筛选）、令牌管理（仅主人，创建/改名/改权限/启停/重置/删除，一键复制 MCP 配置）、服务设置（仅主人，查看当前运行模式与本机/MCP/局域网地址并一键复制，切换仅本机/局域网模式并等待服务原地重启；不提供关闭服务按钮，关闭 WebUI 窗口即停止服务）。
- 权限可见性：只读令牌不显示写操作按钮；读写令牌仅可编辑归属为自身的资产；词表编辑、审计、用量、令牌管理、服务设置与重算向量仅主人可用（主机页面与后端双重校验）。
- 单文件页面无外部脚本/字体/CDN，响应头携带基于随机 nonce 的 CSP；令牌明文仅主机令牌页可见，不写日志。

## 接入 MCP 与 CLI

- 本机 MCP：`http://127.0.0.1:8765/mcp`（streamable-http，免令牌、自动主人权限）。
- 局域网 MCP：`http://<主机局域网IP>:8765/mcp`，请求头 `Authorization: Bearer <令牌>`；令牌可在 Web UI 令牌管理页“复制 MCP 配置”获得（含服务地址、`/mcp`、Bearer 令牌与提示文本）。
- 接入后先调用 `get_contract` / 阅读 `initialize` 的 `instructions` 与 `tools/list`（12 个工具说明及 `ingest`/`search`/`inspect` 指南）。
- CLI 入库与下载：
  - `cubby upload <文件> --caption "一句话标题" --description "描述（20–4000 字）" --tags 标签1,标签2 [--media-type image|video|audio --preview 封面.jpg --category clip|raw|bgm|voice|sfx --duration 秒 --width 像素 --height 像素 --proxy 代理.mp4 --json]`
  - `cubby download <asset_id> [-o 目标路径] [--variant original|preview|proxy] [--force]`
  - 远程调用追加 `--server http://<主机>:8765 --token <令牌>`。
- 当前已具备：配置加载、契约 Schema 与 `contracts/guides/`、SQLite 迁移与备份、对象存储、严格字段校验、多令牌与 Cookie 会话鉴权、8766 签名上传/下载文件通道、资产服务（入库/强制去重/修改/归档/恢复/彻底删除、FTS5 trigram 全文检索与四路向量检索）、本地 ONNX 模型拉取与校验、后台单线程向量 worker 与内存向量缓存、REST `/api/*`、MCP `/mcp`、单文件 Web UI、桌面应用模式（`cubby desktop` 与无黑窗启动器）、轻量 Agent 安装套件（`packaging/install.py`、`scripts/build_agent_kit.py`）、Agent 启停与模式切换（`cubby start/stop/status/restart/mode` 与回环服务控制 REST）、两平台启动脚本与开发环境脚本。

## 评测与性能基准

- 检索质量评测：`python scripts/eval_retrieval.py --models-from <models 目录> [--json]`（真实模型 golden 集合，输出 Recall@10 与 MRR；首次结果见 `docs/decisions.md` D-046）。
- 性能基准：`python scripts/bench.py [--mode fake|real] [--assets 50000] [--concurrency-seconds 60] [--models-from <models 目录>] [--json-out 结果.json]`。
  - `fake` 模式使用假编码器测服务开销；`real` 模式使用已拉取的真实 ONNX 模型做查询端到端评测（写入向量按确定性生成，避免 5 万条素材逐条编码耗时）。
  - 首轮基线、并发检索修复与发布候选复测记录见 `docs/decisions.md` D-047–D-049、D-051（Windows 与 macOS 发布候选 50,000 资产基准全部目标达标：Windows 热检索 p95 约 109 ms、混合并发检索 p95 约 1180 ms、RSS 约 276 MB；macOS 热检索 p95 约 48 ms、混合并发检索 p95 约 1480 ms、RSS 约 676 MB）。
- 自动门禁：`python scripts/verify.py`（全量）/ `python scripts/verify.py --quick`（开发中快速检查）；性能基准、真实模型评测与人工浏览器验收不进入 `verify.py`。

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [01-AI开发治理.md](docs/01-AI开发治理.md) | 全章定稿：规则优先级与硬约束、改动流程、代码干净标准、门禁与自查、文档治理 |
| [02-产品定位与范围.md](docs/02-产品定位与范围.md) | 产品定位与范围全章定稿（定位、原则、用户与规模、场景、边界、词表、成功标准） |
| [03-资产模型与数据契约.md](docs/03-资产模型与数据契约.md) | 全章定稿：统一资产模型、字段契约与严格校验、配置、SQLite 表结构、错误码、安全与写入流程 |
| [04-接口与WebUI.md](docs/04-接口与WebUI.md) | 全章定稿：服务端口与文件通道、MCP 工具集（12 个）、REST 端点、CLI、Web UI 页面规格 |
| [05-检索与向量.md](docs/05-检索与向量.md) | 全章定稿：分媒体文本拼装、四路召回与融合重排、模型交付与降级、评测调优 |
| [06-AI素材治理.md](docs/06-AI素材治理.md) | 全章定稿：人驱动巡检、主机/令牌权限划分、审计与只读健康度/用量 |
| [07-工程质量与验收.md](docs/07-工程质量与验收.md) | 全章定稿：测试分层与 P0 旅程、覆盖率与门禁、性能基线、缺陷分级与发布验收 |
| [08-重构计划与文档规范.md](docs/08-重构计划与文档规范.md) | 全章定稿：仓库目录结构、`CUBBY_HOME`、安装/启停/打包、重构阶段与回滚、`AGENTS.md` 落地 |
| [decisions.md](docs/decisions.md) | 决策记录（只追加不改写） |
| [release-notes-v0.1.0.md](docs/release-notes-v0.1.0.md) | v0.1.0 发布说明：版本交付物、Windows 与 macOS 验收结果及验收步骤 |

# Cubby

> 状态：阶段 6 Windows 与 macOS 发布候选验收均通过（2026-12-18，含 Windows 清理环境 wheel 安装与打包修复、macOS 实机全流程验收），详见发布说明。  
> 更新：2026-12-18

Cubby 是面向个人、小团队与小公司的本机 / 局域网小型全能素材库：以 Agent（MCP）为主要入口，库端专注严格入库校验、存储、向量计算与检索；支持 Windows 与 macOS。

**程序与数据分离**：Cubby 不设默认数据目录，也不会把数据写到程序目录、`site-packages` 或 C 盘默认位置。首次使用时必须由用户（或 Agent 先询问用户）明确指定数据目录并执行一次 `cubby home set <目录>` 保存；数据目录下包含 `data/`、`config/`、`logs/`、`models/`，升级或重装程序会自动沿用之前保存的目录。正式环境与开发环境各自保存独立的数据目录指针，互不影响，可同时运行。

**适用上限**：单库 ≤5 万条资产、局域网同时 10–20 人；超出建议使用商业素材库。

## 安装与使用

> 面向 Agent：安装前先确认用户要使用正式环境还是开发环境，并询问该环境希望把 Cubby 数据保存在哪个目录（不要默认放 C 盘）；安装后在对应环境执行一次 `cubby home set <目录>` 保存。正式环境与开发环境的目录指针、端口和配置互相独立，不要混用。

### 1. 正式使用（Release wheel，推荐 pipx 独立安装）

正式环境把 Cubby 安装到 pipx 管理的独立虚拟环境，`cubby` 命令全局可用，不会污染系统 Python，也便于升级和卸载。

1. 环境要求：Python 3.11+（Windows 安装时勾选 Add python.exe to PATH；macOS 可用 `brew install python` 或从 python.org 安装）。
2. 安装 pipx（已安装可跳过）：
   - Windows：`py -m pip install --user pipx`，然后执行 `py -m pipx ensurepath` 并重开终端。
   - macOS：`brew install pipx`，然后执行 `pipx ensurepath` 并重开终端。
3. 安装 Release 中的 wheel：

   ```text
   pipx install https://github.com/zhenhuli/Cubby/releases/download/v0.1.0/cubby_library-0.1.0-py3-none-any.whl
   ```

   也可以先下载 wheel 后执行 `pipx install <本地 wheel 路径>`。网络慢时可在命令末尾加 `--pip-args="-i https://pypi.tuna.tsinghua.edu.cn/simple"` 加速依赖安装。
   不建议使用全局 `python -m pip install <wheel>`；如需手动隔离，可自行创建独立 venv 并在其中 `python -m pip install <wheel 路径或 URL>`。

4. 首次设置正式环境数据目录（必须且只需一次）：

   ```text
   cubby home set D:\CubbyData
   ```

   macOS/Linux 示例：`cubby home set ~/CubbyData`。请使用用户指定的盘符与目录，不要把大量数据放在空间紧张的 C 盘。
   - `cubby home set <目录>` 会创建并校验 `data/ config/ logs/ models/` 可写，然后把目录路径持久保存到用户配置目录（仅保存路径字符串，不含业务数据）。
   - 正式环境与开发环境分别保存指针：Windows 为 `%APPDATA%\Cubby\home.json` / `home-dev.json`，macOS 为 `~/Library/Application Support/Cubby/home.json` / `home-dev.json`，Linux 为 `~/.config/cubby/home.json` / `home-dev.json`。未设置 `CUBBY_ENV` 时默认正式环境。
   - `cubby home show` 或 `cubby home show --json` 查看当前环境、生效目录、来源与配置文件位置。
   - 所有命令的 `--home <目录>` 只覆盖本次执行，不修改已保存的数据目录。
   - 升级时用 `pipx install --force <新 wheel 的 URL 或路径>` 覆盖安装新版本，会自动沿用之前保存的数据目录；如果数据目录被移动或删除，重新执行 `cubby home set <目录>` 即可。
   - Windows 若 `cubby` 不在 PATH，可重开终端或执行 `pipx ensurepath`；也可用等价的 `python -m cubby_library <命令>`。

5. 自检与拉取模型：

   - `cubby doctor`：检查 Python、依赖、数据目录可写性、配置、端口与模型/向量运行时；缺模型或缺 `onnxruntime` 只显示 WARN 与补齐命令，不阻塞启动。
   - `cubby models pull [text|image|all] [--from <本地模型目录>]`：在线从 huggingface / hf-mirror 拉取 `bge-small-zh-v1.5` 与 `chinese-clip-vit-b16`，或从本地目录复制；模型先校验必需文件/JSON/ONNX 再原子替换，失败保留旧模型；启动服务不会自动联网下载模型。
   - 缺少 `onnxruntime`/`numpy`/`tokenizers` 时服务仍可启动，向量状态为 `unavailable` 并自动降级为标签/全文检索；补齐后执行 `cubby models pull` 并在 Web UI 健康度页或 `POST /api/vector/reindex` 重算。

6. 启动与停止：

   - 桌面应用模式：`cubby desktop`。启动后出现独立的 Cubby 应用窗口（本机 Edge/Chrome 应用窗口模式），关闭窗口即停止服务和文件通道，最小化到任务栏时服务继续运行；已有一个 Cubby 在本机同端口运行时只提示不重复启动。正式环境窗口默认访问 `http://127.0.0.1:8765/`（主人免登录）；服务是否对局域网开放由配置 `server.host`（或 `--host`）决定，设为 `0.0.0.0` 后局域网同事通过 `http://<主机IP>:8765/`（令牌登录）与 `/mcp` 访问。
   - 命令行：`cubby serve`（或 `python -m cubby_library serve`），前台运行，`Ctrl+C` 优雅停止；默认端口按环境取值：正式环境主服务 `8765`、文件通道 `8766`，开发环境主服务 `8865`、文件通道 `8866`。参数 `--home/--host/--port/--file-port/--no-browser` 可覆盖配置，配置优先级 CLI > `CUBBY_*` 环境变量 > `config/cubby.json` > 当前环境默认值（`CUBBY_ENV` 只选择 `prod` 或 `dev`，不写入配置文件；数据目录只由 `--home` 或 `home set` 决定，不读取 `CUBBY_HOME`）。启动后默认在交互终端自动打开本机浏览器（`--no-browser` 可关闭）。

7. 也可以用 Release 源码 zip 正式安装：下载 `Cubby-0.1.0.zip`（完整源码快照，内容与仓库跟踪文件一致），解压后用 `pipx install <解压目录>`（或自行创建独立 venv 后在其根目录 `python -m pip install .`）安装；安装完成后源码目录可以删除，运行数据仍在 `cubby home set` 指定的正式环境数据目录。

### 2. 开发模式（完整源码 zip 或 git clone）

开发环境使用仓库内 `.venv` 以 editable 方式安装源码，并通过开发终端脚本同时激活 `.venv` 和设置 `CUBBY_ENV=dev`。普通终端里的 `cubby` 仍指向正式安装；进入开发终端后 `cubby` 指向仓库源码，两边可同时运行。

1. 获取源码：直接 `git clone https://github.com/zhenhuli/Cubby.git`，或下载 Release 的 `Cubby-0.1.0.zip`（与仓库一致，包含 `docs/`、`tests/`、`scripts/`，不含 `.git`、模型权重与运行数据）并解压。
2. 在源码根目录初始化开发环境：
   - Windows PowerShell：`.\scripts\setup-dev.ps1`
   - macOS/Linux：`bash scripts/setup-dev.sh`
   - 脚本会创建 `.venv` 并执行 `pip install -e ".[dev]"`，源码改动立即生效。
3. 进入开发终端（激活 `.venv` 并设置 `CUBBY_ENV=dev`）：
   - Windows cmd / Windows Terminal profile：在仓库根目录运行 `cmd /k scripts\dev-shell.cmd`。
   - Windows PowerShell：`pwsh -NoExit -File .\scripts\dev-shell.ps1`，或在当前 PowerShell 中执行 `. .\scripts\dev-shell.ps1`。
   - macOS/Linux：在仓库根目录执行 `. scripts/dev-shell.sh`。
   - IDE 集成终端：IDE 自动激活 `.venv` 只会切换解释器/`PATH`，还必须设置环境变量 `CUBBY_ENV=dev`；可在 IDE 终端环境配置中加入 `CUBBY_ENV=dev`，或直接在终端执行上面的 dev-shell 脚本。
   - 可选 direnv：在仓库根目录创建 `.envrc`，写入 `export CUBBY_ENV=dev` 和 `. .venv/bin/activate`，执行 `direnv allow` 后进入目录自动生效。
4. 在开发终端中首次设置开发环境数据目录（必须且只需一次）：`cubby home set <开发数据目录>`。开发环境指针独立保存为 `home-dev.json`，不会读取或修改正式环境的 `home.json`；开发环境默认端口 `8865/8866`，正式环境默认 `8765/8766`，两者可同时运行。两个环境的操作体验一致，没有绕过鉴权或校验的开发开关，区别只在代码来源、数据目录、端口与配置。
5. 开发自检：`python scripts/verify.py`（全量门禁）/ `python scripts/verify.py --quick`（快速检查）。

开发环境也支持用 `CUBBY_ENV=dev` 配合 `python -m cubby_library <命令>` 验证；如需临时指定其他数据目录，可加 `--home <目录>`（只覆盖本次，不修改已保存指针）。

## Web UI

> 以下地址以正式环境默认端口为例；开发环境默认主服务端口为 `8865`（文件通道 `8866`）。

- 本机回环访问 `http://127.0.0.1:8765/` 自动为主人模式，免登录；局域网访问先显示登录页，输入主机在“令牌管理”页创建的访问令牌登录。
- 页面：素材库（搜索/过滤/排序/分页/网格列表/卡片）、素材详情（媒体预览、原文件与代理切换、字段展示、编辑校验错误逐字段展示、归档/恢复、归档后主机输入 `asset_id` 二次确认彻底删除）、健康度（总览/模型与向量/完整性/标签，主机可重算向量）、词表（仅主人，分组标签/别名/禁用词编辑）、审计与用量（仅主人，审计按动作与日期筛选）、令牌管理（仅主人，创建/改名/改权限/启停/重置/删除，一键复制 MCP 配置）。
- 权限可见性：只读令牌不显示写操作按钮；读写令牌仅可编辑归属为自身的资产；词表编辑、审计、用量、令牌管理与重算向量仅主人可用（主机页面与后端双重校验）。
- 单文件页面无外部脚本/字体/CDN，响应头携带基于随机 nonce 的 CSP；令牌明文仅主机令牌页可见，不写日志。

## 接入 MCP 与 CLI

> 以下地址以正式环境默认端口为例；开发环境默认端口为 `8865`。

- 本机 MCP：`http://127.0.0.1:8765/mcp`（streamable-http，免令牌、自动主人权限）。
- 局域网 MCP：`http://<主机局域网IP>:8765/mcp`，请求头 `Authorization: Bearer <令牌>`；令牌可在 Web UI 令牌管理页“复制 MCP 配置”获得（含服务地址、`/mcp`、Bearer 令牌与提示文本）。
- 接入后先调用 `get_contract` / 阅读 `initialize` 的 `instructions` 与 `tools/list`（13 个工具说明及 `ingest`/`search`/`inspect`/`vocabulary` 指南）。
- 主机词表维护：由本机 Agent 走回环 MCP 完成——先 `get_contract(section="vocabulary")` 读取当前词表，修改后调用 `update_vocabulary` 整体写回（仅主机主人可调用，版本自动递增并写审计；详见 `vocabulary` 指南）；Web UI 词表页保留供查看与少量手工调整。
- CLI 入库与下载：
  - `cubby upload <文件> --caption "一句话标题" --description "描述（20–4000 字）" --tags 标签1,标签2 [--media-type image|video|audio --preview 封面.jpg --category clip|raw|bgm|voice|sfx --duration 秒 --width 像素 --height 像素 --proxy 代理.mp4 --json]`
  - `cubby download <asset_id> [-o 目标路径] [--variant original|preview|proxy] [--force]`
  - 远程调用追加 `--server http://<主机>:8765 --token <令牌>`（显式指定 `--server` 时不需要本地已设置数据目录）。
- 当前已具备：配置加载（`CUBBY_ENV=prod|dev` 环境默认值与独立数据目录指针）、契约 Schema 与 `contracts/guides/`、SQLite 迁移与备份、对象存储、严格字段校验、多令牌与 Cookie 会话鉴权、8766 签名上传/下载文件通道、资产服务（入库/强制去重/修改/归档/恢复/彻底删除、FTS5 trigram 全文检索与四路向量检索）、本地 ONNX 模型拉取与校验、后台单线程向量 worker 与内存向量缓存、REST `/api/*`、MCP `/mcp`、单文件 Web UI、桌面应用模式（`cubby desktop`）、`.venv` 开发环境与开发终端脚本、Release 自动构建 wheel 与源码 zip 的 CI。

## 评测与性能基准

- 检索质量评测：`python scripts/eval_retrieval.py [--models-from <models 目录>] [--json]`（真实模型 golden 集合，输出 Recall@10 与 MRR；模型目录默认优先 `CUBBY_EVAL_MODELS_DIR`，否则取当前环境数据目录下 `models/`，无法解析时必须显式传 `--models-from`；首次结果见 `docs/decisions.md` D-046）。
- 性能基准：`python scripts/bench.py [--mode fake|real] [--assets 50000] [--concurrency-seconds 60] [--models-from <models 目录>] [--json-out 结果.json]`（`real` 模式模型目录解析规则同上）。
  - `fake` 模式使用假编码器测服务开销；`real` 模式使用已拉取的真实 ONNX 模型做查询端到端评测（写入向量按确定性生成，避免 5 万条素材逐条编码耗时）。
  - 首轮基线、并发检索修复与发布候选复测记录见 `docs/decisions.md` D-047–D-049、D-051（Windows 与 macOS 发布候选 50,000 资产基准全部目标达标：Windows 热检索 p95 约 109 ms、混合并发检索 p95 约 1180 ms、RSS 约 276 MB；macOS 热检索 p95 约 48 ms、混合并发检索 p95 约 1480 ms、RSS 约 676 MB）。
- 自动门禁：`python scripts/verify.py`（全量）/ `python scripts/verify.py --quick`（开发中快速检查）；性能基准、真实模型评测与人工浏览器验收不进入 `verify.py`。

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [01-AI开发治理.md](docs/01-AI开发治理.md) | 全章定稿：规则优先级与硬约束、改动流程、代码干净标准、门禁与自查、文档治理 |
| [02-产品定位与范围.md](docs/02-产品定位与范围.md) | 产品定位与范围全章定稿（定位、原则、用户与规模、场景、边界、词表、成功标准） |
| [03-资产模型与数据契约.md](docs/03-资产模型与数据契约.md) | 全章定稿：统一资产模型、字段契约与严格校验、数据目录、配置、SQLite 表结构、错误码、安全与写入流程 |
| [04-接口与WebUI.md](docs/04-接口与WebUI.md) | 全章定稿：服务端口与文件通道、MCP 工具集（13 个）、REST 端点、CLI、Web UI 页面规格 |
| [05-检索与向量.md](docs/05-检索与向量.md) | 全章定稿：分媒体文本拼装、四路召回与融合重排、模型交付与降级、评测调优 |
| [06-AI素材治理.md](docs/06-AI素材治理.md) | 全章定稿：人驱动巡检、主机/令牌权限划分、审计与只读健康度/用量 |
| [07-工程质量与验收.md](docs/07-工程质量与验收.md) | 全章定稿：测试分层与 P0 旅程、覆盖率与门禁、性能基线、缺陷分级与发布验收 |
| [08-重构计划与文档规范.md](docs/08-重构计划与文档规范.md) | 全章定稿：仓库目录结构、数据目录、安装/启停/打包、重构阶段与回滚、`AGENTS.md` 落地 |
| [decisions.md](docs/decisions.md) | 决策记录（只追加不改写） |
| [release-notes-v0.1.0.md](docs/release-notes-v0.1.0.md) | v0.1.0 发布说明：版本交付物、Windows 与 macOS 验收结果及验收步骤 |
# Cubby 安装与运维

> 适用版本：v0.3.0。本文是 [README](https://github.com/zhenhuli/Cubby/blob/main/README.md)「快速开始」的展开版：正式安装、数据目录、模型拉取、启停、局域网开放、开发模式、排障与评测脚本。设计规则见 `docs/01`–`08`。

## 1. 环境要求

- 操作系统：Windows 或 macOS。
- Python 3.11+（Windows 安装时勾选 Add python.exe to PATH；macOS 可用 `brew install python` 或从 python.org 安装）。
- 桌面应用模式使用本机 Edge 或 Chrome 的应用窗口显示界面。
- 向量运行时依赖：`onnxruntime`、`numpy`、`tokenizers` 随 wheel 依赖安装；当前 Python 版本缺少对应 `onnxruntime` wheel 时服务仍可启动，向量状态为 `unavailable` 并自动降级为标签 / 全文检索。
- 磁盘：数据目录（`data/`、`models/` 等）需要足够空间，不要放在空间紧张的 C 盘；模型由 `cubby models pull` 单独拉取，不随仓库与发布包分发。

## 2. 正式环境安装

正式环境把 Cubby 安装到 pipx 管理的独立虚拟环境，`cubby` 命令全局可用，不污染系统 Python，也便于升级和卸载。

### 2.1 pipx 安装 wheel（推荐）

1. 安装 pipx（已安装可跳过）：
   - Windows：`py -m pip install --user pipx`，然后执行 `py -m pipx ensurepath` 并重开终端。
   - macOS：`brew install pipx`，然后执行 `pipx ensurepath` 并重开终端。
2. 安装 Release 中的 wheel：

   ```text
   pipx install https://github.com/zhenhuli/Cubby/releases/download/v0.3.0/cubby_library-0.3.0-py3-none-any.whl
   ```

   也可以先下载 wheel 后执行 `pipx install <本地 wheel 路径>`。网络慢时在命令末尾加 `--pip-args="-i https://pypi.tuna.tsinghua.edu.cn/simple"` 加速依赖安装。
   不建议使用全局 `python -m pip install <wheel>`；如需手动隔离，可自行创建独立 venv 并在其中 `python -m pip install <wheel 路径或 URL>`。
3. 也可以用 Release 源码 zip 正式安装：下载 `Cubby-0.3.0.zip`（完整源码快照，内容与仓库跟踪文件一致），解压后用 `pipx install <解压目录>`（或自行创建独立 venv 后在其根目录 `python -m pip install .`）安装；安装完成后源码目录可以删除，运行数据仍在 `cubby home set` 指定的正式环境数据目录。
4. 升级：`pipx install --force <新 wheel 的 URL 或路径>` 覆盖安装新版本，会自动沿用之前保存的数据目录。从 v0.2.0（数据库 Schema v5）等旧版升级到 v0.3.0 后首次启动会自动备份数据库并迁移到 **Schema v7**（新增 `asset_embeddings.view` 多视图列），随后在后台异步补齐多视图向量；补齐期间多视图未就绪的资产仍正常走主视图检索并在 `notes` 提示。若通过非 pipx 的独立环境安装（如 `C://Program Files\Python312` 下的 pip 安装），停服后用对应环境的 `python.exe -m pip install --upgrade <新 wheel>` 覆盖即可。注意 v0.3.0 起传图搜图默认模式改为同场景 `similar_scene`（0.83 门槛），需要找近似克隆原图请显式传 `match_mode="near_duplicate"`。
5. 卸载：`pipx uninstall cubby-library`。卸载不会删除数据目录与已保存的目录指针（`home.json`），需要时手动删除。

> Windows 若 `cubby` 不在 PATH，可重开终端或执行 `pipx ensurepath`；也可用等价的 `python -m cubby_library <命令>`。

### 2.2 设置数据目录（必须且只需一次）

Cubby 不设默认数据目录，也不会把数据写到程序目录、`site-packages` 或 C 盘默认位置。首次使用时必须由用户（或 Agent 先询问用户）明确指定数据目录并执行一次 `cubby home set <目录>` 保存：

```text
cubby home set D:\CubbyData
```

macOS 示例：`cubby home set ~/CubbyData`。

- `cubby home set <目录>` 会创建并校验 `data/`、`config/`、`logs/`、`models/` 可写，然后把目录路径持久保存到用户配置目录（仅保存路径字符串，不含业务数据）。
- 正式环境与开发环境分别保存指针：

  | 环境 | Windows | macOS | Linux |
  | --- | --- | --- | --- |
  | 正式（`prod`，默认） | `%APPDATA%\Cubby\home.json` | `~/Library/Application Support/Cubby/home.json` | `~/.config/cubby/home.json` |
  | 开发（`CUBBY_ENV=dev`） | `%APPDATA%\Cubby\home-dev.json` | `~/Library/Application Support/Cubby/home-dev.json` | `~/.config/cubby/home-dev.json` |

- `cubby home show` 或 `cubby home show --json` 查看当前环境、生效目录、来源与配置文件位置。
- 所有命令的 `--home <目录>` 只覆盖本次执行，不修改已保存的数据目录。
- 数据目录被移动或删除时，重新执行 `cubby home set <目录>` 即可；指针损坏或不可写时会明确报错，不会自动回退到其他位置。

### 2.3 自检与拉取模型

- `cubby doctor`：检查 Python、依赖、数据目录可写性、配置、端口与模型 / 向量运行时；缺模型或缺 `onnxruntime` 只显示 WARN 与补齐命令，不阻塞启动。
- `cubby models pull [text|image|all|<模型名>] [--from <本地模型目录>] [--home <数据目录>]`：`text` / `image` / `all` 按当前配置的模型名拉取（默认 `bge-small-zh-v1.5` 与 `chinese-clip-vit-b16`），也可直接传内置或自定义模型名（如 `multilingual-e5-small`、`bge-m3`）；在线从模型卡声明的下载源（huggingface / hf-mirror）拉取，或 `--from` 从本地目录复制。模型先落临时目录、按模型卡校验必需文件 / JSON / ONNX 可加载后再原子替换，失败保留旧模型；启动服务不会自动联网下载模型。
- `cubby models list [--json]`：查看内置模型（含可选的多语言模型）与已安装的自定义模型，以及各自是否已安装、是否为当前配置使用。
- 自定义模型（方案 B 轻量可插拔）：在 `models/<模型名>/` 放入 `model.json` 模型卡与模型文件，再把 `config/cubby.json` 的 `vector.text_model` 或 `vector.image_model` 改为该模型名并重启；字段与示例见 `docs/05` §4。只支持内置的 `bert-mean`（文本）与 `clip`（图像）编码器族，不加载第三方 Python 插件。
- 模型按 manifest 顺序尝试多个下载源，每个源有限重试、失败换下一个；全部失败时返回各源原因与 `--from` / 网络检查提示。Agent 不要在同一个失败地址上无限重试。
- 缺少 `onnxruntime` / `numpy` / `tokenizers` 时服务仍可启动，向量状态为 `unavailable` 并自动降级为标签 / 全文检索；补齐后执行 `cubby models pull`，并调用 `POST /api/vector/reindex` 重算向量（Web UI 不提供技术详情与重算入口）。

### 2.4 启动与停止

- **桌面应用模式**：`cubby desktop`。启动后出现独立的 Cubby 应用窗口（本机 Edge/Chrome 应用窗口模式），关闭窗口即停止服务和文件通道，最小化到任务栏时服务继续运行；已有一个 Cubby 在本机同端口运行时只提示不重复启动。
  - **Windows 无黑窗启动**：`cubby desktop` 在 Windows 上会自动转交同环境的 `pythonw -m cubby_library desktop` 无控制台运行并立即返回终端，不会保留黑色 `cubby.exe` 控制台窗；标准 `pip install` 还会生成 GUI 入口 `cubbyw`（等价入口），但 pipx 目前只暴露 console script，因此在 pipx 安装下直接用 `cubby desktop` 即可（也可运行 pipx 虚拟环境 `Scripts\cubbyw.exe`）。在桌面快捷方式、计划任务与自动化脚本中，使用 `Start-Process -WindowStyle Hidden` 或 `CREATE_NO_WINDOW` 启动，不要直接持有 `cubby.exe` 控制台进程。
  - 窗口固定访问 `http://127.0.0.1:8765/#host-token=<主人令牌>`，启动时用 URL fragment 中的主人令牌换取会话 Cookie 自动登录主人身份并清除地址栏 hash（fragment 不进入请求日志与 Referer）。
  - 手动在普通浏览器打开 `http://127.0.0.1:8765/` 未登录会显示登录页，可粘贴已保存的普通令牌；需要本机管理身份时请使用 `cubby desktop`、`cubbyw` 或 `cubby serve` 自动打开的窗口。
  - 是否对局域网开放由配置 `server.host`（或 `--host`）决定，设为 `0.0.0.0` 后局域网同事通过 `http://<主机IP>:8765/`（令牌登录）与 `/mcp`（Bearer 令牌）访问。
  - 参数：`--home`、`--host`、`--port`、`--file-port`；沿用配置与优先级；无可用浏览器时中文报错。
- **命令行模式**：`cubby serve`（或 `python -m cubby_library serve`），前台运行，`Ctrl+C` 优雅停止。
  - 默认端口按环境取值：正式环境主服务 `8765`、文件通道 `8766`；开发环境主服务 `8865`、文件通道 `8866`。
  - 参数 `--home/--host/--port/--file-port/--no-browser` 可覆盖配置；配置优先级 CLI > `CUBBY_*` 环境变量 > `config/cubby.json` > 当前环境默认值。
  - `CUBBY_ENV` 只选择 `prod` 或 `dev`（未设置默认 `prod`），不写入配置文件；数据目录只由 `--home` 或 `home set` 决定，不读取 `CUBBY_HOME`。
  - 启动后默认在交互终端自动打开本机浏览器（同样带 `#host-token=` 自动登录，`--no-browser` 可关闭）。
- **局域网开放**：`cubby serve --host 0.0.0.0`（或配置 `server.host`，或在 Web UI 左下角切到「局域网模式」）。局域网成员访问 `http://<主机IP>:8765/` 时用令牌登录；MCP 使用 `http://<主机IP>:8765/mcp` 加 `Authorization: Bearer <令牌>`。局域网模式下在「令牌管理」新建只读/读写令牌，点「复制 MCP 配置」会自动使用检测到的局域网地址（配置了 `server.public_host` 时优先使用该地址），无需用局域网 IP 打开管理页；本机模式下只有当前电脑可访问，界面不提供新建普通令牌与复制其 MCP 配置。经 NAT / 反向代理访问并需要固定对外主机名时，配置 `server.public_host`（Host 白名单只允许 IP 字面量、`localhost` 与该配置值）。
- **请求来源防护**：回环访问同样需要凭证，不按来源 IP 或代理头授权；写请求校验同源。

### 2.5 远程 CLI 调用

- `cubby upload` / `cubby download` 远程调用时追加 `--server http://<主机>:8765 --token <令牌>`；显式指定 `--server` 时不需要本地已设置数据目录，只连接指定地址且不自动附带本机主人令牌。
- 未显式指定 `--server` 时，CLI 按当前配置的 `server.host` 与 `server.port` 连接本机服务（`0.0.0.0`/`::` 回退 `127.0.0.1`，IPv6 加方括号）；未给 `--token` 时自动读取本地数据目录中的内置「本机」主人令牌作为凭证。
- 令牌管理统一在本机 Web UI 的「令牌管理」页完成，CLI 不提供令牌管理命令；普通令牌仅用于局域网共享，需先切到局域网模式创建，列表不展示明文，创建或重置时展示一次，之后仍可随时复制含令牌的 MCP 配置或重置。

## 3. 开发模式

开发环境使用仓库内 `.venv` 以 editable 方式安装源码，并通过开发终端脚本同时激活 `.venv` 和设置 `CUBBY_ENV=dev`。普通终端里的 `cubby` 仍指向正式安装；进入开发终端后 `cubby` 指向仓库源码，两边可同时运行。

1. **获取源码**：`git clone https://github.com/zhenhuli/Cubby.git`，或下载 Release 的 `Cubby-0.3.0.zip`（与仓库一致，包含 `docs/`、`tests/`、`scripts/`，不含 `.git`、模型权重与运行数据）并解压。
2. **初始化开发环境**（在源码根目录）：
   - Windows PowerShell：`.\scripts\setup-dev.ps1`
   - macOS/Linux：`bash scripts/setup-dev.sh`
   - 脚本会创建 `.venv` 并执行 `pip install -e ".[dev]"`，源码改动立即生效。
3. **进入开发终端**（激活 `.venv` 并设置 `CUBBY_ENV=dev`）：
   - Windows cmd / Windows Terminal profile：在仓库根目录运行 `cmd /k scripts\dev-shell.cmd`。
   - Windows PowerShell：`pwsh -NoExit -File .\scripts\dev-shell.ps1`，或在当前 PowerShell 中执行 `. .\scripts\dev-shell.ps1`。
   - macOS/Linux：在仓库根目录执行 `. scripts/dev-shell.sh`。
   - IDE 集成终端：自动激活 `.venv` 只会切换解释器 / `PATH`，还必须设置环境变量 `CUBBY_ENV=dev`；可在 IDE 终端环境配置中加入 `CUBBY_ENV=dev`，或直接在终端执行上面的 dev-shell 脚本。
   - 可选 direnv：在仓库根目录创建 `.envrc`，写入 `export CUBBY_ENV=dev` 和 `. .venv/bin/activate`，执行 `direnv allow` 后进入目录自动生效。
4. **设置开发环境数据目录**（在开发终端中，必须且只需一次）：`cubby home set <开发数据目录>`。开发环境指针独立保存为 `home-dev.json`，不会读取或修改正式环境的 `home.json`；开发环境默认端口 `8865/8866`，与正式环境可同时运行。
5. **验证**：`python scripts/verify.py`（全量门禁）/ `python scripts/verify.py --quick`（快速检查）。

开发环境与正式环境的操作体验一致，没有绕过鉴权或校验的开发开关，区别只在代码来源、数据目录、端口与配置。也可用 `CUBBY_ENV=dev` 配合 `python -m cubby_library <命令>` 验证；临时指定其他数据目录可加 `--home <目录>`（只覆盖本次，不修改已保存指针）。

## 4. 备份与恢复

`cubby backup` 生成单文件 zip，包含 `data/library.db` 的一致快照与数据库引用的全部素材对象：

```powershell
cubby backup
cubby backup -o D:\CubbyBackups\cubby-20261221.zip
```

- 默认输出到当前数据目录下 `data/backups/cubby-backup-<UTC 时间>.zip`；不覆盖已有文件。
- 备份用 SQLite backup API 先取数据库快照，再复制快照引用的对象，适合在服务运行时执行；若数据库引用的对象文件缺失会直接失败并清理临时文件。
- 归档包含数据库（含访问令牌）与素材对象，请按敏感文件保管；不包含 `config/` 与 `models/`。
- 归档内 `manifest.json` 记录格式版本、Schema 版本、素材数、对象清单与逐文件大小/SHA-256；媒体对象不压缩，数据库 deflate。

恢复到空数据目录：

```powershell
cubby restore D:\CubbyBackups\cubby-20261221.zip --home D:\CubbyRestored
cubby home set D:\CubbyRestored
cubby models pull all
```

- 恢复前先停止使用目标数据目录的服务；`cubby restore` 拒绝覆盖已有 `data/library.db` 或已有素材对象的目录，不会破坏现有库。
- 恢复会校验 manifest、逐文件 SHA-256、数据库完整性、对象引用与 Schema 版本（高于当前程序版本的备份拒绝恢复），校验通过后才移入目标目录的 `data/`。
- `config/` 与 `models/` 不在备份中：按需恢复 `config/cubby.json`、`config/vocabulary.json`，模型用 `cubby models pull` 或 `--from` 重新准备；完成后用 `cubby home set <目录>` 切换或在启动参数中指定 `--home`。

## 5. 常见问题与排障

| 现象 | 处理 |
| --- | --- |
| `cubby` 命令找不到 | 重开终端或执行 `pipx ensurepath`；也可用 `python -m cubby_library <命令>` |
| 提示未设置数据目录（`CONFIG_ERROR`） | 执行一次 `cubby home set <目录>`，不要期望任何默认目录 |
| 数据目录被移动、删除或不可写 | 重新执行 `cubby home set <目录>`（目录需存在且可写） |
| 手动打开 `http://127.0.0.1:8765/` 看到登录页 | 预期行为（回环访问也需凭证）；粘贴已保存的令牌登录，或用 `cubby desktop` / `cubby serve` 自动打开带 `#host-token=` 的地址 |
| 旧版本本机 MCP 配置返回 401 | 本机 MCP 同样需要 Bearer 令牌：在令牌页「本机内置令牌」卡片重新「复制 MCP 配置」 |
| 本机模式找不到「新建令牌」/普通令牌的「复制 MCP 配置」 | 预期行为：普通令牌用于局域网共享，先在左下角切到「局域网模式」再创建或复制 |
| 健康度显示模型不可用 / 向量 `unavailable` | 执行 `cubby doctor` 查看缺什么；缺模型用 `cubby models pull [text\|image]` 或 `--from <本地模型目录>`；缺 `onnxruntime` 时按当前 Python 版本安装后可用的 wheel，之后重算向量 |
| `cubby models pull` 下载失败 | 按报错切换网络 / 镜像重试，或从已有模型目录 `--from` 复制；不要在同一失败地址反复重试 |
| 依赖安装慢 | 给 pipx 加 `--pip-args="-i https://pypi.tuna.tsinghua.edu.cn/simple"` |
| 端口被占用 / 同端口已有一个 Cubby | 用 `--port`、`--file-port` 或配置 `server.port` / `server.file_port` 换端口；`cubby desktop` 检测到同端口已运行只提示不重复启动 |
| `cubby desktop` 无法启动窗口 | 确认本机有可用的 Edge 或 Chrome；或改用 `cubby serve --no-browser` 后手动在浏览器打开 |
| Windows 启动桌面应用出现黑色控制台窗 | 使用 `cubby desktop`（Windows 自动转交 `pythonw`）或标准安装生成的 `cubbyw`；AI/脚本自动化使用隐藏窗口方式，不要直接持有 `cubby.exe desktop` 控制台进程 |
| 局域网同事打不开页面 | 确认以 `--host 0.0.0.0` 启动或 `server.host` 已设为 `0.0.0.0`，并检查系统防火墙是否放行 8765 / 8766 |

## 6. 评测与性能基准脚本

- 检索质量评测：`python scripts/eval_retrieval.py --models-from <models 目录> [--mode fixture|real] [--queries <jsonl>] [--filters <jsonl>] [--library-home <Cubby 数据目录>] [--slice] [--report-dir <目录>] [--json]`（合成集默认 `tests/eval/fixtures/`；真实库用 SQLite backup API 取一致性快照、自动补齐所选模型向量并校验新鲜向量覆盖率 ≥99.5% 后再评测，支持基线对比与不阻断的 Top10 快照报告；模型目录默认优先 `CUBBY_EVAL_MODELS_DIR`，否则取当前环境数据目录下 `models/`，无法解析时必须显式传 `--models-from`；confirmed 负例通过率门禁为 1.00，口径见 [design/05](design/05-检索与向量.md) §2 与 [adr/decisions.md](adr/decisions.md) D-085、D-097）。
- 真实库本地评测集与打标评测：`python scripts/build_eval_set.py --library-home <Cubby 数据目录> --out-dir <仓库外目录>` 只读派生动态过滤期望草稿、元数据快照打标草稿（仅 draft）、去输入法拼音碎片的 usage 查询池与文件名盲测集；`python scripts/build_b0_eval.py --library-home <数据目录> --out-dir <仓库外目录> --models-from <models 目录>` 生成 B0 基线包（文件名盲测、字面证据切片、真实意图池与 pooled 待标注模板）；`python scripts/eval_tagging.py --mode fixture|real [--cases ...] [--library-home ...] [--actual <独立打标 JSONL>] [--report-dir <目录>]`（`real` 只有传独立 `--actual` 且非当前库导出复制时才出打标准确率，未传时仅做元数据完整度检查且对照指标输出 null；`fixture` 仅验证合成入库字段保真）；`python scripts/calibrate_retrieval.py --report <评测 JSON> [--train-ratio 0.7] [--export-failures <路径> --export-only]` 按素材簇隔离 train/validation 离线校准或导出失败查询回流草稿。真实库评测集与报告严禁提交到仓库。
- 性能基准：`python scripts/bench.py [--mode fake|real] [--assets 50000] [--concurrency-seconds 60] [--models-from <models 目录>] [--json-out 结果.json]`（`real` 模式模型目录解析规则同上）。
  - `fake` 模式使用假编码器测服务开销；`real` 模式使用已拉取的真实 ONNX 模型做查询端到端评测（写入向量按确定性生成，避免 5 万条素材逐条编码耗时）。
  - 首轮基线、并发检索修复与发布候选复测记录见 [adr/decisions.md](adr/decisions.md) D-047–D-049、D-051（v0.1 时代历史参考：Windows 热检索 p95 约 109 ms、混合并发检索 p95 约 1180 ms、RSS 约 276 MB；macOS 热检索 p95 约 48 ms、混合并发检索 p95 约 1480 ms、RSS 约 676 MB）。
  - Phase 3 + D-104 最新同机基线与归因见 [adr/decisions.md](adr/decisions.md) D-105 与 [design/07](design/07-工程质量与验收.md) §3：Windows i5-12400F 上 50,000 资产 `fake`/`real` 全部 9 项硬指标达标、60 s 混合并发错误率 0，相对本轮改造起点 `v0.2.0` 同机大样本热检索 p95 变化 +13.3%（`fake`）/+7.2%（`real` 均值）均在 20% 以内，RSS 变化 ≤0.8%。
- 这些脚本与人工浏览器验收不进入 `scripts/verify.py` 自动门禁。
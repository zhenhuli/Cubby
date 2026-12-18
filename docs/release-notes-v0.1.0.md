# Cubby v0.1.0 发布说明

> 状态：Windows 与 macOS 发布候选验收均通过（2026-12-18）；本版本尚未打 Git 标签、未 push；发布提交/标签由用户明确指令后执行。

## 版本与交付物

- 版本号：`0.1.0`（`pyproject.toml`、`cubby_library/__init__.py`、MCP `serverInfo.version` 与 `/health` 一致）。
- 交付物（D-056/D-057）：GitHub Release 附件 `Cubby-0.1.0.zip`（完整源码快照，与仓库跟踪文件一致，可走开发模式或 pipx/独立 venv 安装后删除源码）与 `cubby_library-0.1.0-py3-none-any.whl`（正式安装）；打包时把 `contracts/schema/*.json` 与 `contracts/guides/*.md` 随 wheel 打入 `cubby_library/contracts`，安装后无需依赖仓库目录即可启动。CI（`.github/workflows/release.yml`）在 `v*` 标签校验版本一致后自动构建并发布这两类附件。
- 发布物不包含模型权重、虚拟环境（含 `.venv/`）、任何运行数据（旧 `dev-env/` 已移除）、旧 `video-studio` 仓库数据或任何真实令牌。
- 适用上限：单库 ≤5 万条资产、局域网同时 10–20 人；超出建议使用商业素材库。

## 本版本包含

- 阶段 0–5 全部功能：数据目录与配置（`CUBBY_ENV=prod|dev` 双环境隔离与独立指针）、契约 Schema 与指南、SQLite 迁移/备份/恢复、对象存储与 8766 签名文件通道、严格字段校验与入库/去重/修改/归档/恢复/彻底删除、FTS5 全文检索、本地 ONNX 文本/图像向量编码与后台 worker、四路召回 RRF + 重排检索、多令牌与 Cookie 会话鉴权、REST `/api/*`、MCP `/mcp`（12 个工具）、单文件 Web UI、桌面应用模式、`.venv` 开发环境与开发终端脚本、评测与性能基准脚本。
- 阶段 5 遗留并发检索问题修复（D-048）：`asset_terms` 词项索引与触发器同步、默认查询排除集快路径、全文路轻量索引召回、分页项按需命中解释、轻量打分行、列表分页索引；50,000 资产全部基准目标达标。
- 打包修复（D-049）：wheel/sdist 携带 `contracts/`，修复干净环境安装后启动报“配置字段不符合 Schema”的问题。

## 安装与启动

- 环境要求：Python 3.11+。真实 ONNX 向量需要对应 Python 版本的 `onnxruntime`（本机验收使用 Python 3.13.16 + onnxruntime 1.32.0；系统默认 Python 3.15.1 无对应 wheel 时服务仍可启动并自动降级为标签/全文检索）。
- 正式安装（D-056/D-057）：推荐用 pipx 安装 wheel：`pipx install https://github.com/zhenhuli/Cubby/releases/download/v0.1.0/cubby_library-0.1.0-py3-none-any.whl`（未装 pipx 可先 `py -m pip install --user pipx` / `brew install pipx`，再 `pipx ensurepath`；国内镜像可用 `--pip-args="-i https://pypi.tuna.tsinghua.edu.cn/simple"`）；也可以下载 `Cubby-0.1.0.zip` 解压后用 `pipx install <解压目录>`（或独立 venv 中 `python -m pip install .`），安装完成后源码目录可删除；不建议全局 `python -m pip install`。
- 数据目录（D-056/D-057）：不设默认目录；首次使用必须由用户指定位置并在对应环境执行一次 `cubby home set <目录>`（会创建并校验 `data/config/logs/models`，保存指针位置独立于程序安装目录）；`CUBBY_ENV` 取 `prod`（默认）或 `dev`，分别对应 `home.json` 与 `home-dev.json` 指针；`cubby home show [--json]` 查看当前环境、目录、来源与配置文件；`--home <目录>` 仅单次覆盖；升级 wheel 自动沿用已保存目录。未设置/指针损坏/目录不存在或不可写时报错并提示重新 `home set`。
- 启动：
  - 命令行：`cubby serve`（或 `python -m cubby_library serve`），默认端口按环境取值（正式 `8765/8766`，开发 `8865/8866`）；参数 `--home/--host/--port/--file-port/--no-browser`；配置优先级 CLI > `CUBBY_*` > 当前环境 `config/cubby.json` > 当前环境默认值。
  - 桌面模式：`cubby desktop`（本机 Edge/Chrome 应用窗口，关闭窗口即停止服务）。
  - 开发环境（D-057）：完整源码 zip 或 git clone 后运行 `scripts/setup-dev.ps1`（macOS/Linux 为 `bash scripts/setup-dev.sh`）创建 `.venv` 并执行 `pip install -e ".[dev]"`；再用 `scripts/dev-shell.cmd`（`cmd /k`）、`scripts/dev-shell.ps1`（`pwsh -NoExit -File` 或点源）或 `. scripts/dev-shell.sh` 进入开发终端，脚本激活 `.venv` 并设置 `CUBBY_ENV=dev`；开发环境需单独执行一次 `cubby home set <目录>` 保存读取 `home-dev.json`，默认端口 `8865/8866`，不影响正式保存的数据目录，两环境可同时运行。旧 `scripts/dev-env.*` 已删除。
- 模型：`cubby models pull [text|image|all] [--from <本地模型目录>] [--home <数据目录>]`；启动服务不会自动联网下载模型。
- MCP：本机 `http://127.0.0.1:8765/mcp` 免令牌为主人；局域网 `http://<局域网IP>:8765/mcp` 使用 `Authorization: Bearer <令牌>`，令牌可在 Web UI 令牌管理页“复制 MCP 配置”获得，接入后先调用 `get_contract`。

## Windows 发布候选验收结果（2026-12-18）

### 自动门禁与测试

- `python scripts/verify.py` 全部通过：文档/契约/安全红线/前端与依赖检查通过，ruff check/format、mypy --strict、check_structure 通过。
- 总分支覆盖率 **94.30%**（门槛 85%）；核心分组：validation **98.50%**、storage **90.41%**、retrieval **97.05%**、embedding **96.56%**、auth **98.70%**（门槛均 90%）。
- P0 旅程/故障注入/安全/契约/并发测试：**85 passed**（覆盖鉴权与权限矩阵、入库/去重/归档/恢复/彻底删除、迁移与备份恢复、降级与重启恢复、并发写入/向量/检索、路径与密钥扫描等）。

### 真实模型检索评测

- 环境：Python 3.13.16、onnxruntime 1.32.0、`bge-small-zh-v1.5` + `chinese-clip-vit-b16`；22 条合成资产、16 条中文查询，text/image 向量 22/22 就绪、0 失败。
- 结果：`Recall@10 = 1.0000`、`MRR = 1.0000`，全部查询首个命中名次为 1，总耗时 6.21 秒；与 D-046 基线（1.0000 / 1.0000）一致，无退化。

### 性能基准（50,000 资产）

- fake 模式全量 60 秒混合并发（Windows，Python 3.15.1，20 客户端 90% 检索/10% 入库）：建库 33.23 秒；冷查询 1521.76 ms；搜索 p95 108.86 ms；列表分页 p95 18.52 ms；创建 p95 23.48 ms；媒体首字节 p95 10.72 ms；启动 20.41 ms；混合请求 1434、检索 p95 **1179.67 ms**、入库 p95 56.28 ms、错误 0（0%）；RSS 275.81 MB。**全部目标达标**。
- 与 D-048 相比：搜索 +7.2%、混合检索 +10.0%、冷查询 +14.8%、创建 +18.2%、启动 +18.7%、RSS 持平，均在 20% 内；列表/媒体为个位数毫秒的采样波动（+6 ms / +3 ms），仍远低于 200 ms 目标，无算法退化。
- real 模式 50,000 资产单请求（真实 ONNX 查询编码器，不跑 60 秒混合）：冷查询 2855.18 ms、搜索 p95 244.22 ms、列表 p95 42.34 ms、创建 p95 28.25 ms、媒体首字节 p95 7.74 ms、启动 11.51 ms、RSS 608.68 MB，均达标。

### 干净环境验收

- 由仓库 build wheel 与 sdist 后在全新临时目录安装到独立 `site` 目录、从仓库外工作目录运行已验证：启动不再依赖源码树；wheel 内无模型/运行数据。
- 无模型启动：`/health` 返回 `{"status":"ok","service":"cubby","version":"0.1.0"}`；健康度页浏览器实测显示文本/图像模型“不可用”与 `cubby models pull text|image` 补齐提示；`cubby doctor` 模型检查 WARN、核心依赖/向量运行时/配置/目录 PASS。
- `cubby models pull --from <本地模型目录> --home ...` 成功复制文本与图像模型；再次 `models pull` 校验跳过；`doctor` 模型/运行时/配置/目录/端口全部 PASS。
- 令牌与局域网：创建只读/读写令牌；LAN 访问 `/api/tokens` 未认证 401、Bearer 403（`host_only`）；只读 Cookie 登录/退出会话正常；浏览器从局域网 IP 登录只读身份“只读：发布验收只读”，词表/审计/用量/令牌管理隐藏、可见写按钮为空，退出后回到登录页。
- Agent MCP（LAN Bearer 写令牌）：`initialize` 返回 serverInfo 0.1.0 且 instructions 含 `get_contract`；`tools/list` 12 个工具；`get_contract`/`library_health` 正常；`get_upload_url` → 文件通道 PUT → `create_asset` → 文本/图像向量双就绪 → `search_assets` 命中 → `get_download_url` 下载 SHA-256 与原图一致。
- 浏览器人工验收（Windows 主人端）：素材库卡片/缩略图、搜索命中与空查询列表、详情预览与字段、编辑校验错误与保存（revision 递增）、归档/恢复、输入完整 `asset_id` 彻底删除、健康度/词表/审计/用量/令牌管理页面均正常；创建只读令牌、“复制 MCP 配置”出现成功 toast；控制台无 JS 报错、网络请求无 4xx/5xx。

### 结论

Windows 发布候选验收通过；无 P0/P1 阻断项。macOS 实机验收已于同日完成（见下一节），两平台结果齐备。

## macOS 验收结果（2026-12-18）

> 本节及下节 macOS 验收步骤为 D-056/D-057 调整前的历史记录（其中 launchers 已移除、数据目录与安装方式已按 D-056/D-057 更新）；现行方式见 README 与本文件顶部。

- 环境与复制：macOS 15.5（arm64/Apple Silicon）、Python 3.14.7、onnxruntime 1.32.0、numpy 2.5.5、tokenizers 1.0.0、Pillow 13.0.0；由 Windows 仓库 git bundle 克隆到 `~/Desktop/Cubby`（基线提交 `8a9991a`，工作树干净、无模型/运行数据、`.command`/`.sh` 保持可执行）；安装与运行在仓库外虚拟环境 `~/cubby-venv` 完成。
- 安装与门禁：`pip install .[dev]`（含运行依赖与测试依赖）成功；首次全量 `python3 scripts/verify.py` 暴露 1 项 P1 兼容问题：`tests/unit/test_stage5_cli_bench.py` 的 `_load_bench()` 用 `module_from_spec` 加载 `scripts/bench.py` 后未注册到 `sys.modules`，Python 3.14 在 `dataclasses` 解析 `from __future__ import annotations` 时触发 `AttributeError`。按标准 importlib 用法在 `exec_module` 前登记 `sys.modules[spec.name] = module` 修复（仅测试加载器，不改产品代码/门禁规则）；复跑全量 `verify.py` 通过：**469 passed**，总分支覆盖率 **94.33%**（门槛 85%），核心分组 validation **98.50%**、storage **90.41%**、retrieval **97.05%**、embedding **96.56%**、auth **98.70%**（均 ≥90%），ruff/format/mypy --strict/结构检查/文档/契约/安全红线/前端依赖检查全部通过。
- 启动脚本：`launchers/start-local.command` 绑定 127.0.0.1:8765/8766，本机主人免登录，`/health`、`/api/config`、`/api/session` 正常；`launchers/start-lan.command` 绑定 0.0.0.0:8765/8766 并打印本机/局域网地址（本机 192.168.2.127）与 MCP 端点；两脚本以不可满足的 Python 3.9.6 假解释器验证中文版本提示（提示含 Python 3.11+ 与安装指引，退出码 1）；向进程组发送 SIGINT 模拟 `Ctrl+C`，两脚本均优雅退出（退出码 0）且 8765/8766 端口释放。
- 模型与评测：空运行根 `cubby doctor` 显示缺模型 WARN 与 `cubby models pull` 补齐命令；在线 `cubby models pull all` 成功拉取文本/图像模型并校验通过，再次 pull 跳过，`doctor` 所有检查 PASS；`python3 scripts/eval_retrieval.py --models-from <models>` 在真实 ONNX 上完成 22 资产/16 查询：text/image 向量 22/22 就绪、0 失败，**Recall@10=1.0000、MRR=1.0000**，总耗时 2.13 秒，与 D-046 基线一致且无降级 notes。
- 性能基准（50,000 资产）：fake 模式 60 秒混合并发（20 客户端）建库 7.65s、冷查询 876.11ms、搜索 p95 47.74ms、列表 3.19ms、创建 7.40ms、媒体首字节 2.13ms、启动 6.09ms、混合 973 请求（检索 p95 **1480.43ms ≤2000**、入库 p95 49.55ms、错误 0）、RSS 675.8MB，**全部目标达标**；real 模式单请求（真实 ONNX 查询编码器，不跑混合）冷查询 1000.80ms、搜索 p95 95.38ms、列表 3.34ms、创建 8.23ms、媒体首字节 1.87ms、启动 2.57ms、RSS 1026.3MB，均达标。
- 浏览器验收（macOS 本机 Chromium headless，端到端 25 条合成素材：23 图 + 1 视频 + 1 音频）：本机主人免登录；素材库网格/列表切换与分页（20+5）、自然语言搜索命中与命中原因、图片详情原图预览、视频 poster 与 proxy 切换、音频播放器；编辑逐字段校验错误（caption/description/tags）与保存后 revision 递增；归档/恢复；主机彻底删除错误确认被拒、输入完整 asset_id 后删除成功；健康度模型可用/向量覆盖 24/24 与 23/23/重算向量按钮；词表分组/别名/禁用词保存版本递增为 2；审计按动作 `asset.purge` + 日期筛选（1/32 条）；用量页；令牌创建只读令牌、读写令牌权限切换与恢复、复制 MCP 配置（剪贴板内容含 `/mcp`、`Bearer` 与 `get_contract`）。全程无 JS 报错/未捕获异常，除故意触发编辑校验 400 与浏览器自动请求 `/favicon.ico` 404（见问题记录）外无预期外 4xx/5xx。另以无模型运行根验证健康度页显示文本/图像模型“不可用”+原因+补齐命令，重算按钮按预期返回 503 `MODEL_UNAVAILABLE` 并给出 `cubby models pull text/image` 提示。
- 局域网验收：用 `http://192.168.2.127:8765/` 打开登录页，错误令牌被拒并显示 401 提示；只读令牌 `mac-readonly` 登录后身份为“只读：mac-readonly”，词表/审计/用量/令牌管理入口隐藏，详情页无编辑/归档/恢复/彻底删除按钮，退出后回到登录页；HTTP/MCP 边界：未登录 `/api/session` 401，只读 Cookie 访问主机专属接口/修改资产 403，只读 Bearer MCP `get_contract`/`search_assets` 正常而写工具 `archive_asset`/`get_upload_url` 返回 `FORBIDDEN`；读写令牌 `mac-writer` 通过 LAN Bearer MCP 完成 `initialize`/`tools/list`(12)/`get_contract`/`get_upload_url`→PUT→`create_asset`（owner=mac-writer）→双向量就绪→`search_assets` 命中→`get_download_url` 下载 SHA-256 与原图一致，自己的资产可归档/恢复，`delete_asset` 返回 `FORBIDDEN(host_only)`，主机按 owner 过滤命中 1 条。
- 问题记录与结论：P1 兼容问题已修复并复验通过；仅记录 1 项 P2 观察项——浏览器自动请求 `/favicon.ico` 返回 404（项目未提供 favicon，仅控制台资源提示，不影响功能与安全），不阻断发布。**macOS 发布候选验收通过；Windows 与 macOS 两平台结果均通过，无 P0/P1 遗留。**

## macOS 交接验收步骤（历史记录）

> 以下为 2026-12-18 调整前的验收步骤记录（其中 launchers 启动脚本、旧安装方式与 `dev-env` 数据目录已于 D-056/D-057 移除/调整）；现行安装、数据目录与开发模式步骤以 README 与 D-056/D-057 为准。

1. 环境：安装 Python 3.11+（建议 3.12 或 3.13，确保 `python3` 与 `pip3` 可用）；如使用虚拟环境请先激活；确认复制后的 `.command`/`.sh` 有执行权限，若复制过程丢失可执行 `chmod +x launchers/*.command scripts/dev-env.sh`。
2. 安装：仓库根执行 `python3 -m pip install .`；确认无模型/无运行数据被带入仓库。
3. 自动门禁：`python3 scripts/verify.py`（全量）。记录总覆盖率与核心分组覆盖率；全部通过为合格（本机基线：总 94.30%，validation 98.50%、storage 90.41%、retrieval 97.05%、embedding 96.56%、auth 98.70%）。
4. 启动脚本：分别验证 `launchers/start-local.command`（绑定 127.0.0.1，8765/8766，本机主人免登录）与 `launchers/start-lan.command`（绑定 0.0.0.0，打印本机/局域网地址并打开浏览器；Python 版本检查中文提示可另用不可满足版本验证）；`Ctrl+C` 可优雅停止。
5. 模型与评测：`cubby doctor` 先验证缺模型 WARN/补齐命令；执行 `cubby models pull`（在线）或 `cubby models pull --from <本地模型目录> --home <临时运行根>`；再运行 `python3 scripts/eval_retrieval.py --models-from <models 目录> --json`，期望 `Recall@10=1.0`、`MRR=1.0`（与 D-046 基线一致，无降级 notes）。
6. 性能基准（可选但建议）：`python3 scripts/bench.py --mode fake --assets 50000 --concurrency-seconds 60 --json-out <结果.json>`，核心目标：搜索 p95 ≤800 ms、冷查询 ≤3000 ms、列表 p95 ≤200 ms、创建 p95 ≤300 ms、媒体首字节 ≤200 ms、启动 ≤5000 ms、混合检索 p95 ≤2000 ms、混合创建 p95 ≤1000 ms、RSS ≤2048 MB；真实模型可用 `--mode real --concurrency-seconds 0 --models-from <models 目录>` 做单请求复测。
7. 浏览器人工验收（macOS 至少一次）：
   - 本机主人：素材库搜索/过滤/排序/分页/网格列表、卡片与详情预览/播放、编辑逐字段校验错误、归档/恢复、主机彻底删除需输入完整 `asset_id`、健康度（含缺模型提示与重算向量）、词表编辑保存、审计按动作/日期筛选、用量、令牌创建/改权限/复制 MCP 配置；确认无 JS 报错。
   - 局域网：用局域网 IP 打开登录页，用只读令牌登录看到只读身份、写按钮不可用、主机页隐藏、退出回登录页；可用本机 `curl`/脚本验证 MCP Bearer 接入 `get_contract`、`tools/list` 与一次入库检索。
8. 将 macOS 验收结果（命令输出摘要、浏览器截图或结论、遇到的问题）回填到本文件或提交记录；发现 P0/P1 先修复再发布。

## 已知限制与注意事项

- 两平台验收结果：Windows 结果基于本机（6 核 12 线程、Python 3.15.1 自动测试与 Python 3.13.16 真实模型/干净验收）；macOS 结果基于 macOS 15.5 arm64、Python 3.14.7 + onnxruntime 1.32.0 自动测试/真实模型/性能基准/浏览器验收，均无 P0/P1 遗留。
- 已知小问题：浏览器自动请求 `/favicon.ico` 返回 404（未提供 favicon），仅控制台资源提示，不影响功能（macOS 验收记录为 P2 观察项）。
- `onnxruntime` 在部分新 Python 版本暂无 wheel（如本机 Python 3.15）；此时向量降级为标签/全文，安装匹配版本 `onnxruntime` 后重算向量即可恢复。
- 模型权重不随仓库/发布包分发，首次使用需联网拉取或离线 `--from` 拷贝。
- 局域网模式由 Windows 防火墙首次放行；验收时请允许专用网络端口 8765/8766 或自定端口。
- 数据库升级到 v3 会自动备份并回填 `asset_terms`，升级前建议保留 `data/` 备份；不要手工删除 `data/library.db`。
- SQLite 单库适合 ≤5 万资产/10–20 人；此范围外需评估商业素材库。

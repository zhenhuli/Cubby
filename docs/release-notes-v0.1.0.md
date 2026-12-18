# Cubby v0.1.0 发布说明

> 状态：Windows 发布候选验收通过（2026-12-18）；macOS 实机验收待用户复制仓库到 macOS 机器后完成。  
> 本版本尚未打 Git 标签、未 push；发布提交/标签由用户明确指令后执行。

## 版本与交付物

- 版本号：`0.1.0`（`pyproject.toml`、`cubby_library/__init__.py`、MCP `serverInfo.version` 与 `/health` 一致）。
- 交付物：源码仓库/源码快照，以及由 `pip install .` 构建的 wheel/sdist；打包时会把 `contracts/schema/*.json` 与 `contracts/guides/*.md` 随 wheel 打入 `cubby_library/contracts`，sdist 由 `MANIFEST.in` 携带，安装后无需依赖仓库目录即可启动。
- 发布物不包含模型权重、虚拟环境、`dev-env/` 运行数据、旧 `video-studio` 仓库数据或任何真实令牌。
- 适用上限：单库 ≤5 万条资产、局域网同时 10–20 人；超出建议使用商业素材库。

## 本版本包含

- 阶段 0–5 全部功能：配置与 `CUBBY_HOME`、契约 Schema 与指南、SQLite 迁移/备份/恢复、对象存储与 8766 签名文件通道、严格字段校验与入库/去重/修改/归档/恢复/彻底删除、FTS5 全文检索、本地 ONNX 文本/图像向量编码与后台 worker、四路召回 RRF + 重排检索、多令牌与 Cookie 会话鉴权、REST `/api/*`、MCP `/mcp`（12 个工具）、单文件 Web UI、两平台启动脚本、评测与性能基准脚本。
- 阶段 5 遗留并发检索问题修复（D-048）：`asset_terms` 词项索引与触发器同步、默认查询排除集快路径、全文路轻量索引召回、分页项按需命中解释、轻量打分行、列表分页索引；50,000 资产全部基准目标达标。
- 打包修复（D-049）：wheel/sdist 携带 `contracts/`，修复干净环境安装后启动报“配置字段不符合 Schema”的问题。

## 安装与启动

- 环境要求：Python 3.11+。真实 ONNX 向量需要对应 Python 版本的 `onnxruntime`（本机验收使用 Python 3.13.16 + onnxruntime 1.32.0；系统默认 Python 3.15.1 无对应 wheel 时服务仍可启动并自动降级为标签/全文检索）。
- 安装：在仓库根执行 `pip install .`（国内镜像可用 `pip install -i https://pypi.tuna.tsinghua.edu.cn/simple .`）；离线/干净验收可用 `pip wheel --no-deps --no-build-isolation .` 后安装 wheel。
- 首次运行自动创建 `data/ config/ logs/ models/`，不覆盖已有配置；`cubby doctor` 显示缺模型 WARN 与补齐命令，不阻塞启动。
- 启动：
  - 命令行：`cubby serve`（或 `python -m cubby_library serve`），默认主服务 `8765`、文件通道 `8766`；参数 `--host/--port/--file-port/--home/--no-browser`。
  - 本机：`launchers/start-local.cmd`（Windows）/ `launchers/start-local.command`（macOS）。
  - 局域网：`launchers/start-lan.cmd` / `launchers/start-lan.command`，启动时打印本机与局域网地址并打开本机浏览器。
  - 开发环境：`scripts/dev-env.cmd` / `scripts/dev-env.sh`（`dev-env/`，`8865/8866`）。
- 模型：`cubby models pull [text|image|all] [--from <本地模型目录>] [--home <运行根>]`；启动服务不会自动联网下载模型。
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

Windows 发布候选验收通过；无 P0/P1 阻断项。**macOS 尚未执行验收**，不作为本次 Windows 结论的一部分，保留为发布前待办（见下一节交接清单）。

## macOS 交接验收步骤

用户将仓库复制到 macOS 机器后按以下顺序验收（保持与本文件相同的版本/提交）：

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

- macOS 实机结果待验收，不伪造跨平台通过；Windows 结果基于本机（6 核 12 线程、Python 3.15.1 自动测试与 Python 3.13.16 真实模型/干净验收）。
- `onnxruntime` 在部分新 Python 版本暂无 wheel（如本机 Python 3.15）；此时向量降级为标签/全文，安装匹配版本 `onnxruntime` 后重算向量即可恢复。
- 模型权重不随仓库/发布包分发，首次使用需联网拉取或离线 `--from` 拷贝。
- 局域网模式由 Windows 防火墙首次放行；验收时请允许专用网络端口 8765/8766 或自定端口。
- 数据库升级到 v3 会自动备份并回填 `asset_terms`，升级前建议保留 `data/` 备份；不要手工删除 `data/library.db`。
- SQLite 单库适合 ≤5 万资产/10–20 人；此范围外需评估商业素材库。

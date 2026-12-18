# 04 接口与 Web UI

> 确认进度：本章全部章节已确认（2026-12-17）：服务端口与文件通道、MCP 工具集、REST 端点、CLI、Web UI 页面规格均已定稿。
> 字段级 schema 在 `contracts/schema/*.json`（见 03 §5）；本文定义接口语义、工具/端点清单与页面规格。

## 1. 服务与端口

| 端口 | 服务 | 路径 |
| --- | --- | --- |
| 8765（`server.port`） | MCP `streamable-http` + REST + Web UI | `/mcp`、`/api/*`、`/`（内嵌静态页） |
| 8766（`server.file_port`） | 文件通道 + 健康检查 | `PUT /upload/<token>`、`GET /download/<token>`、`GET /health` |

- 两个端口监听地址与主服务配置一致（本机模式 `127.0.0.1`，局域网模式 `0.0.0.0`）。
- 返回给调用方的文件通道 URL 主机：默认取请求中校验过的 `Host` 头；配置 `server.public_host` 存在时以配置为准（NAT/反向代理场景）。

### 1.1 文件通道（8766）

- **只认限时签名令牌**：不使用 Bearer/Cookie，不依赖 8765 登录态；`/health` 公开且只返回 `{status, service, version}`。
- **签名令牌**：HMAC-SHA256；载荷 `{purpose, object_key, mime, max_bytes, exp, jti, op}`；TTL 900 秒；`purpose ∈ asset|preview|proxy`；`op ∈ upload|download`。
- `PUT /upload/<token>`：
  - 单次使用（已用 `jti` 拒绝重复提交）；整文件流式 PUT，**不支持分片/断点续传**，失败后重新申请 URL 重传。
  - 请求体不得超过令牌 `max_bytes`（`max(声明 size, 1024) + 1024`）；超限中止、删除 `.part` 半成品并返回 `PAYLOAD_TOO_LARGE`。
  - 签名令牌 900 秒过期：请求开始时检查一次，流式写入过程中持续检查过期与大小上限；超时立即中止连接、删除 `.part` 半成品并返回 `UNAUTHORIZED`；上传失败后需重新调用 `get_upload_url` 获得新 URL 完整重传（不支持分片/断点续传）。
  - 流式写入 `data/objects/` 下 `.part` 临时文件，完成后原子重命名；成功返回 `{ok: true, object_key, size_bytes, mime}`。
- `GET /download/<token>`：流式返回对应对象（`op=download` 才有效），可重复使用至过期；对象不存在 404。
- 失败统一返回 03 §5 错误对象：签名错误/过期/重复使用 `UNAUTHORIZED`；超限 `PAYLOAD_TOO_LARGE`；对象缺失 `NOT_FOUND`；非法 mime/扩展名 `UNSUPPORTED_MEDIA`。
- 文件通道不提供目录列表、不提供任意路径读取；对象 key 校验见 03 §1。

### 1.2 入库与下载流程

1. 客户端计算原文件 SHA-256（`fingerprint`）。
2. 调 MCP `find_duplicate`（传 `file_hash`）：命中则直接结束或获取既有资产（`duplicate=true`），不再上传。
3. 未命中：调 `get_upload_url` 取得签名上传 URL 与 `object_key`；`PUT` 文件到 8766。
4. 封面/代理上传：视频必传 `purpose=preview` 封面（Agent 抽帧中最有代表性的一帧）；音频可传 `purpose=preview` 封面（展示用）；浏览器无法播放或播放压力大时可选传 `purpose=proxy`；分别走同样流程上传得到 `preview_key` / `proxy_key`。
5. 调 MCP `create_asset` 提交元数据与对象 key；库端复算 `file_hash`，命中既有资产则返回既有资产（`duplicate=true, idempotent=true`）并清理本次上传且未被引用的对象；命中归档资产时同样返回并在 `notes` 标 `duplicate_archived`（不自动恢复，可 `restore_asset` 后再 `update_asset`，或由主机主人在 Web UI 彻底删除后重传）；成功后触发向量任务。
6. 下载：调 MCP `get_download_url`（`variant=original|preview|proxy`）取签名 `GET /download/<token>` 地址，或由 `cubby download` 完成。
7. 彻底删除仅主机主人可执行：先将资产归档，再通过本机回环 MCP `delete_asset` 或 Web UI（REST `POST /api/assets/{asset_id}/purge`，仅本机回环）提交 `confirm_asset_id` 二次确认后彻底删除；局域网令牌调用均返回 `FORBIDDEN`。

- 权限：申请上传签名 URL 需要 `write` 权限令牌；申请下载签名 URL 需要 `read` 及以上权限令牌；读写令牌只能修改/归档/恢复 `owner` 等于自身令牌名的资产；词表编辑、令牌管理、审计查看、彻底删除仅主机主人（本机回环）可做，局域网令牌访问返回 `FORBIDDEN`（令牌权限见 03 §6 与 06 §3）。
- **查重为强制去重**：`file_hash` 全局唯一，同一内容只允许存在一条资产；重复入库返回既有资产，不新建记录。
- **预览与代理全部由调用方提供**：调用方/CLI 用 `purpose=preview`（视频/音频封面图）与 `purpose=proxy`（浏览器可播视频/音频）上传；库端不生成缩略图、不抽帧、不转码；图片在 Web UI 直接使用原图。

## 2. MCP 工具集（已确认，12 个）

- 传输：`streamable-http`，路径 `/mcp`，与 REST / Web UI 共用 8765 端口。
- 鉴权：本机回环（`127.0.0.1`/`::1`）免令牌，自动主人权限；局域网 `/mcp` 只认 `Authorization: Bearer <token>`（不接受 Cookie），按令牌权限与资产归属判定。
- 契约来源：`get_contract` 是 Agent 获取词表、JSON Schema 与执行指南的唯一来源；工具入参出参与 `contracts/schema/*.json` 一致；错误统一为 `{error:{code,message,hint,details}}`（03 §5）。

| 工具 | 权限 | 作用与关键行为 |
| --- | --- | --- |
| `get_contract` | 只读 | 取契约：`section=vocabulary` / `schemas` / `guides` / `all`；Agent 入库前调用 |
| `library_health` | 只读 | 只读健康度：资产统计、模型与向量状态、待补/失败数量、存储占用、是否配置词表（06 §5） |
| `find_duplicate` | 只读 | 按 `file_hash` / `asset_key` 查重，返回命中资产（含 `status` 与 `asset_id`），不写库 |
| `get_upload_url` | 读写 | 申请 `purpose=asset\|preview\|proxy` 的限时上传 URL 与对象 key；需写权限 |
| `get_download_url` | 只读 | 按 `variant=original\|preview\|proxy` 申请限时下载 URL；需读权限 |
| `create_asset` | 读写 | 按 03 §7.1 严格校验创建资产，写 FTS 并触发向量任务；返回完整资产与 `vector_status` |
| `get_asset` | 只读 | 返回单条资产完整字段 + `vector_status`（`text`/`image`：`pending\|ready\|failed\|unavailable`） |
| `update_asset` | 读写（仅自己创建的资产） | 按 03 §7.2 修改可写字段（支持 `if_revision`）；主机可改任意资产；越权 `FORBIDDEN` |
| `search_assets` | 只读 | 四路召回 + RRF + 重排（05 §3）；**空查询 + 过滤/分页即资产列表**；返回 `items`、`total`、`match_reason`、`notes`、`zero_hit`、`hint` |
| `archive_asset` | 读写（仅自己创建的资产） | 归档（软删除）：`status=archived`，对象与向量保留；主机可归档任意资产 |
| `restore_asset` | 读写（仅自己创建的资产） | 恢复归档资产为 `active`；主机可恢复任意资产 |
| `delete_asset` | **仅主机主人（本机回环）** | 彻底删除：资产必须已归档且提交 `confirm_asset_id=asset_id`；删除记录、标签、向量、FTS 与对象文件，不可恢复；局域网令牌调用返回 `FORBIDDEN`；Web UI 彻底删除走同一逻辑 |

- 已移除 / 不提供：`list_assets`（空查询 `search_assets` 代替）、`check_retrievable`（由 `get_asset` 的 `vector_status` 与 `search_assets` 验证代替）、建议/复核类工具、`record_usage` / `usage_stats` / `list_audit`（库端自动记使用；统计与审计仅在主机 Web UI）、批量更新工具（巡检由主机 Agent 逐条调用 `update_asset`）。
- 巡检：主机主人使用 Agent 通过本机回环 MCP 调 `search_assets`（空查询 + 过滤与分页）列出资产 → `get_asset` 检查字段 → 人确认后 `update_asset` 直接修改。
- 归属限制：写权限令牌只能修改/归档/恢复 `owner` 等于自身令牌名的资产；只读工具对所有有效令牌开放；`delete_asset` 仅本机回环主人可调用。

### 2.1 面向 Agent 的自描述与指南（不依赖 Skill，已确认）

目标：Agent 即使没有外部 Skill，仅凭 MCP 握手 `instructions`、工具描述、`get_contract` 指南和校验错误提示，也能完成高质量语义填写与入库。

- **服务端 `instructions`（`initialize` 返回，精炼约 ≤3KB）**：包含以下必读要点：
  1. 入库/查询前先调 `get_contract`（`section=all` 或分别取 guides/schemas/vocabulary）；词表仅供打标参考，不拦截、不自动改标签；
  2. 入库顺序：`find_duplicate` → `get_upload_url`（asset/preview/proxy）→ HTTP PUT 文件 → `create_asset` → `get_asset` 检查 `vector_status` 或用 `search_assets` 验证；
  3. 硬规则：`caption/description/tags` 必填与长度限制；视频必传 `preview_key` 与 `technical(duration,width,height)`；音频必传 `duration` 且 `voice` 必传 `transcript`；图片 `preview_key` 与 `transcript` 必须为空；禁止伪造 `asset_key`/哈希；
  4. 语义填写目标与标准：`description` 的目标不是还原原片，而是让 Agent 检索后做剪辑时**无需再抽帧或重新识别就能判断素材是什么、怎么拍、能怎么用**。首段约 100–200 字为检索摘要（主体 + 核心动作/状态 + 场景 + 关键属性 + 景别/风格/用途，进入文本向量）；后段补剪辑可用性信息（景别、构图、运镜、光线/色调、动作与时间变化、画面文字/水印/遮挡、声音类型、适合的段落/用途/情绪）及必要细节；只写看得见/听得到的事实，不编造不可见信息。`caption` 具体一句话；`tags` 3–8 个短分类词；`extra_keywords` 放同义词/品牌/细节；`attributes` 用稳定键值；`transcript` 保留原话；避免“素材/视频/好看”等空泛词；
  5. 校验失败按 `details.errors[]` 逐字段修正后重试，不重复提交同一非法 payload；命中归档资产返回 `duplicate_archived` 时不自动复活（按 03 §7.1 处理）。
- **工具自描述（`tools/list`）**：每个工具写清用途、权限、关键参数含义与约束、副作用（是否写库/申请上传/删除）、典型错误；参数 description 与 JSON Schema 均带约束和示例；只读/读写/仅主机在描述中写明。
- **`get_contract` 指南（单一真源 `contracts/guides/*.md`）**：
  - `ingest`（必读）：完整入库流程逐步说明；逐字段用途、必填、上下限、填写标准与正反例；按图片、视频、音频（bgm/voice/sfx）分别给出推荐字段组合与示例；**`description` 两层写法（首段检索摘要 + 后续剪辑可用性细节）与“检索后无需抽帧/重新检测即可判断素材内容与用法”的填写目标**；视频封面帧选择（最有代表性一帧，音频可选展示封面）；词表参考用法（分组、规范标签、别名、禁用词仅供自查）；`technical` 来源；错误码与修正闭环；重复与归档重复处理；入库后用 `get_asset` / `search_assets` 验证的方法。
  - `search`：自然语言与标签/过滤写法、空查询列表与分页、`match_reason`/`notes`/`zero_hit` 解读、各检索路适用场景、下载流程。
  - `inspect`：主机巡检流程（`search_assets` 空查询翻页 → `get_asset` → 人确认 → `update_asset`）。
  - `get_contract` 支持 `section=guides`、`names=[...]` 限定；`section=all` 返回指南名称与摘要，不返回全文以控制上下文；指南、Schema、词表均带版本号。
- **校验错误可操作**：`details.errors[]` 逐字段返回 `{field, code, message, hint}`，`hint` 写清期望（长度范围、缺失字段示例、该 `media_type`/`category` 的必填项）；错误顶层附 `guide: "ingest"` 与 `contract_hint`；禁止返回堆栈或含糊的“参数错误”。
- **契约测试约束**：`verify.py` 检查指南文件存在且覆盖全部必填字段、各媒体模板、正反例与错误恢复说明；`tools/list` 描述与 `instructions` 非空且包含关键流程要点；指南示例能通过 Schema 校验（07 §1 契约测试）。

## 3. CLI `cubby`

安装后命令入口为 `cubby`（`python -m cubby_library` 等价）。所有命令支持 `--home <path>`（覆盖 `CUBBY_HOME`，默认程序/安装包同级）；除 `serve`、`desktop` 与 `doctor` 外，远程调用支持 `--server http://<host>:8765` 与 `--token <token>`（远程需提供令牌，回环可免）。令牌管理统一在本机 Web UI 的“令牌管理”页完成，CLI 不提供令牌管理命令。

| 命令 | 作用与行为 |
| --- | --- |
| `cubby serve` | 启动服务（等价双击启动脚本的核心）：参数 `--host/--port/--file-port/--no-browser`；未指定时读 `config/cubby.json` 与环境变量；启动后打印本机/局域网地址与文件通道状态 |
| `cubby desktop` | 桌面应用模式：后台启动主服务与文件通道，用本机 Edge/Chrome 的应用窗口（`--app` 模式、独立 profile）打开 Web UI；窗口关闭即优雅停止服务，最小化到任务栏则服务继续运行。参数 `--home/--host/--port/--file-port`，沿用配置与优先级，不自动打开外部浏览器；窗口固定访问本机回环 `http://127.0.0.1:<port>/`（主人免登录），是否对局域网开放仍由 `server.host` 决定，局域网访问方式与 `serve` 相同（`http://<主机IP>:<port>/`、`/mcp`）。检测到同端口已有 Cubby 在运行时提示不重复启动；无可用浏览器时中文报错；运行中收到模式切换命令时原地重启服务并保持窗口打开 |
| `cubby start [--mode local\|lan] [--port <n>] [--file-port <n>] [--timeout <秒>] [--json]` | Agent 后台启动入口：以分离进程启动 `python -m cubby_library desktop --home <home>`（Windows 优先 `pythonw.exe`）并等待 `/health` 就绪；`--mode` 先写入配置 `server.host`（local→`127.0.0.1`，lan→`0.0.0.0`）；已运行同模式只输出状态（JSON 含 `already_running: true`），指定不同模式时经回环 `POST /api/server/mode` 原地切换（`switched_mode: true`）；超时或进程提前退出返回非 0 并输出中文错误 |
| `cubby stop [--timeout <秒>] [--json]` | 经回环 `POST /api/server/shutdown` 优雅停止正在运行的服务并等待健康检查消失；未运行时直接成功（JSON `stopped: false`）；超时返回非 0 |
| `cubby status [--json]` | 汇总 `<home>/data/instance.json` 与健康探测，输出运行状态、模式、监听地址、本机/局域网访问地址、MCP 端点、PID、启动时间与运行根；未运行时输出配置模式与端口 |
| `cubby restart [--mode local\|lan] [--port <n>] [--file-port <n>] [--timeout <秒>] [--json]` | 先经 `cubby stop` 的方式优雅停止（若在运行），再按 `cubby start` 方式启动，可同时切换模式 |
| `cubby mode <local\|lan> [--timeout <秒>] [--json]` | 切换本机/局域网模式：服务运行中时经 `POST /api/server/mode` 原地重启并等待新模式生效（WebUI 窗口保持打开，同模式 `changed: false` 不重启）；未运行时只写入 `config/cubby.json` 的 `server.host`，下次启动生效（`restarted: false`） |
| `cubby models pull [text\|image\|all] [--from <本地目录>]` | 拉取文本/图像 ONNX 模型：在线下载或从本地齐备目录拷贝；先落临时目录、校验必需文件与 ONNX 可加载后再原子移入 `models/<name>/`；失败不改动已有模型 |
| `cubby doctor` | 自检并输出中文清单：Python 版本、依赖、`data/`/`config/` 可写性、端口占用、模型可用性；关键项全过退出码 0，否则非 0 |
| `cubby upload <file>` | 上传并入库：自动识别/指定 `--media-type`，计算 sha256 先查重；无重复则申请 URL 上传原文件（及视频必传 `--preview <file>`、可选 `--proxy <file>`），最后提交 `create_asset`。元数据参数：`--caption`（必填）、`--description`（必填）、`--tags a,b`（必填）、`--extra-keywords a,b`、`--attributes k=v`（可重复）、`--category`、`--transcript-file <file>`、`--duration`/`--width`/`--height`（视频必传全部、音频必传 duration）、`--batch-id`（`owner` 由令牌名称自动写入，不接受手工指定）；输出入库结果摘要或 `--json` 原始响应 |
| `cubby download <asset_id> [-o <文件>] [--variant original\|preview\|proxy] [--force]` | 调 `get_download_url` 后从文件通道流式下载；目标文件已存在时默认拒绝覆盖 |

- CLI 不是第二套业务逻辑：`upload`/`download` 内部通过 MCP 工具（`find_duplicate`、`get_upload_url`、`create_asset`、`get_download_url`）与签名文件通道完成，校验与落库仍由服务端唯一实现。
- Agent 控制命令（`start/stop/status/restart/mode`）只通过本机回环 REST 或实例记录 `<home>/data/instance.json` 工作，不直接读写数据库；`start` 启动的桌面进程关闭 WebUI 窗口即停止服务，`stop` 与 `mode` 在本机服务运行时作用于同一进程，窗口保持打开。
- 需要人工批量入库时使用 `cubby upload`；Agent 入库走 MCP 工具。Web UI 不提供上传入口（见 02 与 §5）。

## 4. REST `/api/*`（已确认）

- 用途：内置 Web UI 与浏览器访问；字段与校验复用 `contracts/schema` 与服务层，不写第二套逻辑；不提供上传、建议/复核与账号体系。
- 鉴权：本机回环免令牌（主人）；局域网 `/api/*` 接受 Bearer 或 HttpOnly Cookie `cubby_session`；公开端点仅 `/`、`/api/config`、`/api/login`、`/api/logout`。错误统一为 03 §5 错误对象。

| 组 | 端点 | 权限 | 说明 |
| --- | --- | --- | --- |
| 公开 | `GET /`（静态 Web UI）、`GET /api/config` | 公开 | `config` 只返回库名、版本等基础信息，不泄漏真实路径与密钥 |
| 会话 | `POST /api/login`、`POST /api/logout` | 公开 | 用令牌换取或清除 `cubby_session` Cookie（局域网需要；回环免登录）；登录失败限流 |
| 浏览 | `GET /api/assets` | 读 | 资产列表 + 搜索：支持 `q`、`media_type`、`category`、`tags`、`exclude_tags`、`status`、`owner`、`batch_id`、`duration_min/max`、分页与排序；返回结构同 MCP `search_assets`；空 `q` 即列表 |
| 详情 | `GET /api/assets/{asset_id}` | 读 | 单条完整字段 + `vector_status` |
| 媒体 | `GET /api/assets/{asset_id}/media?variant=original\|preview\|proxy` | 读 | 流式返回，支持 Range；`original` 为默认；按资产实际存在的对象返回 |
| 编辑 | `PATCH /api/assets/{asset_id}` | 写（仅自己创建的资产；主机任意） | 修改可写字段，走同一套严格校验、FTS/向量重算与 `if_revision` |
| 归档 | `POST /api/assets/{asset_id}/archive`、`POST /api/assets/{asset_id}/restore` | 写（仅自己创建的资产；主机任意） | 对应 `archive_asset` / `restore_asset` |
| 彻底删除 | `POST /api/assets/{asset_id}/purge` | 仅主机 | 资产必须已归档并提交 `confirm_asset_id=asset_id`；局域网令牌返回 `FORBIDDEN` |
| 健康度 | `GET /api/health` | 读 | 同 `library_health`：资产/存储统计、模型与向量状态、待补/失败数量、是否配置词表 |
| 标签统计 | `GET /api/tags` | 读 | 筛选栏与标签统计（标签、数量） |
| 词表 | `GET /api/vocabulary`（读）、`PUT /api/vocabulary`（仅主机） | 读 / 仅主机 | 读词表供界面展示；写词表校验后写回、递增版本并写审计 `vocabulary.update` |
| 审计 / 用量 | `GET /api/audit`、`GET /api/usage` | 仅主机 | 治理页查看；用量默认近 90 天 |
| 令牌管理 | `GET/POST /api/tokens`、`PATCH/DELETE /api/tokens/{token_id}`、`POST /api/tokens/{token_id}/reset` | 仅主机 | 本机令牌管理页；令牌明文仅在此组接口返回，不写日志 |
| 向量 | `POST /api/vector/reindex` | 仅主机 | 触发缺失/失败向量重算；不接受指定模型之外的参数；模型缺失返回 503 `MODEL_UNAVAILABLE` |
| 服务控制 | `GET /api/server/status`、`POST /api/server/mode`、`POST /api/server/shutdown` | 仅主机 | 仅本机回环主人可调用（局域网令牌返回 `FORBIDDEN`，未登录 401）。`status` 返回当前模式、监听地址、本机/局域网访问地址与本机 MCP 端点；`mode` 请求体 `{"mode":"local"\|"lan"}`，校验后写入 `config/cubby.json` 的 `server.host` 并记审计 `server.mode`，运行中且模式变化时经控制通道原地重启（响应含 `changed`、`restarting`），同模式 `changed=false` 不重启；`shutdown` 请求优雅停止服务（运行中的 desktop/serve 有控制通道），当前运行方式无控制通道时返回 503 `RUNTIME_UNAVAILABLE` |

- 浏览器媒体预览直接走 `/api/assets/{id}/media`，不经过 8766 签名通道；8766 仅用于 MCP/CLI 的上传与下载。
- 权限与界面联动：只读令牌登录时所有写按钮禁用；读写令牌只能编辑/归档/恢复自己创建的素材；本机主人全部可用（见 06 §3）。

## 5. Web UI 页面规格（已确认）

- **形态**：单文件原生 HTML/CSS/JS（内嵌，无 CDN、无外部字体/脚本/构建），桌面优先、中文界面；用户内容一律按纯文本渲染（`textContent`），不解析 Markdown/HTML；CSP 禁止外链脚本与内联注入。
- **身份**：回环自动主人模式免登录；局域网未登录先显示登录页，输入令牌换 `cubby_session` Cookie；顶部状态栏显示当前身份（`主人` / `只读：令牌名` / `读写：令牌名`）、访问地址与退出登录。
- **不做**：上传入口、建议/复核、非主机的彻底删除、多账号注册、停止服务按钮（人关闭 WebUI 窗口即停止服务）。

| 页面 / 区域 | 可见范围 | 内容与交互 |
| --- | --- | --- |
| 登录页 | 局域网未登录时 | 输入令牌登录（`POST /api/login`）；失败显示统一错误与限流提示；回环主人跳过 |
| 素材库（主页） | 所有登录用户 | 搜索框（自然语言/关键词）+ 过滤：`media_type`、`category`、`tags`、`owner`、`batch_id`、时长、状态（活跃/已归档）；网格/列表切换与分页；卡片：图片用原图、视频用 `preview`（无则占位）、音频用封面或默认图标；结果展示命中原因（`match_reason` 摘要）、`notes` 降级提示、零命中 `hint`；条件全部映射 `GET /api/assets` |
| 素材详情 | 所有登录用户 | 播放器/预览（`/api/assets/{id}/media`，支持 Range；有 `proxy` 时可切换）、全部语义字段、技术信息、`owner`、`batch_id`、`vector_status`；按钮按权限显示：编辑、归档/恢复；已归档且主机身份显示“彻底删除”（需二次确认 `asset_id`） |
| 归档视图 | 所有登录用户 | 不单独建页，素材库状态筛选切到“已归档”即可；写令牌可恢复自己创建的资产，主机可恢复/彻底删除任意归档资产 |
| 健康度 / 总览 | 只读/读写令牌可见健康度；重算按钮仅主机 | 资产总数与分类分布、存储占用、模型可用状态与缺失时的补齐命令、向量待补/失败数量、是否配置词表提示；主机显示“重算向量”按钮（`POST /api/vector/reindex`） |
| 词表 | 仅主机（本机回环） | 查看/编辑分组与标签、别名、禁用词；保存走同一校验并递增版本 |
| 审计 / 用量 | 仅主机 | 审计列表（时间、操作者、动作、资产、字段摘要；按动作/时间筛选）；用量统计（近 90 天入库/搜索/下载数量与分布） |
| 令牌管理 | 仅主机（本机回环） | 令牌列表（名称、权限、启用状态、创建与最近使用时间）；创建/改名/改权限/停用/启用/重置/删除；每个令牌可一键“复制 MCP 配置”（含局域网地址、`/mcp` 与 Bearer 令牌）发给同事或 Agent；令牌明文仅本机此页可见、不写日志 |
| 服务设置 | 仅主机（本机回环） | 显示当前运行模式（仅本机模式 / 局域网模式）、本机访问地址、本机 MCP 端点、局域网访问地址列表（逐项一键复制）；提供“切换为局域网模式 / 切换为仅本机模式”按钮（确认后 `POST /api/server/mode`，轮询 `GET /api/server/status` 等待服务原地重启，15 秒超时提示）；不提供关闭服务按钮，人关闭 WebUI 窗口即停止服务 |

- **编辑体验**：表单字段与校验错误（`details.errors[]`）逐字段展示，错误提示来自服务端单一校验实现；提交保存时带 `if_revision` 防止并发覆盖；`vector_status` 为 `pending` 显示“向量计算中”，`failed` 显示“向量计算失败”，不阻断素材浏览与全文检索。
- **媒体播放**：图片/音频/视频均经 `/api/assets/{id}/media`；原文件浏览器无法播放时，若存在 `proxy_key` 自动提供代理切换；不存在则显示“无浏览器可播代理”提示，不自动转码。
- **一键复制 MCP 配置**：内容为服务地址、`/mcp` 路径、`Authorization: Bearer <token>` 及“先调用 `get_contract` 获取最新词表与指南”的提示文本；复制内容不含任何本机文件路径。

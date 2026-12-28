# 04 接口与 Web UI

> 本文是 Cubby 的设计规格：接口与 Web UI（v0.3.0）：服务端口与文件通道、MCP 工具集、REST 端点、CLI、Web UI 页面规格。变更时同步更新本文档并追加决策记录。
> 字段级 schema 在 `contracts/schema/*.json`（见 03 §5）；本文定义接口语义、工具/端点清单与页面规格。

## 1. 服务与端口

默认端口按环境取值：正式环境（`prod`，未设置 `CUBBY_ENV` 时默认）主服务 `8765`、文件通道 `8766`；开发环境（`CUBBY_ENV=dev`）主服务 `8865`、文件通道 `8866`，两者可同时运行。下表以正式环境为例。

| 端口 | 服务 | 路径 |
| --- | --- | --- |
| 8765（`server.port`，开发环境默认 8865） | MCP `streamable-http` + REST + Web UI | `/mcp`、`/api/*`、`/`（内嵌静态页）、`/logo.png`、`/favicon.png`、`/favicon.ico`（公开品牌图标） |
| 8766（`server.file_port`，开发环境默认 8866） | 文件通道 + 健康检查 | `PUT /upload/<token>`、`GET /download/<token>`、`GET /health` |

- 两个端口监听地址与主服务配置一致（本机模式 `127.0.0.1`，局域网模式 `0.0.0.0`）。运行中的服务可由本机 Web UI 在线切换本机/局域网模式：主服务与文件通道一起重新绑定监听地址并持久化 `config/cubby.json` 的 `server.host`，失败自动回滚（详见 03 §3、§6 与 D-075）；CLI 启动时显式 `--host` / `CUBBY_HOST` 优先于配置文件。
- 返回给调用方的文件通道 URL 主机：默认取请求中校验过的 `Host` 头；配置 `server.public_host` 存在时以配置为准（NAT/反向代理场景）。`public_host` 格式须为 `host[:port]` 或 `http(s)://host[:port]`（可带路径，不含用户名密码、查询串与片段），非法值在加载配置时返回 `CONFIG_ERROR`（`server.public_host` / `invalid`）。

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
5. 调 MCP `create_asset` 提交元数据与对象 key；库端复算 `file_hash`，命中既有资产则返回既有资产（`duplicate=true, idempotent=true`）并清理本次上传且未被引用的对象；命中归档资产时同样返回并在 `notes` 标 `duplicate_archived`（不自动恢复，可 `restore_asset` 后再 `update_asset`，或由主机主人在 Web UI 彻底删除后重传）；成功后触发向量任务。对新建资产，响应顶层带 `near_duplicates` 数组（精确重复时为空），列出同媒体类型中感知哈希汉明距离 ≤12 的既有图片/视频（最多 5 条，含 `asset_id`、`caption`、`media_type`、`status`、`distance`、`similarity`），仅提示不阻止创建，也不自动合并。创建、重复与修改响应顶层均带 `quality_warnings`（非阻断，见 03 §7.1）：提示描述偏短、标签少于 3 个、缺少 `extra_keywords` 或 `attributes`。
6. 下载：调 MCP `get_download_url`（`variant=original|preview|proxy`）取签名 `GET /download/<token>` 地址，或由 `cubby download` 完成。
7. 彻底删除仅主机主人可执行：先将资产归档，再通过 MCP `delete_asset`（携带内置「本机」主人令牌）或 Web UI（REST `POST /api/assets/{asset_id}/purge`，仅主机主人）提交 `confirm_asset_id` 二次确认后彻底删除；其他令牌调用均返回 `FORBIDDEN`。

- 权限：申请上传签名 URL 需要 `write` 权限令牌；申请下载签名 URL 需要 `read` 及以上权限令牌；读写令牌只能修改/归档/恢复 `owner` 等于自身令牌名的资产；词表编辑、令牌管理、审计查看、彻底删除仅主机主人（持内置「本机」主人令牌）可做，其他令牌访问返回 `FORBIDDEN`（令牌权限见 03 §6 与 06 §3）。
- **查重为强制去重**：`file_hash` 全局唯一，同一内容只允许存在一条资产；重复入库返回既有资产，不新建记录。`find_duplicate` 仅做 `file_hash`/`asset_key` 精确查重；感知哈希近重复提示见 03 §2.4 与 `create_asset` 的 `near_duplicates`。
- **预览与代理全部由调用方提供**：调用方/CLI 用 `purpose=preview`（视频/音频封面图）与 `purpose=proxy`（浏览器可播视频/音频）上传；库端不生成缩略图、不抽帧、不转码；图片在 Web UI 直接使用原图。

## 2. MCP 工具集（14 个）

- 传输：`streamable-http`，路径 `/mcp`，与 REST / Web UI 共用主服务端口（正式环境默认 8765，开发环境默认 8865）。
- 鉴权：不再按来源 IP 免令牌；`/mcp` 只认 `Authorization: Bearer <token>`（不接受 Cookie）。本机 MCP/CLI 使用内置「本机」主人令牌获得主人权限（`desktop`/`serve` 启动时自动注入桌面窗口；令牌管理页「本机主人」卡片可复制本机 MCP 配置）；按令牌权限与资产归属判定。
- 契约来源：`get_contract` 是 Agent 获取词表、JSON Schema 与执行指南的唯一来源；工具入参出参与 `contracts/schema/*.json` 一致；错误统一为 `{error:{code,message,hint,details}}`（03 §5）。

| 工具 | 权限 | 作用与关键行为 |
| --- | --- | --- |
| `get_contract` | 只读 | 取契约：`section=vocabulary` / `schemas` / `guides` / `all`；Agent 入库前调用 |
| `library_health` | 只读 | 只读健康度：资产统计、模型与向量状态、待补/失败数量、存储占用、是否配置词表（06 §5） |
| `update_vocabulary` | **仅主机主人（持主人令牌）** | 整体写回词表（`version`/`groups`/`aliases`/`forbidden`，入参出参同 `vocabulary.json`）：先 `get_contract(section=vocabulary)` 读取当前词表与版本，提交后以当前版本 +1 递增并写审计 `vocabulary.update`，返回保存后的完整词表；字段错误 `INVALID_ARGUMENT` + `details.errors`（`guide="vocabulary"`）；其他令牌调用 `FORBIDDEN`（`details.reason="host_only"`）；与 Web UI 词表页、`PUT /api/vocabulary` 共用同一服务逻辑 |
| `find_duplicate` | 只读 | 按 `file_hash` / `asset_key` 查重（仅精确匹配），返回命中资产（含 `status` 与 `asset_id`），不写库 |
| `get_upload_url` | 读写 | 申请 `purpose=asset\|preview\|proxy` 的限时上传 URL 与对象 key；需写权限 |
| `get_download_url` | 只读 | 按 `variant=original\|preview\|proxy` 申请限时下载 URL；需读权限 |
| `create_asset` | 读写 | 按 03 §7.1 严格校验创建资产，写 FTS、感知哈希并触发向量任务；返回完整资产、`vector_status` 与顶层 `near_duplicates`（最多 5 条感知哈希近重复提示，不阻止创建）、`quality_warnings`（泛化检索质量软提示，非阻断） |
| `get_asset` | 只读 | 返回单条资产完整字段 + `vector_status`（`text`/`image`：`pending\|ready\|failed\|unavailable`） |
| `update_asset` | 读写（仅自己创建的资产） | 按 03 §7.2 修改可写字段（支持 `if_revision`）；返回更新后资产并附带顶层 `quality_warnings` 软提示；主机可改任意资产；越权 `FORBIDDEN` |
| `search_assets` | 只读 | 四路召回 + 候选融合 + 相关度准入门槛（05 §3.5，默认排序器由代码常量按 D-100 CV 门禁决定）+ 重排（05 §3.4）；**空查询 + 过滤/分页即资产列表**；显式过滤参数始终硬过滤且不被查询文字改写；**17 个入参** Schema 全部带 `description` 与 `examples`（明确 `tags` 为精确 AND，拿不准标签名应写进 `query`；含 D-100 可选 `diversity`，枚举 `off`/`light`、默认 `off`，仅 `sort=relevance` 且非空查询时对前 50 已准入候选做 MMR 轻度打散，不改 `total`/`weak_items`、跨页无重漏；含 D-102 新增可选 `query_variants`（≤4 个显式同义变体，原词保留一次批量编码）、`exclude_terms`（≤20 个显式负向词准入阻断，非 SQL 硬过滤、不进 `weak_items`）与 `exclude_asset_ids`（≤200 个指定资产 ID 候选范围 SQL 下推排除，空查询也生效、不归档素材），规则见 05 §3.9）；不暴露内部排序器选择参数；返回 `items`、`total`（通过门槛的结果数）、`match_reason`、`notes`、`zero_hit`、`hint`、`weak_items`（零命中弱相关参考，最多 5 条、按语义接近度降序，不计入 `total`/`zero_hit`），文本/列表响应另附 `zero_hit_stage` 与 `stage_counts`（05 §3.6） |
| `search_by_image` | 只读 | 传图搜图（05 §3.7，D-095 建立、D-102 修订）：`image_key` 必填，指向先用 `get_upload_url(purpose=preview, mime=image/*)` 上传的查询图片（`previews/` key，≤10 MB、≤4000 万像素，JPEG/PNG/WebP）；查询图不入库。支持与 `search_assets` 相同的硬过滤与 `limit/offset`，可选 `match_mode`（枚举 `similar_scene`/`near_duplicate`，默认 `similar_scene`），不支持 `query`/`sort`/`diversity`/`query_variants`/`exclude_terms`/`exclude_asset_ids`（MCP 入参 Schema 移除这些键并由 `additionalProperties=false` 拒绝，REST 传非 `off` 的 `diversity` 或非空其它禁用参数报 `INVALID_ARGUMENT`）；用图像模型视觉塔编码查询图，与库内图片/视频封面图像向量做余弦相似度：`similar_scene`（默认）门槛 `chinese-clip-vit-b16` 0.83 找同场景/同构图，`near_duplicate` 保留 D-095 原 0.90 严门槛找近似同款；结果固定按相似度降序；音频不参与；返回结构同 `search_assets`（`weak_items` 恒为空数组），`match_reason.routes=["visual"]`、`visual_sim` 为真实画面余弦相似度；模型不可用/编码失败返回零命中与 `visual: unavailable`。不写库（仅记用量），查询图片对象按孤儿宽限期回收 |
| `archive_asset` | 读写（仅自己创建的资产） | 归档（软删除）：`status=archived`，对象与向量保留；主机可归档任意资产 |
| `restore_asset` | 读写（仅自己创建的资产） | 恢复归档资产为 `active`；主机可恢复任意资产 |
| `delete_asset` | **仅主机主人（持主人令牌）** | 彻底删除：资产必须已归档且提交 `confirm_asset_id=asset_id`；删除记录、标签、向量、FTS 与对象文件，不可恢复；其他令牌调用返回 `FORBIDDEN`；Web UI 彻底删除走同一逻辑 |

- 已移除 / 不提供：`list_assets`（空查询 `search_assets` 代替）、`check_retrievable`（由 `get_asset` 的 `vector_status` 与 `search_assets` 验证代替）、建议/复核类工具、`record_usage` / `usage_stats` / `list_audit`（库端自动记使用；统计与审计仅在主机 Web UI）、批量更新工具（巡检由主机 Agent 逐条调用 `update_asset`）。
- 巡检：主机主人使用 Agent（通过内置「本机」主人令牌连接本机 MCP）调 `search_assets`（空查询 + 过滤与分页）列出资产 → `get_asset` 检查字段 → 人确认后 `update_asset` 直接修改。
- 归属限制：写权限令牌只能修改/归档/恢复 `owner` 等于自身令牌名的资产；只读工具对所有有效令牌开放；`delete_asset` 与 `update_vocabulary` 仅主机主人（持内置主人令牌）可调用。

### 2.1 面向 Agent 的自描述与指南（不依赖 Skill）

目标：Agent 即使没有外部 Skill，仅凭 MCP 握手 `instructions`、工具描述、`get_contract` 指南和校验错误提示，也能完成高质量语义填写与入库。

- **服务端 `instructions`（`initialize` 返回，精炼约 ≤3KB）**：包含以下必读要点：
  1. 入库/查询前先调 `get_contract`：`section=all` 只返回指南摘要、Schemas 与词表（**不含指南正文**），因此入库前必须调 `get_contract(section="guides", names=["ingest"])`、检索/传图搜图前必须调 `get_contract(section="guides", names=["search"])` 拉取指南全文，或按需取 `schemas`/`vocabulary`；词表供打标与检索参考，不拦截、不自动改标签；检索时 `aliases` 保留原查询并补充规范词变体一起检索（加法扩展，不改写硬过滤）；
  2. 入库顺序：`find_duplicate` → `get_upload_url`（asset/preview/proxy）→ HTTP PUT 文件 → `create_asset` → `get_asset` 检查 `vector_status` 并按大类别/子类/场景动作/用途口语四类查询自测；传图搜图先 `get_upload_url(purpose=preview, mime=image/*)` 上传查询图，再 `search_by_image(image_key)`（默认 `match_mode="similar_scene"` 找同场景/构图，找近似克隆同款传 `near_duplicate`）；`search_assets` 零命中时先按 `zero_hit_stage` 区分：筛选池空才减硬过滤，召回/门槛问题优先带 2–3 个 `query_variants` 或搭配 `exclude_asset_ids`/`exclude_terms` 做一次受控重试；`quality_warnings` 为泛化检索质量软提示，非阻断，按 `code` 补齐字段；
  3. 硬规则：`caption/description/tags` 必填与长度限制；视频必传 `preview_key` 与 `technical(duration,width,height)`；音频必传 `duration` 且 `voice` 必传 `transcript`；图片 `preview_key` 与 `transcript` 必须为空；禁止伪造 `asset_key`/哈希；
  4. 语义填写目标与标准：`description` 的目标不是还原原片，而是让 Agent 检索后做剪辑时**无需再抽帧或重新识别就能判断素材是什么、怎么拍、能怎么用**。首段约 100–200 字为检索摘要（主体 + 核心动作/状态 + 场景 + 关键属性 + 景别/风格/用途，进入文本向量）；后段补剪辑可用性信息（景别、构图、运镜、光线/色调、动作与时间变化、画面文字/水印/遮挡、声音类型、适合的段落/用途/情绪）及必要细节；只写看得见/听得到的事实，不编造不可见信息。**泛化检索视角（D-096）**：词表只是业务参考，入库时须覆盖主体（具体词 + 上位类别 + 同义词/口语词 + 常见英文词）、场景、动作、用途与用户可能的口语说法；`caption` 具体一句话；`tags` 3–8 个短分类词（大类 + 子类 + 场景）；`extra_keywords` 放同义词/上位词/口语词/英文词/细节并重要词放前；`attributes` 用稳定键记录主体/场景/动作/景别/用途；`transcript` 保留原话；避免“素材/视频/好看”等空泛词；
  5. 校验失败按 `details.errors[]` 逐字段修正后重试，不重复提交同一非法 payload；命中归档资产返回 `duplicate_archived` 时不自动复活（按 03 §7.1 处理）。
  6. 检索结果与零命中：`search_assets` 文本查询零命中时 `weak_items`（最多 5 条、不计入 `total`/`zero_hit`）只是被门槛拒绝的弱相关参考，不是正常命中；先看 `zero_hit_stage`：`hard_filter_empty` 才建议减少显式过滤条件，`admission_rejected`/`no_candidate` 优先换同义词或口语说法重试（不盲改用户标签）；传图搜图不做弱兜底。
  7. 词表维护（仅主机主人）：先 `get_contract(section=vocabulary)` 读取当前词表与版本，修改后调用 `update_vocabulary` 完整提交 `version`/`groups`/`aliases`/`forbidden`（整体替换，未提交条目会被移除），服务端递增版本并写审计 `vocabulary.update`；规则与流程见 `vocabulary` 指南。
- **工具自描述（`tools/list`）**：每个工具写清用途、权限、关键参数含义与约束、副作用（是否写库/申请上传/删除）、典型错误；参数 description 与 JSON Schema 均带约束和示例；只读/读写/仅主机在描述中写明。
- **`get_contract` 指南（单一真源 `contracts/guides/*.md`）**：
  - `ingest`（必读）：完整入库流程逐步说明；逐字段用途、必填、上下限、填写标准与正反例；泛化检索写法与机器人/科技类模板（D-096）；按图片、视频、音频（bgm/voice/sfx）分别给出推荐字段组合与示例；**`description` 两层写法（首段检索摘要 + 后续剪辑可用性细节）与“检索后无需抽帧/重新检测即可判断素材内容与用法”的填写目标**；视频封面帧选择（最有代表性一帧，音频可选展示封面）；词表参考用法（分组、规范标签、别名、禁用词仅供自查）；`technical` 来源；错误码与修正闭环；重复与归档重复处理；`quality_warnings` 软提示与入库后四类泛化查询自测方法。
  - `search`：自然语言与标签/过滤写法、传图搜图、空查询列表与分页、`match_reason`/`notes`/`zero_hit`/`weak_items` 解读、各检索路适用场景、下载流程。
  - `inspect`：主机巡检流程（`search_assets` 空查询翻页 → `get_asset` 与泛化查询自测 → 人确认 → `update_asset` 并查看 `quality_warnings`）。
  - `vocabulary`：主机词表维护——`get_contract(section=vocabulary)` 读取当前词表 → 修改 → `update_vocabulary` 整体写回（字段上限、唯一性与单层别名校验、示例、错误处理、版本递增与审计）。
  - `get_contract` 支持 `section=guides`、`names=[...]` 限定；`section=all` 返回指南名称与摘要，不返回全文以控制上下文；指南、Schema、词表均带版本号。
- **校验错误可操作**：`details.errors[]` 逐字段返回 `{field, code, message, hint}`，`hint` 写清期望（长度范围、缺失字段示例、该 `media_type`/`category` 的必填项）；错误顶层附 `guide`（入库为 `ingest`、词表为 `vocabulary`、检索为 `search`）与 `contract_hint`；禁止返回堆栈或含糊的“参数错误”。
- **契约测试约束**：`verify.py` 检查指南文件存在且覆盖全部必填字段、各媒体模板、正反例与错误恢复说明；`tools/list` 描述与 `instructions` 非空且包含关键流程要点；指南示例能通过 Schema 校验（07 §1 契约测试）。

## 3. CLI `cubby`

安装后命令入口为 `cubby`（`python -m cubby_library` 等价）；正式环境由 pipx/独立 venv 提供，开发环境在仓库 `.venv` 中 editable 安装，具体解析到哪套由当前终端 `PATH` 决定。`CUBBY_ENV`（`prod|dev`，未设置默认 `prod`）选择当前环境：决定数据目录指针（`home.json` 或 `home-dev.json`）、默认端口与默认配置，不写入 `config/cubby.json`，非法值报 `CONFIG_ERROR`。需要数据目录的命令均支持 `--home <path>` 单次覆盖（不修改已保存值）；未指定时使用当前环境通过 `cubby home set <目录>` 持久保存的数据目录，未设置则报错并引导先询问用户再执行 `cubby home set <目录>`，不设隐式默认目录，也不回退到其他环境的指针。开发终端由 `scripts/dev-shell.*` 激活 `.venv` 并设置 `CUBBY_ENV=dev`。除 `serve`、`desktop` 与 `doctor` 外，远程调用支持 `--server http://<host>:8765` 与 `--token <token>`（显式指定 `--server` 时不需要本地数据目录，只连接指定地址且不自动附带本机主人令牌；远程需提供令牌；未显式指定 `--server` 时连接本机配置的 `server.host`/`server.port`，`0.0.0.0`/`::` 通配监听回退 `127.0.0.1`、IPv6 加方括号，且未给 `--token` 时自动读取本地数据目录中内置「本机」主人令牌作为凭证）。令牌管理统一在本机 Web UI 的“令牌管理”页完成，CLI 不提供令牌管理命令。

| 命令 | 作用与行为 |
| --- | --- |
| `cubby home set <目录>` | 校验并创建数据目录及 `data/ config/ logs/ models/`，按当前环境原子写入目录指针（正式 `home.json`、开发 `home-dev.json`，仅路径字符串）；用户未指定前不设默认目录 |
| `cubby home show [--home <目录>] [--json]` | 显示当前环境（`environment`）、生效数据目录、来源（`--home` 或已保存）与配置文件位置；未设置时退出码非 0 并提示先执行 `cubby home set <目录>`；已保存目录损坏/不存在/不可写时明确报错不 fallback |
| `cubby serve` | 启动服务：参数 `--home/--host/--port/--file-port/--no-browser`；未指定时读当前环境数据目录下 `config/cubby.json` 与 `CUBBY_*` 环境变量，优先级 CLI > `CUBBY_*` > 文件 > 当前环境默认值；启动后打印本机/局域网地址与文件通道状态；运行中可由本机 Web UI 在线切换本机/局域网模式（同步重启主服务与文件通道，失败回滚并保留原服务） |
| `cubby desktop` / `cubbyw` | 桌面应用模式：后台启动主服务与文件通道，用本机 Edge/Chrome 的应用窗口（`--app` 模式、独立 profile）打开 Web UI；窗口关闭即优雅停止服务，最小化到任务栏则服务继续运行。Windows 上 `cubby desktop` 的终端入口先转交同环境 `pythonw -m cubby_library desktop`（`CREATE_NO_WINDOW`）并立即返回，不保留黑色控制台窗；标准安装同时生成 GUI 子系统入口 `cubbyw`（等价于 `cubbyw desktop` / `cubby desktop`，参数一致），pipx 只暴露 console script 时直接使用 `cubby desktop` 即可。参数 `--home/--host/--port/--file-port`，沿用配置与优先级，不自动打开外部浏览器；窗口固定访问本机回环 `http://127.0.0.1:<port>/#host-token=<主人令牌>`，`--app` 窗口启动时读取 URL fragment 中的主人令牌换取会话 Cookie 自动登录主人身份并清除地址栏 hash（fragment 不进入请求日志与 Referer）；手动在普通浏览器打开 `http://127.0.0.1:<port>/` 未登录时显示登录页，可粘贴已保存的普通令牌登录；需要主机身份时请使用 `cubby desktop`、`cubbyw` 或 `cubby serve` 自动打开的窗口（`#host-token=` fragment），令牌明文不再长期展示。支持在 Web UI 在线切换本机/局域网模式，监听地址变化时主服务与文件通道一起重启并持久化配置；检测到同端口已有 Cubby 在运行时提示不重复启动；无可用浏览器时中文报错 |
| `cubby models pull [text\|image\|all\|<模型名>] [--from <本地目录>]` | 拉取模型（默认 `all`）：`text` / `image` / `all` 解析为当前配置的模型名，`<模型名>` 按内置注册表或 `models/<模型名>/model.json` 解析；在线下载或从本地齐备目录拷贝，按模型卡校验必需文件 / JSON / ONNX 可加载后原子移入 `models/<模型名>/`，失败不改动已有模型；重复拉取校验通过即跳过 |
| `cubby models list [--json]` | 列出内置模型与 `models/` 下带 `model.json` 的自定义模型：模态、架构、维度、`max_tokens`、`pooling`、是否内置 / 已安装 / 当前使用、是否支持在线拉取与说明；非法模型卡显示原因 |
| `cubby doctor` | 自检并输出中文清单：Python 版本、依赖、`data/`/`config/` 可写性、端口占用、模型可用性；关键项全过退出码 0，否则非 0 |
| `cubby upload <file>` | 上传并入库：自动识别/指定 `--media-type`，计算 sha256 先查重；无重复则申请 URL 上传原文件（及视频必传 `--preview <file>`、可选 `--proxy <file>`），最后提交 `create_asset`。元数据参数：`--caption`（必填）、`--description`（必填）、`--tags a,b`（必填）、`--extra-keywords a,b`、`--attributes k=v`（可重复）、`--category`、`--transcript-file <file>`、`--duration`/`--width`/`--height`（视频必传全部、音频必传 duration）、`--batch-id`（`owner` 由令牌名称自动写入，不接受手工指定）；输出入库结果摘要或 `--json` 原始响应 |
| `cubby download <asset_id> [-o <文件>] [--variant original\|preview\|proxy] [--force]` | 调 `get_download_url` 后从文件通道流式下载；目标文件已存在时默认拒绝覆盖 |
| `cubby backup [-o <zip>] [--home <目录>] [--json]` | 用 SQLite backup API 生成一致数据库快照，再把快照引用的全部对象流式写入单文件 zip（媒体对象不压缩，数据库 deflate）；归档含 `manifest.json`（格式版本、创建时间、Schema 版本、素材数、逐文件大小与 SHA-256）与 `library.db`、`objects/...`。默认输出 `data/backups/cubby-backup-<UTC 时间>.zip`，不覆盖已有文件；可运行中备份，缺少被引用对象时失败并清理残留临时文件。归档含数据库（含访问令牌）与素材对象，不含 `config/`、`models/` |
| `cubby restore <zip> [--home <目录>] [--json]` | 校验 manifest、逐文件 SHA-256、数据库完整性、对象清单与数据库引用一致、Schema 版本不高于当前程序；仅恢复到尚无 `library.db` 且无素材对象的目录，先解压到临时目录校验成功后再移入 `data/`，不覆盖已有数据；恢复后可执行 `cubby home set <目录>` 并使用该目录；不恢复 `config/` 与 `models/` |

- CLI 不是第二套业务逻辑：`upload`/`download` 内部通过 MCP 工具（`find_duplicate`、`get_upload_url`、`create_asset`、`get_download_url`）与签名文件通道完成，校验与落库仍由服务端唯一实现。`backup`/`restore` 直接操作本地数据目录的 SQLite 与对象文件，不依赖运行中的服务；恢复前应停止使用目标数据目录的服务，恢复时拒绝覆盖已有数据库或素材对象。
- 需要人工批量入库时使用 `cubby upload`；Agent 入库走 MCP 工具。Web UI 不提供上传入口（见 02 与 §5）。

## 4. REST `/api/*`

- 用途：内置 Web UI 与浏览器访问；字段与校验复用 `contracts/schema` 与服务层，不写第二套逻辑；不提供上传入库、建议/复核与账号体系（`POST /api/search/image` 仅接收查询图片字节做检索，不保存为素材或对象）。
- 鉴权：不按来源 IP 免令牌（回环访问同样需要凭证）；除公开端点外 `/api/*` 接受 Bearer 或 HttpOnly Cookie `cubby_session`；主人身份由内置「本机」主人令牌判定。公开端点仅 `/`、`/logo.png`、`/favicon.png`、`/favicon.ico`、`/api/config`、`/api/login`、`/api/logout`。错误统一为 03 §5 错误对象。
- 来源防护：主服务挂载请求防护中间件——Host 白名单（IP 字面量、`localhost`、`server.public_host`，否则 403 `host_not_allowed`）与写请求同源校验（`Origin` 与 Host 同源，或无 `Origin` 时 `Sec-Fetch-Site` 为 `same-origin`/`none`，否则 403 `cross_site`）；主服务与文件通道 uvicorn 均设 `proxy_headers=False`，不信任代理头。

| 组 | 端点 | 权限 | 说明 |
| --- | --- | --- | --- |
| 公开 | `GET /`（静态 Web UI）、`GET /api/config` | 公开 | `/api/config` 只返回库名、标题、版本、`is_host` 与当前 `mode`（`local`/`lan`）等基础信息，不泄漏真实路径与密钥 |
| 会话 | `POST /api/login`、`POST /api/logout` | 公开 | 用令牌换取或清除 `cubby_session` Cookie（`HttpOnly; SameSite=Strict`；载荷 `{token_id, exp, fp}` 携带与令牌 secret 绑定的指纹，重置令牌后旧 Cookie 立即失效；响应含 `is_host`；桌面/自动打开浏览器通过 `#host-token=` fragment 自动登录）；登录失败限流；失败提示使用「管理员」等中性措辞 |
| 运行模式 | `GET /api/server/mode`（仅主机）、`POST /api/server/mode`（仅主机） | 仅主机 | `GET` 返回 `{mode, host, port, file_port, local_url, lan_urls, public_url, switchable, pending_mode, last_error}`（`lan_urls` 仅包含检测到的主局域网 IPv4 地址，最多 1 个）；`POST` 入参 `{"mode":"local"\|"lan"}`，校验后异步重启主服务与文件通道、原子写回 `config/cubby.json` 并返回 `{ok, changed, ...snapshot}`；同模式提交只持久化不重启；切换中 `pending_mode` 为目标值且重复提交 409 `CONFLICT`；非法 mode 400 `INVALID_ARGUMENT`；服务未接入运行时 503 `RUNTIME_UNAVAILABLE`；重启/持久化失败回滚原 host 与配置并返回 `RUNTIME_UNAVAILABLE`；非主机 403、匿名 401；无 `ServerModeController` 的测试/嵌入环境 `GET` 按配置返回静态快照 |
| 浏览 | `GET /api/assets` | 读 | 资产列表 + 搜索：支持 `q`、`media_type`、`category`、`tags`、`exclude_tags`、`status`、`owner`、`batch_id`、`duration_min/max`、分页、排序与可选 `diversity`（`off`/`light`，默认 `off`）及 D-102 可选列表参数 `query_variants`、`exclude_terms`、`exclude_asset_ids`（支持重复参数或逗号分隔，共 17 个检索参数与 MCP `search_assets` 一致）；返回结构同 MCP `search_assets`；空 `q` 即列表（此时 `exclude_asset_ids` 仍生效，`query_variants`/`exclude_terms` 忽略）。Web UI 仅使用 `q/media_type/category/tags/status/sort/limit/offset`（不新增多样性或变体开关），其余参数保留给 MCP/CLI/高级调用方 |
| 传图搜图 | `POST /api/search/image` | 读 | 请求体直接是查询图片字节（`Content-Type: image/jpeg\|image/png\|image/webp`，最大 10 MB、4000 万像素），查询参数为 `media_type`/`category`/`tags`/`exclude_tags`/`status`/`owner`/`batch_id`/`duration_min/max`/`limit`/`offset` 与可选 `match_mode`（默认 `similar_scene`）；不接受 `q`/`query`、非 `relevance` 的 `sort`、非 `off` 的 `diversity`、非法 `match_mode` 以及非空的 `query_variants`/`exclude_terms`/`exclude_asset_ids`（`diversity=off` 或未传按未指定处理并弹出，空数组/空串禁用参数同样弹出忽略，其余非法值返回 400 `INVALID_ARGUMENT`，`guide="search"`，且在读取图片请求体之前完成校验）；返回结构同 `search_assets`（`routes=["visual"]`、`visual_sim` 为画面相似度）；图片格式不符/解码失败/像素超限 415 `UNSUPPORTED_MEDIA`，超过 10 MB 413 `PAYLOAD_TOO_LARGE`，参数错误 400；查询图片只在内存中编码，不写库、不落对象 |
| 详情 | `GET /api/assets/{asset_id}` | 读 | 单条完整字段 + `vector_status` |
| 相似素材 | `GET /api/assets/{asset_id}/near-duplicates` | 读 | 返回 `{asset_id, items}`：同媒体类型图片/视频封面的感知哈希近重复（汉明距离 ≤12，按距离升序最多 5 条，每条含 `asset_id/caption/media_type/status/distance/similarity`）；音频或无可用哈希返回空列表；目标缺哈希时按需现算不写库 |
| 媒体 | `GET /api/assets/{asset_id}/media?variant=original\|preview\|proxy` | 读 | 流式返回，支持 Range；`original` 为默认；按资产实际存在的对象返回 |
| 编辑 | `PATCH /api/assets/{asset_id}` | 写（仅自己创建的资产；主机任意） | 修改可写字段，走同一套严格校验、FTS/向量重算与 `if_revision` |
| 归档 | `POST /api/assets/{asset_id}/archive`、`POST /api/assets/{asset_id}/restore` | 写（仅自己创建的资产；主机任意） | 对应 `archive_asset` / `restore_asset` |
| 彻底删除 | `POST /api/assets/{asset_id}/purge` | 仅主机 | 资产必须已归档并提交 `confirm_asset_id=asset_id`；局域网令牌返回 `FORBIDDEN` |
| 健康度 | `GET /api/health` | 读 | 同 `library_health`：资产/存储统计、模型与向量状态、待补/失败数量、是否配置词表 |
| 标签统计 | `GET /api/tags` | 读 | 筛选栏与标签统计（标签、数量） |
| 词表 | `GET /api/vocabulary`（读）、`PUT /api/vocabulary`（仅主机） | 读 / 仅主机 | 读词表供界面展示；写词表校验后写回、递增版本并写审计 `vocabulary.update`（与 MCP `update_vocabulary` 共用同一服务逻辑） |
| 审计 / 用量 | `GET /api/audit`、`GET /api/usage` | 仅主机 | 治理页查看；用量默认近 90 天 |
| 令牌管理 | `GET/POST /api/tokens`、`PATCH/DELETE /api/tokens/{token_id}`、`POST /api/tokens/{token_id}/reset`、`GET /api/tokens/{token_id}/mcp-config` | 仅主机 | 本机令牌管理页；内置「本机」主人令牌不可改名、停用、降权或删除，仅可重置；列表与更新响应不含 `secret`（只返回 `secret_masked`），完整 `secret` 仅在创建与重置响应返回一次，列表不展示明文；`mcp-config` 按需返回 `Cache-Control: no-store` 的含令牌 `mcpServers` JSON 配置（`config`/`text`/`url`/`is_local`），不写日志：内置令牌固定 `http://127.0.0.1:<port>/mcp`；普通令牌仅局域网模式可用，优先 `server.public_host`，否则检测到的局域网地址（经局域网地址访问时可回退请求来源），无可用地址返回 503 `RUNTIME_UNAVAILABLE`，本机模式返回 409 `CONFLICT` |
| 向量 | `POST /api/vector/reindex` | 仅主机 | 触发缺失/失败向量重算；不接受指定模型之外的参数；模型缺失返回 503 `MODEL_UNAVAILABLE` |

- 浏览器媒体预览直接走 `/api/assets/{id}/media`，不经过 8766 签名通道；8766 仅用于 MCP/CLI 的上传与下载。详情「下载原文件」链接带 `download=1` 参数：媒体路由仅在 `download=1` 且非 Range 请求时记录一次 `download` 用量事件（预览播放与普通 Range 请求不计入下载，也不计入 `usage` 特征）。
- 权限与界面联动：只读令牌登录时所有写按钮禁用；读写令牌只能编辑/归档/恢复自己创建的素材；本机主人（持内置主人令牌）全部可用（见 06 §3）。

## 5. Web UI 页面规格

- **形态**：单文件原生 HTML/CSS/JS（内嵌，无 CDN、无外部字体/脚本/构建），桌面优先、中文界面；采用「暖纸画廊 · 收纳格秩序」设计 token（暖纸画布、白卡片、墨色正文、陶土橙主强调、统一圆角与轻阴影，`prefers-reduced-motion` 降级）；用户内容一律按纯文本渲染（`textContent`），不解析 Markdown/HTML；CSP 禁止外链脚本与内联注入。品牌 logo 为新版四格图标（深青 `#1F3D3E` 圆角方底，内嵌两个奶油白圆形、珊瑚橙 `#E8A87C` 圆角方块与菱形；由 `Icon.png` 抠出透明底裁切），在侧边栏与登录页品牌位以同源 `<img src="/logo.png">` 显示；`/logo.png`、`/favicon.png` 与 `/favicon.ico` 为公开同源静态图标（`Cache-Control: public, max-age=86400`，不放宽 CSP），供 Web UI、浏览器标签页与 `--app` 应用窗口/任务栏显示；favicon 链接带 `?v=` 版本参数用于升级后刷新浏览器缓存。
- **身份与模式**：未登录访问（含手动打开 `127.0.0.1`）先显示登录页，输入令牌换 `cubby_session` Cookie；`desktop` 与 `serve` 自动打开的浏览器地址带 `#host-token=<主人令牌>`，前端启动时自动换取主人 Cookie 并清除 hash，无需手动登录。左侧固定侧边栏（窄屏折叠为顶部导航条）按「浏览 / 管理」分组；本机身份底部仅显示运行模式切换，不再显示「本机」身份提示与退出登录；局域网其他令牌底部显示当前权限与名称（`只读 · 令牌名` / `读写 · 令牌名`）并保留退出登录；面向普通用户界面不使用「主人」「主机」「本机主人」等内部角色词，也不展示服务地址 URL。侧栏底部运行模式入口仅本机身份显示：固定显示当前「本机模式」或「局域网模式」，点击打开模式弹窗：顶部显示当前模式（当前为局域网模式时同时显示「局域网内访问地址」与复制按钮，非局域网模式不显示地址），下方显示可切换的模式及「切换到此模式」按钮，底部提示「切换过程中页面会短暂重连；桌面窗口和已保存的令牌不受影响。」（切换中按钮显示「正在切换…」并等待、成功自动刷新、失败在原弹窗显示原因并可重试）；局域网其他令牌登录后不显示运行模式入口，也不显示当前是本机模式还是局域网模式。
- **页面骨架**：每页统一为「页标题 + 说明副标题」，主体内容由统计卡（`.stat-card`）、分布条（`.bar-list`）、面板（`.panel-head`）、折叠详情与空状态组成；进度条宽度经 CSSOM 设置，不写内联 `style=`。
- **不做**：上传入库入口、建议/复核、非主机的彻底删除、多账号注册（传图搜图仅把查询图片提交给检索接口，不算入库上传）。

| 页面 / 区域 | 可见范围 | 内容与交互 |
| --- | --- | --- |
| 登录页 | 未登录时（含手动打开的 127.0.0.1） | 双栏品牌卡片：左栏品牌 logo 与名称、标题「把好素材，收进格子里。」说明与四色收纳格装饰（窄屏隐藏），右栏令牌输入与登录按钮（`POST /api/login`），文案说明「输入访问令牌登录。」与「令牌由管理员在「令牌管理」中创建；请勿在公共设备上保存。」；失败显示统一错误与限流提示；桌面/自动打开浏览器带 `#host-token=` fragment 时跳过登录页自动登录，失败提示重新启动桌面窗口 |
| 素材库（主页） | 所有登录用户 | 自上而下为硬筛选区、搜索区、已选条件与结果：媒体类型分段（全部/图片/视频/音频）、内容分类（仅在视频（视频片段/原始素材）或音频（背景音乐/语音/音效）时出现为分段按钮，切到图片/全部自动清除分类）、状态（活跃素材/已归档）与排序（有关键词时提供「相关度」，无搜索词时为创建时间倒序）；「常用标签」取 Top 8 快捷 chips，另有「更多标签…」弹窗可搜索全部标签并点击即时切换；其下为搜索框（输入即搜带 320ms 防抖，**中文输入法组合态 `isComposing`/`compositionstart`–`compositionend` 期间不发请求**，拼音上屏后立即触发一次搜索，回车立即搜索，可清空；不提供「搜索」与「重置」按钮）、「以图搜图」按钮（点击选择本地 JPEG/PNG/WebP 图片，≤10 MB；选中后显示查询图片缩略图与文件名 chip，可单项清除；查询期间排序下拉禁用并固定按画面相似度排序，命中卡片显示画面相似度百分比，输入文字或「清除全部」会退出传图搜图；不把查询图片上传入库）与语义搜索状态提示（语义搜索已开启 / 当前为关键词搜索；本机身份可点「去开启语义搜索」跳到健康度）；已选条件 chips 常显并支持单项移除与「清除全部」（清空关键词、查询图片与全部筛选条件、保留当前排序），作为唯一清空入口；单一 `filters` 状态（`q/media_type/category/tags/status/sort/limit/offset`）加 `imageQuery`（本地文件、blob 预览地址、文件名），不再提供归属、批次、时长、排除标签等面向开发者的筛选；网格/列表视图切换；卡片：图片用原图、视频用 `preview`（无则占位）、音频用封面或默认图标，附媒体类型角标、归档角标与命中摘要（不再显示内部归属）；后端降级时显示面向普通用户的提示，不暴露 `vector:` 原因或 CLI 命令；零命中显示「没有找到匹配的素材」与后端 `hint` 的可读说明并引导点击「清除全部」；若响应存在 `weak_items`，在零命中下方显示「弱相关参考（未通过正常匹配门槛，不计入结果总数）」分区，以虚线卡片/列表行展示并保留命中摘要与详情入口 |
| 素材详情 | 所有登录用户 | 顶部返回链接、状态标签与媒体类型/分类，操作按钮（编辑 / 收起编辑、归档、恢复、下载原文件）；左栏媒体舞台与播放器（`/api/assets/{id}/media`，支持 Range；有 `proxy` 时可切换原文件/轻量播放版），已归档且本机身份时显示「彻底删除」危险区（需输入素材标题确认，请求仍提交 `confirm_asset_id`）；右栏卡片：概览（标题、描述、标签、内容分类、补充关键词、上传者、时间、批次仅在存在时显示，不显示修订号与内部 ID）、相似素材（存在感知哈希近重复时显示，列出标题、媒体类型/归档状态与相似度，点击切换到对应素材）、属性（非空才显示）、文件信息（尺寸/时长/大小/格式/原文件名）、逐字稿（非空，折叠）、折叠「详细信息（ID、索引与存储）」（素材 ID、数据版本、文本/图像索引状态、校验、存储位置等排查信息）；编辑态主字段为标题/描述/标签/补充关键词/内容分类，「更多字段（属性、批次）」与逐字稿分别放在可折叠区域；`vector_status` 仅在详细信息中以就绪/处理中/失败/未启用展示，不阻断浏览 |
| 归档视图 | 所有登录用户 | 不单独建页，素材库状态筛选切到“已归档”即可；写令牌可恢复自己创建的资产，本机身份可恢复/彻底删除任意归档资产 |
| 健康度 / 总览 | 所有登录用户可看健康度；开启说明仅本机身份 | 页头「刷新」；顶部状态横幅（运行正常 / 有 N 条建议 / 有需要处理的问题，附更新时间）；「建议处理」仅一条面向普通用户的「启用语义搜索」（文本模型、图像模型任一不可用或向量关闭时出现），本机身份点「开启方法」打开弹窗复制 `cubby models pull all`，非本机提示「需要管理员开启」；三张统计卡：素材总数（含活跃/归档与媒体类型分布）、占用空间、语义搜索（已开启/未开启）；分类与标签分布；检索能力卡（仅可用且覆盖总数 >0 时显示文本/用文字搜图覆盖进度条）；运行状态（素材数据、视频封面完整性）；不显示「技术详情」折叠区与「重算向量」按钮（`POST /api/vector/reindex` 保留为 API/运维能力）；主界面不出现 MCP 工具名、HTTP 方法、令牌术语或内部版本号 |
| 词表 | 仅本机身份 | 顶部工具条：三个标签页「分组与标签 / 别名映射 / 禁用词」（各带数量）、搜索框、保存状态提示、「放弃更改」与「保存词表」；分组以可折叠卡片展示（标题 + 标签数 + 折叠时预览 chips），展开后编辑分组名与标签 chips（输入回车或逗号添加，点 × 移除），可删除/新增分组；标签页搜索会过滤条目并自动展开匹配分组；别名映射为行内编辑/删除/添加；禁用词为 chips 输入；所有修改先进入本地草稿，保存前汇总未提交的 chips 输入，保存仍提交完整 payload（含隐藏的当前 version）走同一校验并递增版本；界面不显示版本号、版本递增说明或审计动作名，仅提示「保存后立即生效」 |
| 操作记录 | 仅本机身份 | 工具栏：分类/动作中文下拉、今天/近 7 天/近 30 天/自定义时间范围（按用户本地日界换算为 UTC `since/until` 传接口，自定义才显示起止日期输入）、自动或手动查询、清空条件；结果元信息（共 N 条）与分页；表格列：时间（本地可读时间）、操作者（本机/系统/令牌名）、操作（中文动作标签）、素材（「查看素材」按钮）、详情（自动生成的中文摘要，如修改字段、令牌名称/权限/状态、词表分组/别名/禁用词数量；原始 JSON 折叠在「查看原始详情」中）；空结果显示空状态 |
| 使用概览 | 仅本机身份 | 页头「刷新」与周期切换（近 7 天 / 近 30 天 / 近 90 天，默认近 30 天，调用 `GET /api/usage?days=`）；三张统计卡：搜索次数、添加素材数、下载次数（不再显示总事件与占比）；统计范围条（周期与本地起始时间）；三张分布卡：添加素材类型、下载类型（预览图/轻量播放版/原文件）、操作者分布（本机/系统/令牌名） |
| 令牌管理 | 仅本机身份 | 页头主按钮「＋ 新建令牌」（仅局域网模式可用；本机模式禁用并提示切换到局域网模式后再创建）打开弹窗（名称 1–64 字 + 权限单选卡片：只读/读写并附能力说明）；创建/重置后弹出一次性明文弹窗：说明「关闭后列表不再显示明文，之后仍可复制 MCP 配置或重置令牌」，展示新明文，提供「查看 MCP 配置（JSON）」「复制 MCP 配置」「复制令牌」「我已保存，关闭」（不可点遮罩/Esc 误关）；本机模式下重置普通令牌时不生成 MCP 配置并提示切换局域网模式；顶部置顶「本机内置令牌」卡片（内置/已启用徽章、用途说明、掩码、创建/最近使用时间、「复制 MCP 配置」固定本机回环地址、重置按钮与确认提示；无停用/删除/改名/权限控件，重置后前端用新明文重新登录当前窗口并同样展示一次性弹窗）；普通令牌卡片默认只读展示：名称、权限徽章、启用/停用状态徽章、最近使用/创建时间、掩码（`cb_••••••••`），主操作「复制 MCP 配置」（停用或本机模式禁用，本机模式提示切到局域网模式后再复制；局域网模式使用局域网地址），次操作「停用/启用」「编辑」打开弹窗修改名称与权限（带说明与保存/取消），「更多」为不影响文档流的浮层菜单（hover / 点击 / 键盘焦点可展开，鼠标移出延时关闭，Esc 与外部点击关闭，菜单内放「重置令牌」「删除令牌」并各自确认；展开收起不引起布局抖动）；顶部提示按模式区分：本机模式说明只有这台电脑可访问、无需创建令牌，局域网模式说明列表不显示明文、创建/重置展示一次且可随时复制含令牌的 MCP 配置；卡片不再常驻输入框或明文，停用卡片降暗；复制成功按钮短暂显示「已复制 ✓」并 toast 提示，失败时页面内出现已选中的手动复制框；令牌明文不长期展示、不写日志 |

- **编辑体验**：编辑态在素材详情右栏内切换为表单，主字段（标题/描述/标签/补充关键词/内容分类）直接可见，属性 JSON 与批次收在「更多字段（属性、批次）」折叠区，逐字稿独立折叠；字段与校验错误（`details.errors[]`）逐字段展示，错误提示来自服务端单一校验实现；提交保存时带 `if_revision` 防止并发覆盖；`vector_status` 的 `pending`/`failed` 仅在详细信息中以“处理中/失败”呈现，不阻断素材浏览与全文检索。
- **媒体播放**：图片/音频/视频均经 `/api/assets/{id}/media`；原文件浏览器无法播放时，若存在 `proxy_key` 自动提供「轻量播放版」切换；不存在则显示“暂未生成轻量播放版，仅提供原文件播放”，不自动转码。
- **一键复制 MCP 配置**：复制内容为可直接粘贴到 MCP 客户端 `mcpServers` 的标准 JSON 片段：`mcpServers.cubby = {type:"http", url:"<mcp 地址>", headers:{Authorization:"Bearer <token>"}}`；列表按钮与创建/重置弹窗统一经 `GET /api/tokens/{id}/mcp-config` 按需获取同一份配置；内置「本机」令牌固定使用 `http://127.0.0.1:<port>/mcp`；普通令牌仅在局域网模式可用，优先使用 `server.public_host`，否则使用检测到的局域网地址（不再依赖当前页面来源，用本机回环地址打开管理页也能复制给同事；没有可用地址时提示检查网络或配置 `public_host`）；本机模式下普通令牌禁用复制并提示先切到局域网模式；「先调用 `get_contract` 获取最新词表与指南」仅作为弹窗/页面说明，不写入 JSON；复制内容不含任何本机文件路径。

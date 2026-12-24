# 架构概览

> 给贡献者的单页架构说明。字段与接口细节在 `docs/02`–`05`；本文只回答「系统由什么组成、请求怎么流、改代码时边界在哪」。文档地图见 [README.md](README.md)。

## 一句话

Cubby 是运行在本机或局域网里的素材库服务：Agent 通过 MCP 工具入库和检索，CLI 复用同一套工具，浏览器通过 REST 与 Web UI 浏览和治理；库端只做严格校验、存储、向量计算与检索，不调用大模型、不做媒体处理。

## 组件与端口

| 组件 | 位置 | 说明 |
| --- | --- | --- |
| 主服务（默认 8765） | `cubby_library/interfaces/rest/app.py`、`cubby_library/interfaces/mcp/server.py` | MCP `POST /mcp`（streamable-http）、REST `/api/*`、内嵌单文件 Web UI `/` |
| 文件通道（默认 8766） | `cubby_library/interfaces/file_channel.py` | `PUT /upload/<签名令牌>`、`GET /download/<签名令牌>`、`GET /health`；只认 HMAC 签名令牌，不认 Bearer 或 Cookie |
| CLI | `cubby_library/interfaces/cli.py` 及 `cli_home.py`、`cli_models.py`、`cli_doctor.py`、`cli_remote.py`、`cli_backup.py` | `serve` / `desktop` / `home` / `models` / `doctor` / `upload` / `download` / `backup` / `restore`；`upload` / `download` 内部走 MCP 工具与签名文件通道，`backup` / `restore` 直接操作本地数据目录，不另写业务逻辑 |
| 桌面模式 | `cubby_library/interfaces/desktop.py` | 后台启动主服务与文件通道，用本机 Edge/Chrome 应用窗口打开 Web UI，关闭窗口即停止 |
| 后台向量 worker | `cubby_library/embedding/worker.py` | 单线程后台任务：为入库或修改过的资产生成文本与图像向量，维护向量状态与缓存 |
| 每日维护 | `cubby_library/maintenance.py` | 启动时执行一轮、之后每 24 小时一次：按保留期清理审计/用量明细，回收未被引用且超过 7 天宽限期的对象与遗留 `.part` 文件，并每轮最多为 200 条存量图片/视频封面补算感知哈希 |

## 分层与模块

```text
interfaces/   MCP 工具、REST 路由、CLI、文件通道、桌面壳（协议转换与鉴权接入）
   │
services/     应用服务：资产（asset_creation.py、visual_duplicates.py、media.py）、检索（search.py、search_filters.py、image_search.py）、治理、传输、向量状态、备份（事务编排与业务规则）
   │
   ├─ storage/      SQLite（迁移、资产、FTS、向量、令牌、审计、用量、感知哈希）与对象存储
   ├─ embedding/    文本拼装、ONNX 编码器（bert-mean / clip 族）、模型卡与拉取、向量缓存与 worker
   ├─ retrieval/    四路召回、RRF、重排特征（constants.py 为权重单一来源）
   ├─ auth/         令牌、Cookie 会话与指纹、权限判定、签名文件令牌、登录限流
   ├─ validation/   字段契约校验与规范化（与接口层共用同一实现）
   └─ visual_hash.py  图片感知哈希（pHash DCT-63）与汉明距离，供入库、维护与查询共用
```

规则：只能上层调下层，禁止反向导入（`docs/01` §3、`docs/08` §1.2）；SQL 只出现在 `storage/`；Schema 与校验只有一份实现（`validation/`）。

## 关键请求流

### 入库（Agent 经 MCP）

1. `get_contract`：从 `contracts/schema/*.json` 与 `contracts/guides/*.md` 取 Schema、指南与词表。
2. `find_duplicate`（按 `file_hash` 查重）→ `get_upload_url`（`asset` / `preview` / `proxy`）→ 客户端 `PUT` 到 8766 签名地址 → `create_asset`。
3. `create_asset` 在服务层校验（`validation/`）、落库（`storage/assets.py`）、写入感知哈希并查同类型近重复提示（`services/visual_duplicates.py`）、写 FTS，并投递向量任务（`embedding/worker.py`）。
4. `get_asset` 或 `search_assets` 检查 `vector_status` 与可检索性。

### 检索（`search_assets` / `GET /api/assets`）

- 硬过滤（`status`、`media_type`、`category`、标签、时长、归属等）先在 SQL 中限定候选集；
- 四路召回：标签、FTS5 全文（trigram，短词降级 `LIKE`）、文本语义（默认 `bge-small-zh-v1.5`，按模型卡加查询前缀）、图像语义（默认 Chinese-CLIP，以文搜图 / 视频封面）；
- `retrieval/rrf.py` 融合 → `retrieval/features.py` 加权重排 → 每条结果带 `match_reason`，降级写入 `notes`；空查询直接按过滤条件列表分页。
- 细节与权重见 [05-检索与向量.md](design/05-检索与向量.md)。

### 传图搜图（`search_by_image` / `POST /api/search/image` / Web UI「以图搜图」）

- 与文本检索共用硬过滤校验：`services/search_filters.py` 限定候选集（`services/image_search.py` 复用同口径）；
- 查询图片（JPEG/PNG/WebP，≤10 MB、≤4000 万像素）经当前图像模型视觉塔编码并归一化，与 `VectorCache` 中 `asset_embeddings(modality=image, view='full')` 做余弦相似度；`match_mode` 默认 `similar_scene`（`chinese-clip-vit-b16` 门槛 0.83，找同场景/同构图），可选 `near_duplicate`（0.90 严门槛，找近似克隆同款），过门槛后按相似度降序分页返回，`match_reason.routes=["visual"]`、`visual_sim` 为真实画面余弦相似度；
- REST 直接接收图片字节且不落对象；MCP 读取先经 `get_upload_url(purpose=preview)` 上传的 `previews/` 查询图片对象（按孤儿对象宽限期回收）；均不入库、不修改资产元数据，模型不可用或编码失败返回零命中与 `visual: unavailable`。细节见 [05-检索与向量.md](design/05-检索与向量.md) §3.7。

### 鉴权（当前模型）

- 不按来源 IP 免令牌：主人身份 = 持有内置「本机」主人令牌（首次初始化自动创建，不可改名、停用、降权或删除）。
- `/mcp` 只认 `Authorization: Bearer <令牌>`；`/api/*` 接受 Bearer 或 HttpOnly 会话 Cookie `cubby_session`（载荷含与令牌 secret 绑定的指纹 `fp`，令牌停用或重置后旧 Cookie 与旧 Bearer 立即失效）。
- 写请求有同源校验；Host 白名单只允许 IP 字面量、`localhost` 与 `server.public_host`；主服务与文件通道均不信任代理头。
- 权限：只读令牌可检索、查看、下载；读写令牌可上传、创建、修改 / 归档 / 恢复自己（`owner` 为令牌名）的资产；词表、令牌管理、审计、用量、向量重算、彻底删除仅主人可用。
- 完整规则见 [04-接口与WebUI.md](design/04-接口与WebUI.md) 第 4 节与 [03-资产模型与数据契约.md](design/03-资产模型与数据契约.md) 第 6 节。

### 存储与数据目录

`cubby home set <目录>` 指定数据目录（无默认值）：`data/library.db`（SQLite WAL）、`data/objects/{images,videos,audios,previews,proxies}/...`、`data/backups/`（迁移前备份与 `cubby backup` 归档）、`config/cubby.json`、`config/vocabulary.json`、`config/session-secret.txt`、`logs/`、`models/<模型名>/`。表结构见 [03-资产模型与数据契约.md](design/03-资产模型与数据契约.md) 第 4 节；一致性备份/恢复见 [04-接口与WebUI.md](design/04-接口与WebUI.md) §3 与 [install.md](install.md) 第 4 节。

## 关键设计取舍

| 取舍 | 结论 | 详见 |
| --- | --- | --- |
| 库端职责 | 只做校验 + 存储 + 向量 + 检索；不调用大模型、不做媒体处理（不转码、不抽帧、不生成缩略图 / 代理） | 02 §2、02 §5 |
| 入库信息不完整 | 直接拒绝并逐字段说明如何修正，避免「存进去却搜不到」 | 02 §2、03 §7 |
| 查重 | 强制去重：`file_hash` 全局唯一，重复入库返回既有资产 | 03 §7.1 |
| 模型 | 不随仓库与发布包分发；规格由模型卡（`model.json`）数据化，可切内置可选卡或用自定义 ONNX 模型（不改代码，不加载第三方插件）；`cubby models pull` 按源重试拉取或 `--from` 复制；缺失自动降级 | 05 §4 |
| 词表 | 给 Agent 的业务参考与自查清单，不是入库硬规则 | 02 §6 |
| 删除 | 默认归档可恢复；彻底删除仅主人、限已归档资产、需 `confirm_asset_id` 二次确认 | 03 §7.3、04 §2 |
| 程序与数据 | 数据目录必须显式指定并持久化，正式 / 开发环境指针与端口隔离 | 08 §1.1 |
| 运行边界 | 本机 / 局域网 10–20 人、单库 ≤5 万条资产；不做公网、云同步、多账号 RBAC | 02 §3、02 §5 |

## 目录速查

- `cubby_library/`：唯一 Python 包（分层见上）
- `contracts/schema/`、`contracts/guides/`：契约与 Agent 指南单一真源
- `docs/`：文档（`README.md` 文档地图、`architecture.md`、`install.md`、`design/01`–`08` 设计规格、`adr/decisions.md` 决策记录；见 [README.md](README.md)）
- `scripts/`：`verify.py` 门禁；`bench.py` 性能基准；`eval_retrieval.py`、`eval_kit/`、`eval_tagging.py`、`build_eval_set.py`、`calibrate_retrieval.py` 检索/打标评测与校准
- `tests/`：unit / integration / contract / security / journeys / concurrency / faults
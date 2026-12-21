# 检索指南（search）

> 摘要：自然语言与标签/过滤查询写法、空查询列表与分页、match_reason/notes/zero_hit 解读及下载流程。

## 1. 工具与参数

使用 MCP 工具 `search_assets`（REST 等价 `GET /api/assets`）。入参 Schema 为 `contracts/schema/search_request.json`：

- `query`：自然语言或关键词（≤1000 字）；可省略或传空串。
- `media_type`：`image` / `video` / `audio`。
- `category`：`clip` / `raw` / `bgm` / `voice` / `sfx`。
- `tags`：需全部命中的标签（AND，精确匹配）；`exclude_tags`：排除包含这些标签的资产。
- `status`：默认 `active`；查看归档资产传 `archived`。
- `owner` / `batch_id`：按归属令牌名或批次分组过滤。
- `duration_min` / `duration_max`：按音视频时长（秒）过滤。
- `limit`（1–100，默认 20）与 `offset`（默认 0）；`sort`：`relevance`（默认）/ `created_at_desc` / `created_at_asc`。

## 2. 查询写法

- **空查询列表**：只传过滤条件与分页（`query` 省略或为空）时，不走向量/全文/标签检索，直接按 `created_at` 倒序返回列表；`tag` 过滤走精确匹配。适合巡检翻页与筛选栏。
- **标签查询**：`tags=["海边", "日落"]` 精确命中同时具备这些标签的资产；或直接把分类词写进自然语言（如“海边日落空镜”），标签路会命中 `tags` 与 `extra_keywords`。
- **全文查询**：输入 3 字及以上中文/英文词时走 FTS5 trigram 全文检索（覆盖 `caption`、`description`、`tags`、`extra_keywords`、`attributes`、`transcript`）；短词（<3 字）自动降级为 `caption/tags/extra_keywords/attributes` 的 `LIKE` 匹配。
- **自然语言问句**：如“适合做片尾的温暖日落空镜”，会同时参与四路召回：标签路（tags/extra_keywords）、全文路（FTS5/短词 LIKE）、文本语义路（bge-small-zh-v1.5，基于拼装文本向量）与视觉语义路（Chinese-CLIP，基于图片原图或视频封面向量）。四路按 RRF K=60 融合后，先过相关度准入门槛（精确/标签/全文命中需达到词法覆盖率门槛，或文本/视觉相似度达到按模型校准的阈值），再按语义为主、标签为辅助的权重重排；文本与视觉在统一语义块内取校准后的最强证据（音频仅文本），不双计，结构性缺失特征（如音频没有视觉特征、未命中全文）按 0 计分，仅模型不可用/向量未就绪等临时缺失排除权重并归一化。低相似度候选不会进入结果，无关查询返回零命中。模型不可用时对应语义路自动跳过，并在 `notes` 给出降级说明。
- **显式过滤与查询文字**：`media_type` / `category` / `tags` 等参数是硬过滤，始终优先于查询文字且不会被自动改写；即使查询里写了“视频素材”，传 `media_type=audio` 时也只返回音频、按音频语义相关度排序。
- **词表别名**：若服务端 `config/vocabulary.json` 配置了 `aliases`（别名 → 规范词），自由文本 `query` 会先按最长匹配把别名改写为规范词，再参与四路召回与相关度准入门槛（不改写 `media_type` / `category` / `tags` 等硬过滤，也不改写入库标签）。词表为空或损坏时按原查询检索。

## 3. 结果解读

`search_assets` 返回：

- `items`：每条是完整资产字段（同 `asset.json`）加 `match_reason` 与 `vector_status`；
- `total` / `limit` / `offset`：通过相关度准入门槛后的结果总数与分页信息（不是把全部候选都算入；空查询列表时等于硬过滤后的列表总数）；
- `match_reason`：`routes` 命中路线数组（取值 `tag` / `fulltext` / `text` / `visual`，如 `["tag", "fulltext", "text"]`）、命中的 `tags`、`keywords`、`fulltext_terms`、语义路 `text_sim`/`visual_sim`（未命中该路时为 `null`），以及 `exact` 精确命中类型（`caption` / `extra_keywords` / `attributes` / `null`）；
- `notes`：降级说明；文本语义不可用包含 `vector: unavailable`，视觉语义不可用包含 `visual: unavailable`（可能同时出现）；两条都存在时 `hint` 会说明仅使用标签与全文检索并提示运行 `cubby models pull` 补齐；
- `zero_hit`：`total=0`（硬过滤无结果或没有候选通过相关度准入门槛）时为 `true`；
- `hint`：零命中时提示放宽过滤条件或换关键词；有降级时说明当前检索路与补齐模型命令。
- 每条资产的 `vector_status` 为 `text`/`image` 的 `pending|ready|failed|unavailable`：`pending` 表示等待后台编码，`failed` 表示编码失败（可由 `/api/vector/reindex` 重试），`unavailable` 表示模型不可用或该媒体不参与图像向量（如音频的 image 恒为 unavailable）。

零命中排查顺序：确认 `status`（归档资产需显式传 `archived`）、`tags` 是否全量 AND 过严、`duration_min/max` 是否过滤掉无时长字段的图片、关键词是否为 <3 字短词或未出现在任何字段；若 `notes` 提示模型不可用，可先 `cubby doctor` 检查并运行 `cubby models pull` 补齐模型。

## 4. 下载流程

1. 调用 `get_download_url`（入参 `asset_id` 与可选 `variant=original|preview|proxy`，默认 `original`）。
2. 返回 `download_url`、`object_key`、`mime`、`size_bytes`、`suggested_filename` 等；对 `download_url` 发 HTTP `GET` 流式下载（签名 URL 900 秒内可重复使用，不支持目录列表或任意路径读取）。
3. `preview` 仅视频/音频有；`proxy` 仅上传过代理文件的音视频有；不存在返回 `NOT_FOUND`。
4. 也可使用 CLI：`cubby download <asset_id> [-o 文件] [--variant original|preview|proxy] [--force]`。
5. REST 媒体接口 `GET /api/assets/{asset_id}/media?variant=...` 支持单段 Range（返回 206 或越界 416）。

## 5. 常见错误

- `INVALID_ARGUMENT`：过滤值或分页超出 Schema 约束，按 `details.errors[]` 修正；
- `NOT_FOUND`：资产 ID 或该变体对象不存在；
- `UNAUTHORIZED` / `FORBIDDEN`：令牌缺失、失效或权限不足（`/mcp` 一律需 `Authorization: Bearer <令牌>`；Web 会话需先登录换取 Cookie，同时带 Bearer 时以 Bearer 为准）。

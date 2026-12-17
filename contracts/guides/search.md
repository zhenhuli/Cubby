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
- **自然语言问句**：如“适合做片尾的温暖日落空镜”，可同时命中标签路与全文路；向量模型就绪后可叠加语义路。

## 3. 结果解读

`search_assets` 返回：

- `items`：每条是完整资产字段（同 `asset.json`）加 `match_reason` 与 `vector_status`；
- `total` / `limit` / `offset`：总命中数与分页信息；
- `match_reason`：`routes` 命中路线数组（如 `["tag", "fulltext"]`）、命中的 `tags`、`keywords`、`fulltext_terms`，以及 `exact` 精确命中类型（`caption` / `extra_keywords` / `attributes` / `null`）；
- `notes`：降级说明；模型不可用时包含 `vector: unavailable` 与 `visual: unavailable`；
- `zero_hit`：`total=0` 时为 `true`；
- `hint`：零命中时提示放宽过滤条件或换关键词；有降级时说明当前检索路与补齐模型命令。

零命中排查顺序：确认 `status`（归档资产需显式传 `archived`）、`tags` 是否全量 AND 过严、`duration_min/max` 是否过滤掉无时长字段的图片、关键词是否为 <3 字短词或未出现在任何字段。

## 4. 下载流程

1. 调用 `get_download_url`（入参 `asset_id` 与可选 `variant=original|preview|proxy`，默认 `original`）。
2. 返回 `download_url`、`object_key`、`mime`、`size_bytes`、`suggested_filename` 等；对 `download_url` 发 HTTP `GET` 流式下载（签名 URL 900 秒内可重复使用，不支持目录列表或任意路径读取）。
3. `preview` 仅视频/音频有；`proxy` 仅上传过代理文件的音视频有；不存在返回 `NOT_FOUND`。
4. 也可使用 CLI：`cubby download <asset_id> [-o 文件] [--variant original|preview|proxy] [--force]`。
5. REST 媒体接口 `GET /api/assets/{asset_id}/media?variant=...` 支持单段 Range（返回 206 或越界 416）。

## 5. 常见错误

- `INVALID_ARGUMENT`：过滤值或分页超出 Schema 约束，按 `details.errors[]` 修正；
- `NOT_FOUND`：资产 ID 或该变体对象不存在；
- `UNAUTHORIZED` / `FORBIDDEN`：令牌缺失、失效或权限不足（局域网需 `Authorization: Bearer` 令牌，Web 会话需登录 Cookie）。

# 检索指南（search）

> 摘要：自然语言、文件名与标签/过滤查询写法、传图搜图、空查询列表与分页、match_reason/notes/zero_hit/zero_hit_stage/weak_items 解读及下载流程。

## 1. 工具与参数

- **文本与过滤检索**：MCP 工具 `search_assets`（REST 等价 `GET /api/assets`），入参 Schema 为 `contracts/schema/search_request.json`：
  - `query`：自由文本（≤1000 字），支持自然语言、关键词、**单字词**、近义口语、**否定说法**（如“不要人声”）、**原文件名或其片段**、资产编号（`as_...`）或文件哈希前缀；可省略或传空串。拿不准标签名的词直接写在 `query` 里。
  - `media_type`：`image` / `video` / `audio`（硬过滤，仅在用户明确限定类型时传）。
  - `category`：`clip` / `raw` / `bgm` / `voice` / `sfx`（硬过滤，仅在明确指定分类时传）。
  - `tags`：需全部命中的标签（**精确 AND 硬过滤**）：每个标签都必须精确存在于资产标签里，传错或标签名拿不准就会零命中；**只在明确指定标签筛选或已确认标签名时使用**；`exclude_tags`：排除包含这些标签的资产。
  - `status`：默认 `active`；查看归档资产传 `archived`。
  - `owner` / `batch_id`：按归属令牌名或批次分组过滤。
  - `duration_min` / `duration_max`：按音视频时长（秒）过滤。
  - `limit`（1–100，默认 20）与 `offset`（默认 0）；`sort`：`relevance`（默认）/ `created_at_desc` / `created_at_asc`。
  - `diversity`（可选，默认 `off`）：`off` 按原相关度/指定 `sort` 返回；`light` 仅在 `sort=relevance` 且 `query` 非空时对已准入的前 50 个候选做轻度多样性打散（减少重复镜头扎堆），不改 `total`/`zero_hit`/`weak_items`，分页跨页无重复无遗漏（详见 §2 轻量多样性）。
  - `query_variants`（可选，string[]，最多 4 个，每个 1–1000 字）：由你（Agent）生成的同义改写、上下位词或英文说法（如 `query="屋里"` 时传 `query_variants=["室内", "房间内"]`）。**主 `query` 原词永远保留**，服务端一次批量编码主查询与各变体并做加法召回融合，不会用变体替换或稀释原词；仅在 `query` 非空时生效（空查询忽略）。
  - `exclude_terms`（可选，string[]，最多 20 个，每个 1–40 字）：显式负向词约束。带这些词作为**标签或补充关键词**的候选会被阻断，既不进入 `items` 也不进入 `weak_items`。它只在 `query` 非空时生效，**不是 SQL 硬过滤**（不改 `exclude_tags` 与 `stage_counts.hard_filter_pool`），标签以“无/非/不/未”开头时豁免；显式 `exclude_terms` 即使与 `tags` 同名也不会被豁免（与 `query` 文本里解析出的隐式否定词不同，隐式否定词仍让位于显式 `tags`）。若要无条件按已知标签排除请用 `exclude_tags`。
  - `exclude_asset_ids`（可选，string[]，最多 200 个 `as_` 加 12 位小写十六进制 ID）：显式排除指定资产编号。它在候选范围层直接排除（SQL 下推），**`query` 为空（空查询列表）与非空时都生效**；被排除 ID 不出现在 `items`/`total`/`weak_items`/编号直达或 `stage_counts.hard_filter_pool` 中。**只排除本次检索结果，不修改、不归档素材**，不存在的 ID 自动忽略。

- **传图搜图**：MCP 工具 `search_by_image`（REST 等价 `POST /api/search/image`，请求体直接是 JPEG/PNG/WebP 图片字节，`Content-Type` 为 `image/jpeg` / `image/png` / `image/webp`）。`image_key` 必填，先调用 `get_upload_url(purpose=preview, mime=image/jpeg|png|webp)` 上传查询图片，再把返回的 `object_key`（`previews/...`）传给 `search_by_image`；查询图片不入库、不产生素材记录，按孤儿对象宽限期回收。支持硬过滤（`media_type`/`category`/`tags`/`exclude_tags`/`status`/`owner`/`batch_id`/`duration_min`/`duration_max`）与 `limit`/`offset`，另有可选 `match_mode`（`similar_scene` 或 `near_duplicate`，默认 `similar_scene`）。不支持 `query`、`sort`、`diversity`、`query_variants`、`exclude_terms` 与 `exclude_asset_ids`（`sort=relevance`、`diversity=off` 或未传视为未指定，传 `diversity=light` 或非空不支持参数返回 `INVALID_ARGUMENT`），不能与文本查询同时使用。查询图片上限 10 MB、4000 万像素；结果固定按画面相似度降序，仅返回达到对应 `match_mode` 门槛的图片/视频封面（音频无图像向量，不参与），返回结构同 `search_assets`，`match_reason.routes=["visual"]` 且 `visual_sim` 为查询图与候选画面的真实余弦相似度（0–1）。

## 2. 查询写法

- **空查询列表**：只传过滤条件与分页（`query` 省略或为空）时，不走向量/全文/标签检索，直接按 `created_at` 倒序返回列表；`tag` 过滤走精确匹配。适合巡检翻页与筛选栏。
- **标签查询**：已确认精确标签名时用 `tags=["海边", "日落"]`（AND）精确筛选；未确认标签名时直接把词写进 `query`（如“海边日落空镜”），标签路按非重叠词项去重计权命中 `tags` 与 `extra_keywords`。
- **全文与文件名查询**：全文路使用词项 FTS5 索引（覆盖 `caption`、`tags`、`extra_keywords`、`description`、原文件名 `filename`、媒体/分类中文词 `category_text`、含键属性的 `attributes` 与 `transcript`），单字词与双字词同样走 BM25 排序。直接输入文件名、文件名片段、资产编号（`as_...`）或哈希前缀都能检索，编号/哈希直达时 `match_reason.exact` 为 `"asset_id"`，文件名精确片段命中时 `exact` 为 `"filename"`。
- **单字与短词查询**：单字词（如“船”“街”）已支持词项检索与词法覆盖；多词查询按非重叠实义词加权覆盖，避免单个泛词或 1 字词把无关素材抬入结果。
- **否定说法**：查询里写“无人声的背景音乐”“不要水印”时，否定词（如“人声”）不会作为正向加分词，且带有对应标签/关键词的素材会被准入阻断（不作为正常命中，也不进入 `weak_items`）。若显式传了冲突的 `tags` 参数，以显式 `tags` 参数为准。
- **自然语言问句**：如“适合做片尾的温暖日落空镜”，同时参与标签、全文、文本语义与视觉语义四路召回；融合成候选池后先过相关度准入门槛（词法覆盖/文件名精确达到 0.5 门槛，或文本/视觉相似度达到按模型校准的阈值），再按语义为主、标签为辅重排；已通过文本绝对门槛（`matched_by="text_sim"`）的候选只受文本门槛约束，不会被视觉放大分的相对截断淘汰。无关查询返回零命中；模型不可用时在 `notes` 给出 `vector: unavailable` / `visual: unavailable`。
- **显式过滤与查询文字**：`media_type` / `category` / `tags` 等参数是硬过滤，始终优先且不会被查询文字或否定解析改写；即使查询里写了“视频素材”，传 `media_type=audio` 也只返回音频。
- **零命中弱相关参考（D-096 / D-098）**：非空文本查询按正常门槛没有结果（`total=0`、`zero_hit=true`、`items=[]`）时，可能附带独立的 `weak_items`（最多 5 条，**按语义接近度降序**，忽略 `sort`），候选来自同一批硬过滤范围内被准入门槛拒绝且未命中否定词的素材，仅当文本相似度 ≥ 0.47（音频为 0.50）或视觉相似度 ≥ 0.42 才纳入。`weak_items` **不计入 `items`/`total`/`zero_hit`**，只是“弱相关”提示而非正常命中；传图搜图不做弱兜底，其 `weak_items` 恒为空数组。
- **词表别名（原词保留 + 加法扩展，D-102）**：若服务端配置了 `config/vocabulary.json` 的 `aliases`，服务端按最长匹配、ASCII 整词边界识别命中的别名后，**保留规范化原查询不变**，把命中的规范词作为补充查询变体排在显式 `query_variants` 之后加入加法检索（与显式变体共享最多 6 个补充变体槽位，每次查询实时读词表、词表损坏时按无别名降级）。原词能命中的标签/全文/语义证据不会被替换或稀释，规范词的标签与语义命中作为补充证据合并；不改写 `media_type` / `category` / `tags` 等硬过滤，也不改写入库标签。
- **轻量多样性（`diversity="light"`，D-100）**：默认 `off` 不做多样性重排；只有用户反馈“前排结果重复镜头太多、想多看几种画面”时才传 `diversity="light"`（保持 `sort="relevance"`）。它只对已准入结果的前 50 条做轻度打散，第 50 名之后的顺序不变，因此总命中数 `total`、零命中与 `weak_items` 都不变；翻页直接传相同 `diversity="light"` 与递增 `offset` 即可，跨页不会重复或漏项。传图搜图或按时间排序（`created_at_desc`/`created_at_asc`）下不生效。
- **排序模型说明**：检索默认准入与排序策略由服务端按评测门禁决定（D-100 多视图与 LTR 排序器达标才切默认）；调用方无需也不应传入任何内部排序器开关参数，显式硬过滤、`tags` 精确 AND 与 `zero_hit_stage` 处理方式不受排序器切换影响。
- **传图搜图与 `match_mode`（D-102）**：适合“找同场景/同构图素材”或“找近似同款”。查询图由图像模型视觉塔编码后，与库内图片原图、视频封面图像向量做余弦相似度。`match_mode` 两档：
  - `similar_scene`（**默认**）：找同场景、同构图或画面氛围相近的图片/视频封面，`chinese-clip-vit-b16` 门槛为 **`0.83`**（经真实库 22 个跨场景查询 × Top-8 目视核验校准，奇偶分半返回结果相关率均为 1.000）；库内没有同场景其它素材时宁可零命中也不塞无关场景。
  - `near_duplicate`：找同一素材的近似克隆/压缩缩放版本，`chinese-clip-vit-b16` 门槛为 **`0.90`**（D-095 原严门槛，完整保留原行为）。需要旧版严格 0.90 行为时显式传 `match_mode="near_duplicate"`。
  `media_type`/`category`/`tags`/`exclude_tags`/`status`/`owner`/`batch_id`/`duration_min/max` 与文本检索一样是硬过滤；`media_type=audio` 恒零命中并给出提示。模型不可用或查询图编码失败时返回零命中、`notes=["visual: unavailable"]` 并在 `hint` 说明，不影响文本检索。传图搜图不支持 `query`/`query_variants`/`exclude_terms`/`exclude_asset_ids`（“参考图 + 文字补充”目前请用文字把画面要点写进 `query` 或用显式 `query_variants` 检索）。

## 3. 结果解读

`search_assets` 与 `search_by_image` 返回结构相同：

- `items`：每条是完整资产字段（同 `asset.json`）加 `match_reason` 与 `vector_status`；
- `total` / `limit` / `offset`：通过相关度准入门槛后的结果总数与分页信息（不是把全部候选都算入；空查询列表时等于硬过滤后的列表总数；传图搜图为画面相似度 ≥ 门槛的结果总数）；
- `match_reason`：`routes` 命中路线数组（取值 `tag` / `fulltext` / `text` / `visual`；传图搜图固定为 `["visual"]`）、命中的 `tags`、`keywords`、`fulltext_terms`、`text_sim`/`visual_sim`（语义向量已算出的候选会给出数值，但 `routes` 只标真实召回路线），以及 `exact` 精确命中类型（`caption` / `extra_keywords` / `attributes` / `filename` / `asset_id` / `null`）；
- `notes`：降级说明；`vector: unavailable` 表示文本向量不可用，`visual: unavailable` 表示视觉向量不可用；
- `zero_hit`：`total=0` 时为 `true`（即使有 `weak_items` 也保持 `true`）；
- `zero_hit_stage`：零命中原因阶段（非零命中为 `none`）：`hard_filter_empty`（硬过滤候选池为 0）、`vector_not_ready`（向量检索不可用）、`no_candidate`（四路未召回到候选）、`admission_rejected`（有候选但被相关度门槛拒绝）；
- `stage_counts`：各阶段计数对象：`hard_filter_pool`（硬过滤后总池数）、`tag_route`、`fulltext_route`、`text_route`、`visual_route`（四路召回数）、`fused`（融合候选数）、`admitted`（最终准入数，等于 `total`）；
- `weak_items`：零命中弱相关参考（最多 5 条，按语义接近度排序），不要当作确定命中直接断言给用户；
- `hint`：按 `zero_hit_stage` 给出的针对性建议（过滤池空才建议放宽过滤，门槛拒绝则建议换主体/场景词或同义说法）；
- 每条资产的 `vector_status` 为 `text`/`image` 的 `pending|ready|failed|unavailable`。

零命中按 `zero_hit_stage` 做一次受控重试闭环（比盲目多次重搜或乱删硬过滤更准）：
1. `hard_filter_empty`（`stage_counts.hard_filter_pool == 0`）：确实是筛选条件或显式排除范围太严，才建议减少 `tags`、放宽 `media_type`/`category`/`duration`、确认 `status`（归档需传 `archived`），或减少非必要的 `exclude_asset_ids`。
2. `no_candidate`：硬过滤池里有素材但没召回到候选，优先换同义词、口语说法、拆短查询、改用文件名/单字关键词，或一次带上 2–3 个 `query_variants` 重试。
3. `admission_rejected`：有候选但没过门槛，先看 `weak_items` 核对是否接近，再补充更具体的主体/场景词或传 `query_variants` 换说法；**不要为了出结果把用户明确限定的 `tags` 或 `exclude_terms` 删掉**。
4. `vector_not_ready`：先检查 `notes` 中的模型提示，提示主人运行 `cubby doctor` 或 `cubby models pull` 补齐模型。
典型多轮协作技巧：用户说“刚才第 2 条那种不要，换个更安静的”时，传相同 `query`（或改写后的主体词）、把不要的资产编号放进 `exclude_asset_ids`、把“人声”等放进 `exclude_terms`（或写进 `query` 的否定句），一次调用即可返回新结果，无需先归档素材。

## 4. 下载流程

1. 调用 `get_download_url`（入参 `asset_id` 与可选 `variant=original|preview|proxy`，默认 `original`）。
2. 返回 `download_url`、`object_key`、`mime`、`size_bytes`、`suggested_filename` 等；对 `download_url` 发 HTTP `GET` 流式下载（签名 URL 900 秒内可重复使用，不支持目录列表或任意路径读取）。
3. `preview` 仅视频/音频有；`proxy` 仅上传过代理文件的音视频有；不存在返回 `NOT_FOUND`。
4. 也可使用 CLI：`cubby download <asset_id> [-o 文件] [--variant original|preview|proxy] [--force]`。
5. REST 媒体接口 `GET /api/assets/{asset_id}/media?variant=...` 支持单段 Range（返回 206 或越界 416）。

## 5. 常见错误

- `INVALID_ARGUMENT`：过滤值、分页、`image_key` 格式超出约束，`query_variants` 超 4 个或含空串、`exclude_terms` 超 20 个、`exclude_asset_ids` 格式非 `as_` 加 12 位小写十六进制，传图搜图误传 `query`/`query_variants`/`exclude_terms`/`exclude_asset_ids`/`sort`/`diversity=light` 或非法 `match_mode`，按 `details.errors[]` 修正；
- `UNSUPPORTED_MEDIA`：传图搜图 Content-Type 非 JPEG/PNG/WebP、实际格式不一致、图片解码失败或像素超过上限；
- `PAYLOAD_TOO_LARGE`：传图搜图请求体或预览对象超过 10 MB；
- `NOT_FOUND`：资产 ID、该变体对象或 `image_key` 对应查询图片对象不存在；
- `UNAUTHORIZED` / `FORBIDDEN`：令牌缺失、失效或权限不足（`/mcp` 一律需 `Authorization: Bearer <令牌>`；Web 会话需先登录换取 Cookie，同时带 Bearer 时以 Bearer 为准）。

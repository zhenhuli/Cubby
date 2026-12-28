# 更新日志

本文件记录 Cubby 面向用户的版本变化。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [Semantic Versioning](https://semver.org/lang/zh-CN/)。

## [Unreleased]

## [0.3.0] - 2026-12-28

### Changed

- **已知近域负例边界人工放行与性能基线实测确认（D-105，用户 2026-12-25 拍板）**：
  - 用户确认接受 `queries_v2` 负例通过率 **67/69（0.9710）**、原 64 条集 **20/21** 作为本次发布的已知近域边界（剩余 2 个独立近域负例：`咖啡馆里的爵士乐`、`夜晚摩天轮灯光缓慢旋转`）上线。`NEGATIVE_PASS_FLOOR = 1.00` 与 `0.51/0.59/0.44/0.5` 冻结门槛、准入代码逻辑及官方 `eval_retrieval.py` 门禁判定均不修改——官方 CLI 评测仍如实报告未达 1.00 并返回 `exit=1`；本次放行仅限该已知边界，发布说明须向使用方披露。
  - **5 万资产性能基准实测达标（D-105）**：标准 `scripts/bench.py` 在当前 HEAD 实测 `fake`（60 s 20 客户端混合并发）与 `real`（真实 ONNX 编码查询）9 项硬指标全部达标、混合错误率 0：fake 热检索 p95 197.86/233.18 ms（目标 ≤800）、混合检索 p95 1552.73/1232.72 ms（≤2000）、RSS 279.14/277.93 MB（≤2048）；real 热检索 p95 354.71/324.15 ms、RSS 624.06/624.62 MB。同机背靠背大样本对比改造起点 `v0.2.0`（`92e6b8d`）：HTTP 列表 p95 +3.3%、媒体 p95 -2.8%，热检索大样本 p95 +13.3%（fake，p95 191.91 vs 169.44 ms）与 +7.2%（real 两轮均值）均在 20% 红线以内，RSS 变化 ≤0.8%。中位数约 +14% 的 fake 增量归因于 `rank_tag_matches` 外层 5 万行扫描算相关 `EXISTS` 子查询的 SQL 成本（Python 特征计算反而减少），不影响当前规模使用。
  - **多视图满配已知边界如实记录**：5 万文本资产写入 `summary`/`keyword`/`detail:0` 共 20 万条向量时，热检索 p95 223.40 ms、混合检索 p95 1853.74 ms、RSS 594.95 MB 均达标；仅“首次冷查询一次性加载 20 万条向量”耗时 3564.01 ms 超过 3000 ms 参考线（一次性反序列化并拼接约 410 MB 矩阵所致，缓存预热后正常；当前约 190 资产的正式库完全不受影响）。
- **传图搜图默认模式改为 `similar_scene`、词表别名改为“原词保留 + 加法扩展”（D-102/D-103，Phase 3，默认行为变化已明示）**：
  - `search_by_image`（MCP）与 `POST /api/search/image`（REST）不传 `match_mode` 时默认使用 **`similar_scene`**（找同场景/同构图素材，`chinese-clip-vit-b16` 门槛 **0.83**，`no_match` 文案为“未找到画面相似或同场景的素材…”）；原 D-095 固定 **0.90** 严门槛找近似克隆的行为完整保留为显式 **`match_mode="near_duplicate"`**（`no_match` 文案不变）。传图排序固定相似度降序、`weak_items=[]`、硬过滤与权限/只读/降级规则不变。22 个真实跨场景查询服务端全量非自实测（100% 人工目视分级、0 未标）：默认 `similar_scene` 返回 86 个非自结果（47 个严格同场景 grade 2 + 39 个同大类强相关 grade 1，**0 个无关 grade 0**，`P@ret=1.000`），15/22 查询有非自命中；`near_duplicate` 仅 3/22 查询有非自命中但严格 grade 2 纯度达 95.24%（20/21）。Web UI「以图搜图」不传 `match_mode`，自动采用新默认同场景模式。
  - **D-092 词表 `aliases` 语义修订**：不再把查询中的别名破坏性替换成规范词，而是保留规范化原查询（`query`、词法覆盖分母、直达判断、用量 `query` 全部用原词）并把命中的规范词作为补充变体追加检索（排在显式 `query_variants` 后，合计 ≤6 个槽位）。真实库快照临时配置别名 `仓库→自动化仓储车间` 实测：原查询 56 个结果 56/56 全保留（6 个原词标签命中 6/6 保留）并新增 6 个规范词命中（共 62）；对照旧替换式检索（直接搜 `自动化仓储车间`）只返回 42 项且原词标签命中保留 0/6。正式库当前 `aliases` 为空，默认线上行为不受影响；别名配置在 Web UI 保存后立即生效，词表损坏按空别名降级。
- **Phase 2 默认开关与模型决策（D-100 规格 / D-101 真实实测结论，默认行为对用户透明可控）**：
  - 模型擂台 4 组候选（现役 `bge-small-zh-v1.5`、`bge-m3`、`bge-large-zh-v1.5` 空前缀与官方查询前缀两组）硬预算全部通过（量化 ONNX ≤569.7 MB ≤600 MB；生产 CPU `encode_query` p95 2.50–41.05 ms 远低于 150 ms 上限），但规则栈精度无候选全面优于现役模型：`bge-m3` 与 `bge-large` 的 `queries_v2` Hit@5 分别为 0.9767/0.9535（低于现役 1.0，且各有 1/2 条 `must_hit` Top10 漏失），`bge-large` 官方前缀版负例升到 68/69 但正向 Hit@5 跌至 0.7209（12 条 `must_hit` 全漏）。**默认 `vector.text_model` 保持 `bge-small-zh-v1.5` 不变**，未新增内置模型卡、未改 0.51/0.59/0.44/0.5 冻结门槛，候选权重仅在仓库外评测目录。
  - **LTR 默认不开启**：`DEFAULT_RANKER_MODE` 保持 `"rule"`，仓库内**不包含** `ltr_params.json`（`pyproject.toml`/`MANIFEST.in` 已支持打包 `retrieval/*.json`，留待未来 CV 达标后启用）。严格按 D-100 的 5 折外层 + 3 折内层簇隔离 CV 在真实 `SearchService` 线上链路上评估 OOF：内层 5 折在 `tau≤0.85` 内全部无法零误报；OOF 69 条 confirmed 负例通过率为 0.8841（61/69，规则栈为 66/69），迁移正例 `Hit@5=0.8837`（规则栈 1.0）、`Recall@10=0.8837`（规则栈 0.9922），配对 bootstrap 显著回退；独立 held-out 文件名（`Hit@1=1.0`）、单字（`Hit@5=1.0`）与过滤零泄漏三项通过，但负例、正向下限与合成 fixture 门禁未过。按约定未放宽阈值、未挑参数凑数。
  - **`MULTIVIEW_ENABLED` 默认保持 `True`**：擂台 B 组（多视图开启）与 A 组（单视图）在 4 个底座模型 × 4 个数据集（`v2`/`q64`/文件名 190/单字 6）上规则栈逐条 `top_ids` **0 差异**、相对基线 0 新增负例误报与 0 正向回退。当前活跃库 190 条小于 `ROUTE_K=200`，规则栈下多视图合并对结果增量为 0；保留开启用于预编码视图向量、支撑 LTR 特征与未来 >200 资产规模的召回扩展。
  - 难负例经用户确认正式扩编：48 条精选难负例（核心主体词在活跃资产文本域 0 出现）与原有 21 条合并为 69 条 confirmed 负例，写入仓库外 `queries_v2.jsonl`（共 112 条，绑定当前 `library_signature`）。规则默认下负例通过 66/69（0.9565），3 条误报（`rn_jazz`、摩天轮语义过线、注塑机视觉分刚过 0.44）按 1.00 零容忍门禁如实拦截（官方 CLI 在 `queries_v2` 与原 64 条综合集上 `verdict.code=1`），正向 `Hit@1=Hit@5=1.0`、文件名 `Hit@1=1.0`、单字 `Hit@5=1.0`、过滤 19 零泄漏保持不退。更正此前估计：`hn_harp`（竖琴）Top1 为音频受 `audio_text_floor=0.59` 约束，规则栈下未误报。
  - 离线校准脚本 `calibrate_retrieval.py` 在检测到 LTR 报告或 `DEFAULT_RANKER_MODE='ltr'` 时输出提示（并在 `--out` JSON 附 `ltr_mode_note`），说明规则门槛网格仅是反事实模拟；规则模式下输出保持不变。`eval_kit` 模型准备改为实体复制（`shutil.copytree`，去掉 `os.symlink`）防止临时目录清理沿链接触及源模型，向量就绪校验支持按模型与启用视图精确核对新鲜度（≥99.5%）。
  - Git 规则更新：依用户明确指令（D-101）允许本地 `git commit`，仍严禁 `git push`/PR；真实金标、模型权重与评测报告均放仓库外，不入 Git。

### Added

- **`search_assets` 三个调用方显式检索参数与传图 `match_mode`（D-102/D-103，Phase 3，Schema 保持 v7 不迁移）**：
  - `search_request.json` 从 14 扩为 **17 个可选属性**（`additionalProperties=false` 不变，3 个新参数均带中文 `description` 与 `examples`），MCP `search_assets`、REST `GET /api/assets`（支持重复参数与逗号分隔）与服务层 `search` 同步支持；`filter_args` 的 9 个硬过滤键不变，服务端绝不按查询文字或变体自动改写 `media_type`/`category`/`tags`/`exclude_tags` 硬过滤，也不修改公开 `search_response.json` 与 `match_reason` 键结构。
  - **`query_variants`**（数组，`maxItems=4`，元素长度 1–1000）：由 Agent 传入 2–4 个同义改写/上下位/英文说法，原 `query` 永远保留；文本塔与视觉文本塔对 `[query, *variants]` 各做**一次批量编码**（≤7 条）并复用变体行向量不重复编码；四路候选主路优先保序合并，语义分与变体词项在**各自独立分母**下的词法覆盖取 `max`（绝不稀释主查询覆盖分母），规则栈下多路变体命中给予上限 `0.03` 的一致加分（同步 `CandidateScore.score` 保持诊断一致；LTR 与按时间排序不叠加）。`match_reason` 如实列出变体命中的标签/全文词；内部 `search_with_diagnostics` 输出 `original_query`/`applied_aliases`/`alias_variants`/`query_variants`/`neg_terms`。Schema 校验先于列表清洗（空串元素按 `minLength=1` 拒绝）。
  - **`exclude_terms`**（数组，`maxItems=20`，元素长度 1–40）：显式负向准入阻断，复用否定词匹配规则（只查标签与补充关键词、`无/非/不/未` 前缀豁免、1 字精确相等），被阻断项不进 `items` 也不进 `weak_items`（规则栈与 LTR 栈一致），`hard_filter_pool` 不变；隐式否定词继续让位于显式 `tags`，**显式 `exclude_terms` 不被 `include_tags` 豁免**；`query=""` 时忽略。
  - **`exclude_asset_ids`**（数组，`maxItems=200`，元素匹配 `^as_[0-9a-f]{12}$`）：SQL `NOT IN` 下推到候选范围（空查询与非空查询、四路召回、全文下推、编号/哈希直达、`hard_filter_pool` 与分页全部同步排除）；只排除本次检索结果，不归档/不改资产状态，不存在的合法 ID 幂等忽略；全部排除导致池为 0 时 `zero_hit_stage="hard_filter_empty"`。
  - **`match_mode`**（传图专属参数，不进 `search_request.json`）：枚举 `similar_scene`/`near_duplicate`、默认 `similar_scene`（`0.83`）；MCP 工具 Schema 声明 `default` 与 `enum`，REST `?match_mode=...`，在读取图片请求体前完成校验。传图不支持 `query`、非 `relevance` `sort`、非 `off` `diversity` 及非空的 `query_variants`/`exclude_terms`/`exclude_asset_ids`（非法值 `INVALID_ARGUMENT` 且 `guide="search"`）。
  - 使用边界说明：`query_variants` 应传**同意图**的同义说法（口语/错字/跨语言 16 组实测目标标签 Top-10 命中总和 12→118、16 升 0 降、8 组从零命中救回；43 条 confirmed 正向配真实同义变体 `Hit@5=1.0`、`MRR@10=1.0` 保持）；若硬塞完全无关主题词作变体，目标证据虽不稀释、准入不丢，但会引来变体自身的强匹配候选竞争 Top 位次。视觉文本塔 `model_quantized.onnx` 为 int8 量化模型，单批第 0 行向量与单条编码有约 2.5% 余弦量化数值微差（fp32 文本塔位级不变），跨调用 `visual_sim` 可能有 ±0.01 微差（详见 D-103）。
  - **验证记录**：全量 pytest **909 passed**（退出码 0），官方覆盖率门禁总分支覆盖率 **95.06%**、五核心组 98.35%/93.06%/98.48%/97.48%/96.19%；默认官方 CLI 5 组与 Phase 2 质量指标逐项一致（正向 Hit@5=1.0、过滤 19 零泄漏、负例仍 **66/69=0.9565**，综合集 `exit=1` 唯一原因仍是 confirmed 负例 1.00 零容忍线未通过，红线未放宽）；默认省略与显式空数组 112/112 返回字典相同；正式源库只读评测前后指纹零变化。所有金标、接触表与报告在仓库外 `<数据目录>/eval/b0_phase3/`，未进 Git。
- **Schema v7 与多视图向量存储/编码/召回（D-100/D-101，已实现并默认启用）**：
  - 迁移 7 对 `asset_embeddings` 做纯 SQL 表重建：`view TEXT NOT NULL DEFAULT 'full'`，主键扩为 `(asset_id, modality, model, view)`，新增 `(modality, model, view, asset_id)` 索引，保留级联外键；迁移前自动备份、单事务完成（v1–v6 迁移历史不变），`SCHEMA_VERSION=7`。
  - 文本多视图拼装与哈希隔离（`embedding/views.py`）：`full` 完全沿用原 `compose_text` 与哈希公式（升级后存量新鲜 `full` 向量不重编码直接复用）；新增 `summary`（≤160 字）、`keyword`（≤220 字、空则不生成）与 `detail:0`/`detail:1`（剥离首段后 480 字滑窗、≥20 字才生成），非 `full` 哈希加 `hash_key@view` 域隔离。worker 仅增量编码缺失/哈希失效视图（合成一个批次编码，单事务写入并清理废弃视图与旧模型残留行，批次失败不半量提交）；修改描述 220 字配额之后的后段内容也会触发文本向量失效重算。`VectorCache` 按 `(modality, model, view)` 缓存，健康度/`vector_status`/就绪查询只统计 `view='full'` 主视图。
  - 文本语义路多视图合并（查询只编码一次）：合并 `full` 与各非空额外视图 Top200，按跨视图最高余弦排序取前 200 作为文本路 ID 序列；`match_reason.text_sim` 与规则栈语义分严格仍取 `full` 主视图分，多视图路由归属按合并后文本路 ID 集判定，非 `full` 视图缺失不触发 `vector: unavailable`。
- **轻量多样性重排 MMR `diversity`（D-100/D-101，已实现，默认 `off`）**：
  - 公开检索契约 `search_request.json` 新增第 14 个可选入参 `diversity`（枚举 `off`/`light`，默认 `off`），支持 MCP `search_assets`、`GET /api/assets` 与服务层 `search`。仅在 `diversity="light"`、`sort="relevance"`、非空文本查询时生效：首条结果锁定不变，对已准入前 50 候选按 `0.85*q_sim - 0.15*max_pair_sim` 贪心打散后拼接第 51 名起原序形成完整全序再分页，跨页无重漏、`total`/`weak_items`/`match_reason` 不变，候选两两相似度直接复用已加载 `full` 向量矩阵点积、不重编码文本。
  - 传图搜图不支持该参数：MCP `search_by_image` Schema 不含 `diversity` 且拒绝额外字段；REST `POST /api/search/image` 对非 `off` 的 `diversity` 返回 `INVALID_ARGUMENT`（`field="diversity"`）。Web UI 不新增开关（不传参等价 `off`）。
- **LTR+Platt 排序器运行时与离线训练库（D-100/D-101，代码已交付并充分测试，线上默认关闭）**：
  - 纯 numpy 运行时 `retrieval/ltr.py` 与接线（16 维固定特征 `LTR_FEATURE_NAMES`、标准化 + sigmoid 打分、严格 JSON 参数校验与进程内缓存）：依次保留 `negated` 否定阻断、`direct_hit` 与 `field_exact ≥ lexical_floor` 直通（标 `matched_by="field_exact"`），其余按 `score_ltr ≥ tau` 准入；LTR 下不做 0.83 视觉相对截断，`sort="relevance"` 按 `score_ltr` 排序且 `direct_hit` 置顶。空查询与传图搜图不走 LTR，不新增公开请求参数。
  - 参数缺失/损坏/特征名不符/`scale≤0`/`tau` 越界时自动回退规则栈并在响应 `notes` 写入 `"ranker: fallback_rule"`；补模型提示只在向量确实不可用时生成，不会因 LTR 回退误导用户执行 `models pull`。离线侧新增 `scripts/eval_kit/ltr_train.py`（PU 标签与查询内/全局均衡权重、哈希簇隔离分折、确定性零初始化 L2 逻辑回归、`tau` 与 `lambda` 内折选择）。

### Fixed

- **纯视觉弱擦线负例误报收窄与 Cross-Encoder 离线评估结论（D-104，冻结门槛与 1.00 负例红线均不变）**：规则栈准入门新增“纯视觉弱擦线文本佐证门”——非直达/精确/词法豁免、词法覆盖为零且 `visual_sim` 处于弱擦线区间（`0.44 ≤ visual_sim < 0.50`）时，若文本塔明确给出低于 `0.40` 的分数（`VISUAL_TEXT_CORROBORATION_FLOORS["bge-small-zh-v1.5"]`），则不予单独准入（`visual_sim ≥ 0.50` 强视觉命中与 `text_sim=None` 降级检索不拦截）；被拦候选保留原始 `text_sim`/`visual_sim` 证据，在零命中时照常进入 `weak_items` 弱参考。正式库只读快照官方 CLI 实测：`queries_v2` 负例通过率由 **66/69（0.9565）提升至 67/69（0.9710）**，`exit=1` 唯一原因仍为未达 1.00 负例红线，正向 `Hit@1=Hit@5=1.0`、过滤 19 零泄漏、原 64 条集（仍 20/21）/文件名 190/单字 6/合成 fixture 全部与此前逐项一致，正式源库零写入。剩余 2 个独立近域负例（`rn_jazz`、`hn_ferris_wheel`）处于当前模型正负重叠区，保留 `NEGATIVE_PASS_FLOOR = 1.00` 如实告警，不做牺牲同义召回的窄窗口过拟合；Cross-Encoder 离线验证（`bge-reranker-base` 与 `bge-reranker-v2-m3`）因纯 CPU 复核延迟达每次查询数秒级且窗口脆/误伤单字切片，明确不引入，不新增重排模型或 pip 依赖。
- **检索参数 Schema 报错的指南指向错误（D-102/D-103）**：`validate_schema` 原固定以 `guide="ingest"` 调 `raise_invalid`，导致 MCP/REST 检索请求参数违反 `search_request.json` 时 `error.details.guide` 误指 `"ingest"`（误导 Agent 去读入库指南）。现 `validate_schema` 新增默认参数 `guide="ingest"`（入库、词表等既有调用完全不变），`normalize_filters` 显式传 `guide="search"`，检索与传图 Schema 报错统一返回 `guide="search"`。
- **直达结果排序置顶（D-101）**：修复 `asset_id` 精确或 ≥12 位唯一哈希前缀 `direct_hit` 只直通准入但在 `sort="relevance"` 下未固定排最前的问题（测试哈希向量碰撞时直达目标偶发被挤到第 2 名）；现规则栈与 LTR 模式下 `direct_hit` 均排在 `relevance` 结果首位（显式按时间排序不受影响）。
- **后段描述更新未触发向量重算**：原失效比较只看 `compose_text` 前 220 字描述配额，现改为比较全部多视图拼装文本，后段描述修改会正确失效并重新编码。
- **离线训练脚本两处健壮性缺陷（`scripts/eval_kit/ltr_train.py`，仅离线评测使用）**：修复 `relevance_grades` 为元组对序列时误调 `.items()` 的 `AttributeError`；修复大 `lambda_reg/N` 下固定学习率导致 L2 梯度发散为 `NaN` 的问题（限制步长上界 `min(lr, 0.9/(1+lambda/N))`，常规小正则样本量下步长仍为 0.5 不变），并对非有限梯度显式报错。

- **检索确定性硬伤清零（D-098，Phase 1，Schema 迁移 v6）**：
  - 新增词项 FTS 表 `assets_token_fts`（FTS5 `tokenize='unicode61'`，索引写中文单字+连续重叠二字 token、英文小写整词，查询端中文 ≥2 字走连续二字短语、英文走 `"w"*` 前缀匹配，不依赖表级 prefix 索引以保证跨环境兼容），全文路改为单条 SQL 全局 BM25 排序并将硬过滤下推后再 `LIMIT`，消除短词按 `asset_id` 截 200 抽样与无 BM25 问题；`assets_fts.tags` 不再混入 `extra_keywords`（消除关键词 2.0 双倍 BM25 权重）；原文件名 `source_filename`、媒体/分类中文通用词与含属性键/布尔双语义的属性文本入索引，支持文件名片段、单字词、分类词与 `asset_id`/文件哈希前缀直达。
  - 标签路 SQL 改为按查询非重叠词项 `EXISTS` 去重计权，消除单字标签子串 SUM 累加挤占精确标签。
  - 查询计划 `parse_query_plan`：保留 1 字中文词（权重 0.5 加权覆盖），非重叠实义词项进覆盖分母（短语锚点只作补充），剥离虚词与泛词并防空集回退；支持否定解析（`不要X`/`无人声的X`），否定对象不加分且命中其标签的候选被准入阻断（不改显式 `tags` 硬过滤，显式参数冲突时优先）。英文词覆盖按词边界匹配。
  - 文件名/文件名片段命中给高 `field_exact`；融合候选补全未进语义 Top200 的真实向量余弦分；修订相对语义截断仅作用于 `visual_sim` 准入候选（不再因视觉放大分淘汰已达文本门槛候选）。
  - 词法豁免一致性约束（D-099，经真实 B0 首轮复测验证）：`tag_coverage`/`fulltext_coverage` 须达到 0.5 覆盖门槛且满足“完全覆盖（≥1.0）或具备语义支撑（达文本/视觉门槛）”才可豁免；部分覆盖且无语义支撑时顺延走 `text_sim`/`visual_sim` 规则（`field_exact` 文件名/标题精确与 `asset_id`/哈希直达不受限，冻结门槛 0.51/0.59/0.44/0.5 与权重数值不变）；`'里'` 归入虚词边界、`'声音'` 模态泛词退出分母（单搜回退保留）。
  - 文本检索响应新增可选 `zero_hit_stage` 与 `stage_counts`，`hint` 按真实阶段生成针对性提示；`weak_items` 改为按语义接近度排序并排除否定候选；`match_reason.exact` 支持 `filename`/`asset_id`。
  - Web 搜索框增加输入法组合态保护（`compositionstart/end` 与 `isComposing` 期间不发请求、上屏即搜）；「下载原文件」带 `download=1` 记录真实下载用量（预览播放不计）；检索请求 13 个参数全部补 `description`/`examples`，MCP 指令明确 `section=all` 只含摘要、要求按需拉取 `guides` 正文，工具描述去除内部术语并给出零命中处理指引。

- **评测与门禁可信度治理（D-097，Phase 0，不改线上检索代码）**：真实库评测改用 SQLite backup API 取一致性快照（防 WAL 丢数据），评测前自动补齐所选模型文本/图像向量并强制校验新鲜向量覆盖率 ≥99.5%（不足即报错，不再拿纯词法冒充新模型评测）；3-gram 泄漏自检按来源分级（`usage` 真实查询豁免，`fixture`/`variant` 阻断阈值升至 0.85、0.6–0.85 转警告并覆盖标签/关键词）；confirmed 负例通过率目标线由 0.95 提至 **1.00**，新增 confirmed 正例 `must_hit` Top10 全漏单条阻断；Top10 快照改为只报告不阻断；基线回归支持配对 bootstrap 95% 置信区间（兼容旧基线阈值法）；指标新增 `hit_at_1`、`precision_at_5`、`miss_zero_rate`、`unjudged_at_10` 与可选 `relevance_grades`/`judged_pool`；real 空查询过滤用例改用生产过滤 SQL 动态计算期望总数（冻结 `expected_total` 过期只提示不冤判，可显式 `strict_expected_total`），支持显式绑定库签名的 `zero_hit` 负例跨库漂移转入 `stale` 观测区；废除打标自比（拒绝 `current_metadata` confirmed 金标，`eval_tagging --mode real` 仅在传入非库导出复制的独立 `--actual` 时计算 P/R/F1，未传时仅输出元数据完整度检查且对照指标为 `null`）；离线校准默认按素材簇确定性切分 train/validation，并补齐 `_simulate_item` 返回的 `result.top` 使模拟门禁与线上同口径；`build_eval_set.py` 去输入法拼音碎片并派生文件名盲测集，新增 `scripts/build_b0_eval.py` 在仓库外构建 B0 基线包。按用户全局规则本阶段不自动执行 `git commit`。

## [0.2.0] - 2026-12-22

### Added

- **泛化召回改善（D-096）**：强化入库契约与 MCP 指令，新增泛化检索视角（主体上位类别、同义词/口语词/英文词、场景、动作、用途）和机器人/科技类示例，要求入库后按大类别/子类/场景动作/用途口语四类查询自测；`create_asset`、重复入库与 `update_asset` 响应顶层新增非阻断 `quality_warnings`（描述偏短、标签少于 3 个、缺 `extra_keywords` 或 `attributes`，不改变严格校验）；文本查询零命中时新增独立 `weak_items`（最多 5 条，`text_sim ≥0.47` 或 `visual_sim ≥0.42` 的被拒候选，按重排总分降序），不计入 `items`/`total`/`zero_hit`、不改变评测与负例口径，Web UI 以虚线「弱相关参考」分区展示；传图搜图不做弱兜底（`weak_items` 恒为空）。不改数据库 Schema、依赖、模型、MCP 工具或严格门槛/权重。
- **传图搜图（D-095）**：新增 MCP `search_by_image`（第 14 个工具，只读）与 REST `POST /api/search/image`（读权限，请求体直接为 JPEG/PNG/WebP 图片字节，≤10 MB、≤4000 万像素），Web UI 素材库搜索区新增「以图搜图」按钮与查询图片预览条。查询图片经当前图像模型（默认 `chinese-clip-vit-b16`）视觉塔编码并归一化，与库内图片原图及视频封面向量做余弦相似度，按开发库 13 条视觉素材 / 65 个变形查询校准的保守门槛 `0.90` 过滤，固定按画面相似度降序分页；支持与文本检索相同的 `media_type`/`category`/`tags`/`exclude_tags`/`status`/`owner`/`batch_id`/`duration_min/max` 硬过滤，不接受 `query` 与非 `relevance` 的 `sort`，音频不参与。返回结构与 `search_assets` 相同，`match_reason.routes=["visual"]`、`visual_sim` 为画面相似度；模型缺失或查询图编码失败返回零命中、`notes=["visual: unavailable"]` 与提示。查询图片不入库、不修改资产与向量（REST 仅内存处理，MCP 通过 `get_upload_url(purpose=preview)` 上传的查询图按孤儿对象宽限期回收），仅记录一条 `search` 用量；不新增模型、依赖或数据库迁移。
- **图片/视频封面感知哈希近重复检测（D-094）**：新增 pHash DCT-63 感知哈希（居中裁剪 8% 去边后 32×32 灰度 DCT 低频系数，汉明距离 ≤12 判定近重复），覆盖图片原图与视频封面、同媒体类型比较，音频不参与；`create_asset` 新建响应增加顶层 `near_duplicates`（最多 5 条，仅提示不阻止创建，精确重复时为空）；新增 `GET /api/assets/{asset_id}/near-duplicates` 与 Web UI 详情「相似素材」卡片；视频换封面时自动重算，存量由每日维护每轮最多补算 200 条；新增迁移 5（`asset_visual_hashes` 表）。
- **DB + objects 一致性备份与恢复（D-093）**：新增 `cubby backup [-o <zip>] [--home <目录>] [--json]` 与 `cubby restore <zip> [--home <目录>] [--json]`。备份用 SQLite backup API 取一致数据库快照，再流式打包快照引用的全部对象，附 `manifest.json` 记录格式版本、Schema 版本、素材数及逐文件大小/SHA-256；默认输出 `data/backups/cubby-backup-<时间>.zip`，不覆盖已有文件。恢复先校验清单、哈希、数据库完整性与对象引用，仅允许恢复到尚无数据库与素材对象的目录，校验通过后移入 `data/`；不包含 `config/` 与 `models/`，不常驻后台、不新增依赖。
- **词表别名参与检索查询扩展（D-092）**：`config/vocabulary.json` 的 `aliases` 现在会在自由文本检索时按最长匹配改写为规范词，再进入标签/全文/文本语义/图像语义四路召回与相关度门槛；支持大小写不敏感、ASCII 整词边界、单层不二次扫描，硬过滤参数与入库数据不改写，词表为空或损坏时按原查询降级。真实库评测会同步复制来源词表；隔离词表下真实库 64 条评测可达 Hit@5/Recall@10/MRR@10=1.0000、nDCG@10=0.9989、负例通过率=1.0000，合成集与无词表基线不变。Web UI 词表页与 MCP/契约指南同步说明别名搜索行为。
- **Windows 无黑窗桌面入口（D-081）**：新增 GUI 子系统脚本入口 `cubbyw`（`[project.gui-scripts]` → `cubby_library.interfaces.desktop:gui_main`，由 `pythonw` 宿主执行，等价于 `cubby desktop`，不显示 `cubby.exe` 黑色控制台窗）；参数 `--home/--host/--port/--file-port` 与 `cubby desktop` 一致，参数错误与 `--help` 用系统消息框提示。
- 运行模式与在线切换：新增仅本机内置令牌可用的 `GET/POST /api/server/mode` 与 `/api/config.mode`；Web UI 侧栏底部显示「本机模式 / 局域网模式」，本机身份可打开弹窗查看地址并在线切换，主服务与文件通道同步重新监听并持久化 `config/cubby.json`，切换中防并发、失败自动回滚并返回中文原因（D-075）。
- MCP 新增 `update_vocabulary` 词表维护工具与 `vocabulary` 指南（MCP 工具共 14 个，含 D-095 新增的 `search_by_image`）。
- 内置「本机」主人令牌与令牌页「本机主人」卡片：可复制本机 MCP 配置、重置；令牌明文默认隐藏，仅在创建/重置时一次性展示（D-074）。
- 请求来源防护：Host 白名单、写请求同源校验，不信任代理头。
- 开源配套文档：英文 README、贡献指南、行为准则、安全策略、架构概览、文档地图、文档站配置。
- 每日维护：启动时与每 24 小时自动按保留期清理审计/用量明细，并回收未被引用且超过 7 天宽限期的对象与遗留 `.part` 文件（D-069）。
- 启用新版品牌 logo：由 `Icon.png` 抠出透明底的四格图标，Web UI 侧边栏与登录页品牌位通过同源 `/logo.png` 显示，`/favicon.png`、`/favicon.ico` 同步更新，浏览器标签页与 `cubby desktop` 的 `--app` 应用窗口/任务栏均显示新图标（D-071、D-073）。
- 模型卡与轻量可插拔：`models/<模型名>/model.json` 描述模型的 `arch`（`bert-mean` / `clip` 编码器族）、`dim`、`max_tokens`、`pooling`（mean/cls）、`query_prefix`/`passage_prefix`、`file_groups`、下载源等；内置注册表新增可选模型卡 `multilingual-e5-small` 与 `bge-m3`；自定义 ONNX 模型无需改代码即可接入（D-070）。
- 新增 `cubby models list [--json]`；`cubby models pull` 支持直接传模型名（`text` / `image` / `all` 仍按当前配置解析），自定义模型卡目录可用 `--from` 复制或声明下载源在线拉取。
- `scripts/eval_retrieval.py` 支持 `--text-model` / `--image-model` 指定评测模型。
- **素材库评测体系（D-085）**：新增 `scripts/eval_kit/` 评测器（合成集 31 素材 / 30 查询 + 12 过滤合规 + 8 打标金标、指标聚合与目标线门禁、失败归因、基线/Top10 快照、Markdown/JSON 报告）；`scripts/eval_retrieval.py` 重写支持 `--mode fixture|real`、基线对比、快照对比、稳定性重跑与统一退出码；新增 `scripts/build_eval_set.py`（只读真实库派生仓库外本地评测集）、`scripts/eval_tagging.py`（打标评测，confirmed 门槛与 draft 提示）、`scripts/calibrate_retrieval.py`（基于报告诊断离线校准门槛/权重网格并导出失败查询回流 `*_reflow` draft）。

### Changed

- **评测与调优：改写召回查询扩展/轻量重排实验不采用（D-091）**：围绕剩余改写召回缺口离线对比 CLS 池化、检索指令前缀、字段/句段向量、2/3-gram 向量混合、BGE token 级 MaxSim/覆盖率与字符覆盖率软豁免；各方案均在抬高改写正向的同时抬高近域负例或无法区分键盘敲击真值与打字机/鼠标等近域音频，且 token 重排延迟/成本高。结论是不修改线上检索逻辑、门槛、权重、快照、接口与测试，继续将 `rp_oldhouse_boat` 与 `r_usage_vlog_video` 的 `should_hit` 作为真实库监控项；后续需提升应独立评估 cross-encoder 模型或用户词表别名扩展。
- **音频语义准入使用独立文本门槛（D-089）**：音频缺少视觉证据补充，语义准入文本门槛由 0.51 校准为 0.59（`AUDIO_TEXT_RELEVANCE_FLOORS` / 默认值），图像/视频仍按通用文本门槛与视觉门槛判定，词法豁免与显式过滤不变；真实库评测集扩充到 64 条（18 条改写正向 + 11 条近域难负例）后，`老式打字机的敲击声`、`鼠标点击的声音` 等近域误报消除，负例通过率 0.9048 → 1.0000，nDCG@10 0.9732 → 0.9739，合成集指标不变并裁剪 1 条非 gold 音频尾部。
- **运行模式入口仅本机身份显示（D-090）**：Web UI 侧栏底部的运行模式入口（「本机模式 / 局域网模式」）仅在本机身份下显示与可点击；局域网其他令牌登录后不再显示当前是本机模式还是局域网模式，侧栏仅保留权限与名称及退出登录。
- **语义准入相对截断，减少弱尾部结果（D-088）**：在绝对相关度门槛之后，仅靠语义准入的候选需达到本次最高语义相似度的 83%，标签/全文/精确字段命中的词法豁免候选保留；不修改媒体类型/分类/标签硬过滤、绝对门槛与重排权重。真实库 confirmed 指标不变，合成集 Top10 快照裁剪 11 条用例的弱尾部候选，探针中茶馆/夜市/旅行 BGM/海边开场等查询结果数明显收敛且 Top1 不变。
- **中文自然语言查询切词与词法锚点（D-087）**：`tokenize_query` 对中文片段优先按素材词项（标签/补充关键词）最长匹配，未登录片段按稳定二字块兜底并过滤常见虚词/停用短语，≤20 字中文片段保留短语锚点、查询词数上限 32；搜索时加载命中词项词典，切词结果统一用于标签路、全文路、`tag_coverage`/`fulltext_coverage` 与 BM25 覆盖率；短词全文 LIKE 补齐 `description`/`transcript`/`attributes_text` 列。真实库探针 4 条近域负例（鸟叫/蝉鸣/爵士乐/雨伞雨声）全部零命中；真实库 confirmed 35 条查询 nDCG@10 由 0.9932 提升到 0.9939（Hit@5/Recall@10/MRR/负例通过率不变），合成集 nDCG@10 由 0.9662 提升到 0.9746 并更新 Top10 快照；不自动改写媒体类型/分类/标签筛选，门槛与权重不变。
- **真实库近域负例与门槛再校准（D-086）**：真实库评测集 31 条查询、19 条过滤、21 条打标金标复核为 confirmed，追加 4 条近域负例（鸟叫、蝉鸣、咖啡馆爵士乐、雨伞雨声）共 35 条查询；文本门槛 `bge-small-zh-v1.5` / 默认值 0.48 → 0.51，视觉门槛 0.43 → 0.44，拒绝近域误召回；`scripts/calibrate_retrieval.py` 按报告实际模型解析当前文本/视觉门槛与视觉增益；合成集指标不变（Hit@5=1.00、Recall@10=1.00、MRR@10=0.9792、nDCG@10=0.9662），真实库 confirmed 集 Hit@5=1.00、Recall@10=0.9867、MRR@10=1.00、nDCG@10=0.9932、负例通过率=1.00。
- **检索准入门槛校准（D-085）**：依据合成评测集与真实库副本诊断（负例相似度 0.436–0.459、正向目标最低约 0.511），将默认文本相关度门槛 `bge-small-zh-v1.5` / 默认值由 0.422 调整为 0.48，视觉门槛 0.43、词法覆盖门槛 0.5、视觉增益 1.5 与重排权重不变；校准后合成集 Hit@5=1.00、Recall@10=1.00、MRR@10=0.9792、nDCG@10=0.9662、负例通过率 1.00，真实库 draft 集 Hit@5/Recall@10/MRR@10=1.00、nDCG@10=0.9962、负例通过率 1.00。
- **令牌管理与 MCP 配置复制体验（D-084）**：普通令牌的 MCP 配置改由服务端按运行模式生成，局域网模式下优先使用 `server.public_host` 或检测到的局域网地址（即使从本机回环地址打开管理页也不会再复制出 `127.0.0.1`），本机内置令牌固定使用本机回环地址；本机模式禁用「新建令牌」与普通令牌的「复制 MCP 配置」并提示切到局域网模式，保留已有令牌管理；明确令牌导出语义：列表不显示明文，创建/重置时展示一次，之后仍可随时复制含令牌的 MCP 配置或重置（不再使用「只显示一次」的误导文案）；本机模式下普通令牌 `mcp-config` 返回 409 `CONFLICT`，无法检测局域网地址时返回 503 `RUNTIME_UNAVAILABLE`。
- **登录页与健康度页精简（D-083）**：登录页移除「桌面应用会自动登录本机，无需输入令牌。」说明，仅保留「输入访问令牌登录。」；健康度页移除底部「技术详情（排查用）」折叠区、模型技术信息与「重算向量」按钮，保留普通用户状态横幅、建议处理、统计/分类/标签分布、检索能力与运行状态；`POST /api/vector/reindex` 后端接口保留。
- **Windows `cubby desktop` 自动无控制台运行（D-082）**：CLI 桌面入口在 Windows 检测到 console Python 时，以 `CREATE_NO_WINDOW` 启动同环境 `pythonw -m cubby_library desktop` 并立即返回终端，避免 pipx 不暴露 `gui-scripts` 时 `cubby desktop` 保留黑色控制台窗；`cubbyw` 保留为标准 `pip install` 生成的等价 GUI 入口，治理规则与安装文档同步说明 pipx 场景以 `cubby desktop` 为准。：局域网访问地址只保留一个最可能的私网 IPv4（优先 192.168 / 10 / 172.16，过滤代理/虚拟网卡及其他非 RFC1918 地址），当前环境只显示 `http://192.168.1.15:8765/`；运行模式弹窗改为顶部「当前模式」、下方「可切换的模式」与「切换到此模式」按钮，移除单选切换与已选模式警告句；「局域网内访问地址」改在「当前模式」区域展示，且仅当前模式为局域网模式时显示；底部提示保留「切换过程中页面会短暂重连；桌面窗口和已保存的令牌不受影响。」。
- **Web UI 素材库层级与侧栏身份精简（D-079）**：素材库改为硬筛选在上（媒体类型、内容分类、状态、排序、常用标签）、语义搜索在下（输入即搜与语义状态提示），移除「搜索」「重置」按钮；已选条件「清除全部」作为唯一清空入口，清空筛选条件但保留当前排序，空状态文案同步改为引导点击「清除全部」。侧栏底部本机身份仅显示运行模式切换，不再显示「本机」提示；局域网其他令牌仍显示权限、名称与退出登录。
- **检索排序与结果截断（D-076）**：重排改为语义为主（`text_sim 0.33` / `visual_sim 0.23`），标签权重由 0.24 降为 0.10 且包含匹配按字符占比折算；结构性缺失（音频无视觉特征、未命中全文等）按 0 计分，不再放大剩余权重，仅模型不可用/向量未就绪等临时缺失归一化。非空查询新增按模型校准的相关度准入门槛（默认 `bge-small-zh-v1.5` 文本 0.42、`chinese-clip-vit-b16` 视觉 0.40），无关候选不再进入结果，`total` 为通过门槛的结果数，无相关素材返回零命中；分类/媒体类型/标签仍只作为显式硬过滤，查询文字不自动改写过滤条件（Web UI / MCP / API / CLI 共用）。
- **跨模态语义计价与准入门槛收紧（D-078）**：重排改为统一语义块（`semantic_sim 0.51`，`chinese-clip-vit-b16` 视觉按 1.5 校准后在语义块内取文本/视觉最强证据，不再让图片/视频双计或让音频天然少一项）；权重更新为 `tag_coverage 0.17`、`bm25_norm 0.06`（覆盖率平方折算）、`field_exact 0.14`（包含命中按字符覆盖率折算）、`quality 0.05`、`freshness 0.04`、`usage 0.03`；标签/全文/精确字段命中须达到 `LEXICAL_COVERAGE_FLOOR=0.5` 才可绕过语义门槛，默认文本/视觉阈值校准为 `0.422` / `0.43`；评测集扩展为 26 条素材（22 图 + 4 音频）/ 20 条查询 + 3 条负例，Recall@10 / MRR / 负例零命中率均为 1.00。显式媒体类型、分类、标签过滤行为不变，不根据查询文字自动改写筛选条件。
- **全文重排加分按查询覆盖折算（D-077）**：`bm25_norm` 在候选池内 min-max 归一后乘以命中查询词占比，修复带空格查询 `适合城市旅游 vlog 的视频素材` 只命中 `vlog` 就获得满额全文加分、导致两条音频排在视频之前的问题；单查询词命中行为不变。
- **Web UI 全页面体验重构（D-075）**：
  - 全局与措辞：界面不再出现「主人」「本机主人」「主机」与左下角服务地址 URL，身份统一显示「本机 / 只读 · 令牌名 / 读写 · 令牌名」；登录页与认证错误提示改为面向普通用户的中性措辞；侧栏底部新增运行模式入口，显示并支持本机身份在线切换本机/局域网模式。
  - 素材库：筛选极简化为「搜索词 + 媒体类型 + 内容分类（仅视频/音频）+ 常用标签/更多标签弹窗 + 状态」，去掉归属、批次、时长、排除标签；搜索输入即搜带防抖；增加语义搜索状态提示；已选条件以 chips 常显可单项移除或清除全部；不再展示后端技术 `hint/notes`。
  - 健康度：合并为单条「启用语义搜索」建议与开启方法弹窗（复制 `cubby models pull all`），三张核心统计卡（素材总数、占用空间、语义搜索），运行状态去掉词表项，模型/向量模式/命令与重算按钮收进折叠「技术详情（排查用）」。
  - 词表管理：改为「分组与标签 / 别名映射 / 禁用词」三标签页、可折叠分组卡片、chips 输入、跨标签搜索与常驻草稿保存栏（保存状态/放弃更改/保存词表），不再显示版本号、版本递增与审计说明。
  - 令牌管理：文案改为「本机内置令牌」；普通令牌「更多」改为 hover/点击/键盘可用的浮层菜单，展开不再引起布局抖动。
  - 操作记录与使用概览：原「审计日志」更名为「操作记录」，动作/操作者/摘要中文化，原始 JSON 折叠，时间范围按本地日界换算；原「用量统计」更名为「使用概览」，支持近 7/30/90 天切换，三张统计卡与中文化分布标签。
  - 素材详情/编辑：新增「下载原文件」，主表单保留核心字段，属性/批次、逐字稿与技术信息折叠，彻底删除改为输入素材标题确认（仍校验 `confirm_asset_id`）；轻量播放版与索引状态文案更贴近用户。
- **破坏性变更（令牌接口）**：`GET /api/tokens` 与 `PATCH /api/tokens/{token_id}` 不再返回 `secret`，改为返回掩码 `secret_masked`；完整 `secret` 仅在 `POST /api/tokens` 与 `POST /api/tokens/{token_id}/reset` 响应中一次性返回；新增仅主机可用、`Cache-Control: no-store` 的 `GET /api/tokens/{token_id}/mcp-config`，按需返回可直接粘贴的 `mcpServers` JSON 配置文本。依赖列表/更新响应读取令牌明文的客户端需改为从创建/重置响应保存，或调用 `mcp-config` 端点（D-074）。
- **Web UI 体验重构**：素材库筛选合并为单一状态与统一交互（媒体类型、内容分类随媒体类型变化、全量标签选择器、常用标签仅作快捷入口、筛选计数与始终可见的已选条件 chips，去掉整表单「应用筛选」与表单/快捷入口互抢状态）；健康度改为「状态总览 → 建议处理 → 指标/分布 → 折叠技术详情」，文案面向普通用户，MCP/PUT/令牌说明移出主界面；令牌页改为只读卡片 + 弹窗编辑/新建 + 一次性明文弹窗 + 一键复制 JSON 格式 MCP 配置，危险操作收进「更多」并明确确认（D-074）。
- 词表管理页与素材详情表单/信息卡清理开发者式双语文案（如 `标题 caption`、`分类 category`、`只读 read`、`归属 owner` 改为中文主称，内容分类显示为视频片段/原始素材/背景音乐/语音/音效）。
- **破坏性变更**：取消“回环免令牌”。回环访问同样需要凭证；`/mcp` 只接受 `Authorization: Bearer <令牌>`；桌面应用与自动打开的浏览器通过 `#host-token=` fragment 自动登录主人身份。升级后旧版无鉴权的本机 MCP 配置会返回 401，请在令牌页「本机主人」卡片重新「复制 MCP 配置」；旧格式会话 Cookie 失效，需要重新登录。
- Web UI 二期视觉改版：「暖纸画廊」风格覆盖登录页、健康度、词表、审计、用量与令牌管理页。
- 会话 Cookie 增加与令牌 secret 绑定的指纹（`SameSite=Strict`），重置令牌后旧 Cookie 与旧 Bearer 立即失效。
- 向量缓存哈希改为 `hash_key = <模型名>#<模型卡规格指纹>`（覆盖 arch / dim / max_tokens / pooling / query_prefix / passage_prefix）：切换模型名，或修改模型卡编码参数，worker 都会自动重算向量；升级到本版本后首次启动会因指纹变化后台重算一次全部向量。
- `cubby models pull` 的结果按模型名键控；图像模型不再写死 Chinese-CLIP 与固定 52 token，文本模型按模型卡支持 mean/cls 池化与查询/文档前缀（如 e5 的 `query: ` / `passage: `）。

### Fixed

- 修复令牌管理「更多」点击展开推动列表布局抖动的问题（改为浮层菜单）；修复素材库输入搜索词后点击标签/媒体类型时未提交关键词被覆盖的问题（输入即搜并保留输入焦点）。
- 修复令牌页「复制 MCP 配置」在部分浏览器/`--app` 窗口下剪贴板失败且复制内容为多行说明文本的问题：改为同步 `execCommand` 兜底 + Clipboard API + 页面内已选中手动复制框，并复制标准 `mcpServers` JSON 片段（D-074）。
- 修复素材库点击常用标签时会把「更多筛选」中尚未提交的分类/归属等输入一并带入生效的问题（筛选重构后不再存在双状态同步）。
- 第四轮审查修复：`server.public_host` 配置校验、CLI 与 Web UI 权限边界、契约真源同步等（D-066）。
- 登录限流改为锁内原子占位：并发请求同样不超过每 60 秒 5 次，非法请求与内部异常不占失败名额（D-068）。
- 本机 CLI 默认按配置的 `server.host`/`server.port` 连接服务（`0.0.0.0`/`::` 回退 `127.0.0.1`，支持 IPv6）；显式 `--server` 不自动附带主人令牌（D-068）。

## [0.1.0] - 2026-12-18

首个发布候选版本。

### Added

- 面向 Agent 的素材库核心：MCP（`streamable-http`，12 个工具）、REST `/api/*`、CLI（`serve` / `desktop` / `home` / `models` / `doctor` / `upload` / `download`）、单文件 Web UI。
- 统一资产模型（图片 / 视频 / 音频）与严格字段校验、强制去重、归档 / 恢复 / 彻底删除、审计与用量。
- 四路混合检索：标签、SQLite FTS5 全文（trigram）、中文文本语义（`bge-small-zh-v1.5`）与图像语义（Chinese-CLIP），RRF 融合与重排。
- 多令牌（只读 / 读写）与 Cookie 会话、8766 限时签名文件通道。
- 正式 / 开发双环境隔离：`cubby home set` 数据目录指针、`CUBBY_ENV=dev` 与开发终端脚本。
- 桌面应用模式 `cubby desktop`、模型按需拉取 `cubby models pull` 与缺模型自动降级。
- 50,000 资产性能基线达标；Windows 与 macOS 发布候选验收通过。

[Unreleased]: https://github.com/zhenhuli/Cubby/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/zhenhuli/Cubby/releases/tag/v0.3.0
[0.2.0]: https://github.com/zhenhuli/Cubby/releases/tag/v0.2.0
[0.1.0]: https://github.com/zhenhuli/Cubby/releases/tag/v0.1.0
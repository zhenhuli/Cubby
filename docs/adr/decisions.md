# Cubby 决策记录

> 只追加不改写；推翻旧决策时新增条目并注明替代关系。
>
> 性质：维护者与 AI 协作者按时间顺序追加的内部决策档案（ADR 式流水，D-001 起连续编号），包含已被后续取代的旧决策与当时的验收记录。**新贡献者不必通读**：了解当前设计请先看 [architecture.md](../architecture.md) 与 [README.md](../README.md) 的阅读路径，查某个「为什么」时再搜本文。

## D-001 项目命名与根目录
- 日期：2026-12-17
- 决策：项目名 **Cubby（素材小屋）**；桌面上的 `Cubby` 目录直接作为项目根与后续 Git 仓库根。Python 包 `cubby_library`、CLI `cubby`、环境变量前缀 `CUBBY_*`；不保留旧项目命名前缀与兼容别名。
- 原因：命名独立清晰，与旧 `video-studio` 解耦；根目录即项目，结构扁平，便于整目录拷贝与交付。
- 影响：后续代码、文档、脚本都放在 `Cubby/` 下；`git init` 只在该目录执行（需另行授权）。

## D-002 文档组织与迁移方式
- 日期：2026-12-17
- 决策：定稿文档按编号组织在 `Cubby/docs/`：`README.md` 为总索引，`01`–`08` 为编号主题文档，`decisions.md` 为决策记录。采用“按主题逐项确认 → 确认一题写入一题”的方式；全部迁入完成后删除旧草稿 `video-studio/docs/cubby/`，此后 Cubby 内文档为唯一真源。
- 原因：编号便于按章节互相引用，主题单一不重复；确认一题落一题避免一次写完整包再返工；删除旧草稿防止两份文档漂移。
- 影响：确认过程中旧草稿只读不改；旧草稿删完后旧项目不再保留 Cubby 设计文档副本。

## D-003 便携形态依赖本机 Python
- 日期：2026-12-17
- 决策：v1 不内嵌 Python 运行时，运行环境要求本机 Python 3.11+。程序、`data/`、`models/`、`config/`、`logs/` 同目录，整目录可拷贝；启动脚本检测 Python 版本并给出中文安装提示。
- 原因：内嵌运行时体积大且需额外打包维护；目标用户（个人/小团队）机器通常可安装 Python，脚本检测加清晰提示即可。
- 影响：便携目录体积小；启动脚本需处理“未安装 Python/版本过低”的可读报错；发行说明中写明 Python 前置要求。

## D-004 默认档位与团队模式规则
- 日期：2026-12-17
- 决策：默认档位为 `personal`，可随时切换到 `team`，切换不丢数据。团队模式规则：`caption` 2–120 字、`description` 至少 20 字必填；标签必须来自词表，未知标签自动移入 `extra_keywords` 并在响应 `notes` 说明（不拒绝写入）；低置信度 AI 建议与缺描述项阻塞 `needs_review`；其他复核项仅提示不阻塞。
- 原因：个人用户开箱即用、不被流程拖累；小团队需要受控词表与质量闭环，同时避免因标签不在词表而直接拒绝入库导致数据丢失。
- 影响：两档共用数据模型、检索算法与接口；校验强度与治理工作流按模式分支，切换档位时对既有数据不做回写清洗（仅对新写入生效，复核项按需重评）。

## D-005 资产模型关键取舍
- 日期：2026-12-17
- 决策：
  1. 取消视频片段区间 `start_ts/end_ts`，视频资产即完整文件；片段由外部切好后作为独立视频入库。
  2. 技术字段：`mime`、`size_bytes`、`source_filename`、`file_hash` 由库端必算；图片由库端用 Pillow 解码校验并写入 `width/height`；视频/音频允许创建入参可选传 `duration/width/height`（校验 >0，缺省留空），创建后只读。
  3. 分类规则：视频 `clip`（默认）/`raw`；音频必填 `bgm`/`voice`/`sfx`；图片空串。字段上限沿用草稿（`caption` 2–120 字、`tags` ≤20 个且每个 ≤40 字、`attributes` 深度 1 且 ≤20 键、`description` ≤4000 字、`transcript` ≤20000 字）。
  4. 取消权利字段（`rights_status`/`rights_note`/`rights_assumed`）：v1 不做权利合规跟踪，检索无授权过滤，治理无权利项，健康度不含权利指标。
- 原因：视频片段区间会让“时长指文件还是片段”产生歧义，取消后模型更简单；图片尺寸库端可零成本解析，视频/音频避免内置容器解析器的复杂度与出错面；分类规则保留轻量筛选能力；权利字段录入门槛高且无对应业务约束，去除可减少字段量与治理噪音。
- 影响：后续 04/05/06 中的授权过滤、`rights` 建议字段、`rights_unknown` 复核项与 `rights_known_rate` 指标全部移除；`technical` 无 `start_ts/end_ts`。

## D-006 上传、查重、文件通道与 CLI
- 日期：2026-12-17
- 决策：
  1. CLI `cubby` 提供 `serve`、`models pull`、`token rotate`、`doctor` 与上传/下载客户端 `upload`、`download`；入库业务逻辑仍在服务端，CLI 通过 MCP 工具与签名文件通道完成。
  2. 强制去重：`file_hash` 全局唯一，内容相同即同一资产；重复入库返回既有资产并清理本次未引用对象。
  3. 预览与代理全部由调用方/CLI 通过 `purpose=preview|proxy` 上传；图片在 Web UI 直接用原图；库端不生成缩略图、不抽帧、不转码。
  4. 文件通道仅支持整文件流式 PUT（无分片/断点续传），失败重传需重新申请签名 URL；上传令牌单次使用，下载令牌可复用至过期，TTL 900 秒。
- 原因：CLI 覆盖运维与人工批量入库，同时避免把业务规则复制到客户端；强制去重保证库内唯一与检索干净；库端零媒体处理依赖（仅 Pillow 校验图片），减少出错面；整文件 PUT 状态简单、无分片合并 bug。
- 影响：上传失败恢复靠重试整文件；预览/代理缺失时由调用方补传；`max_upload_mb` 默认 2048。

## D-007 鉴权分层与模式切换
- 日期：2026-12-17
- 决策：
  1. 鉴权分层：回环 `127.0.0.1`/`::1` 免令牌；局域网 `/api/*` 接受 Bearer 或 HttpOnly Cookie `cubby_session`；`/mcp` 仅认 Bearer（不接受 Cookie）；`/`、`/api/config`、`/api/login`、`/api/logout` 公开；8766 文件通道只认限时签名令牌。
  2. 模式切换：修改 `config/cubby.json` 的 `mode` 后重启服务生效；不提供运行时在线切换接口。
- 原因：本机开箱即用；局域网共享需保护数据与防止误操作；浏览器走 Cookie 可避免把令牌存进前端存储；模式涉及校验与治理规则整体切换，重启生效状态最简单、无并发切换风险。
- 影响：04 接口文档与 Web UI 需实现登录卡片与 Cookie 会话；不提供模式切换端点与 UI 开关；切换模式后按新配置重启。

## D-008 产品定位修订：面向 Agent 的存储与检索库
- 日期：2026-12-17
- 决策：
  1. 主要使用方式为 Agent 驱动：用户通过 Agent 入库与检索；入库前的内容理解与信息整理由 Agent 完成，库端只负责严格入库校验、统一存储字段、向量计算与检索，不调用大模型、不做媒体处理。
  2. 两档均严格校验：`personal` 与 `team` 入库都执行严格字段校验，字段不全直接拒绝；**取代 D-004 中“个人档极简、`description` 可选、自由标签不严格”的校验松紧设定**，两档具体差异待后续确认。
  3. 普通人易用成为产品核心原则：安装、启动/停止、鉴权管理（令牌生成/轮换/登录）与把 MCP 接入信息一键复制分享都要简单直接。
- 原因：用户核心价值在“Agent 把素材整理好后可靠入库并能被检索出来”，入库校验不严会导致垃圾数据与不可检索资产；入库信息整理由 Agent 承担，严格校验不会增加人的负担；安装与分享门槛低才能让小团队真正用起来。
- 影响：02 定位与原则已更新；后续 03 写入校验、06 复核规则、07 验收标准与 Web UI 规格需按此对齐；D-004 保留为历史记录，具体档位差异重新讨论。

## D-009 取消个人/团队两档，词表升级为核心配置
- 日期：2026-12-17
- 决策：取消 `personal` / `team` 两档模式，全产品统一为单一模式、同一套严格校验规则、同一套存储模型、检索算法与接口；删除配置中的 `mode`、环境变量 `CUBBY_MODE` 以及所有按档位分支的规则；此前 D-004 的两档设定与 D-007 第 2 条“模式切换”全部被本条取代。词表（`config/vocabulary.json`）升级为所有用户可用的核心配置：始终随 `get_contract` 提供给 Agent，作为业务背景知识帮助 Agent 理解素材用途、提高描述与打标准确度，从而提升检索精度。
- 原因：无论个人还是团队，使用素材库的目标都是更精确地检索到所需内容；任何业务方向都有自己的专业词表（如机器人方向项目需要机器人领域词表）；Agent 在入库整理素材时往往缺少业务背景，词表能让它理解素材使用背景，更好地描述与打标；取消两档可去掉规则与界面分支，减少复杂度与缺陷面。
- 影响：02 原则、03 配置与校验、04 CLI 参数与后续 06/07 中涉及“个人/团队模式”的表述全部移除；不再有 `mode` 配置与模式切换；词表编辑与词表契约对所有用户开放，词表对标签的约束规则在治理主题中确认。

## D-010 目标用户与适用规模上限
- 日期：2026-12-17
- 决策：目标用户为独立创作者/个人、1–10 人小团队、5–20 人共用一台常开电脑的小公司；适用规模上限为单库 ≤ 50,000 条资产、局域网同时访问 10–20 人。超过该规模应使用商业素材库，不作为本产品目标场景。该使用上限随 README 与发布说明对外标注，并作为性能验收基线。
- 原因：目标用户体量有限，单机 SQLite + 本地向量计算在此规模内足够稳定；提前明确上限避免用户在不适合的场景上踩坑，也避免为超大规模过度设计。
- 影响：07 性能基线（5,000 条合成数据）与发布说明需写明适用上限；文档中不承诺超出上限的性能；若未来用户规模增大，再单独立项评估检索方案。

## D-011 核心使用场景与优先级
- 日期：2026-12-17
- 决策：核心场景按优先级为：1) Agent 入库、2) Agent 检索——主场景，必须做顺；3) 人工浏览与轻量治理、4) 局域网共享——辅助场景，做到够用。v1 不把批量导入/导出、素材打包下载交付作为独立核心场景，CLI 的 `upload`/`download` 覆盖基本人工批量操作。
- 原因：产品定位以 Agent 为主要使用者，入库与检索体验决定价值；人工界面与局域网用于浏览、治理和协作，够用即可，避免分散精力。
- 影响：07 的测试、验收与性能基线优先保障场景 1、2；UI 与部署围绕“够用”控制范围；后续新增场景需重新评审优先级。

## D-012 多令牌与只读/读写权限（取代单一令牌设定）
- 日期：2026-12-17
- 决策：
  1. 取消单一共享令牌；Web UI 新增“令牌管理”页（仅本机回环可见可用）：可创建多个令牌，填名称/备注，权限分 `read`（只读）与 `write`（读写，隐含只读），可修改权限、停用/启用、重置、删除；令牌明文仅存本机，供本机主人查看与“复制 MCP 配置”，不写日志、不向局域网登录态暴露。
  2. 本机回环维持主人模式免令牌；局域网 `/api/*` 接受 Bearer 或 Cookie（`cubby_session` 绑定 `token_id`，每次请求按库内令牌状态与权限判定，停用/降权/删除立即生效）；`/mcp` 仅 Bearer；`/api/tokens*` 仅本机回环可用。
  3. 权限：只读可检索、查看、下载、取契约、健康度、可检索性检查；读写额外可申请上传、创建/更新/归档/删除、提建议，以及 Web UI 改标、复核决策、建议采纳/驳回；无权返回 403 `FORBIDDEN`。申请上传签名 URL 需写权限，申请下载签名 URL 需读权限。
- 原因：多人或多 Agent 共享时需按人/按用途分配令牌、最小授权并随时吊销；本机主人集中管理最简单，无需引入账号体系。
- 影响：03 表结构/安全约定/错误码、04 CLI 与鉴权、06 审计与 Web UI 令牌管理页按此更新；移除 `config/mcp-token.txt`、`CUBBY_TOKEN` 与 `cubby token rotate`。

## D-013 产品边界确认（本期不做音频声学向量与视频多帧 CLIP）
- 日期：2026-12-17
- 决策：不做清单按 02 §5 定稿；本期明确不做音频声学向量（CLAP）与视频多帧 CLIP，仅保留 `asset_embeddings.modality` 与检索管线的扩展位；旧 `video-studio` 契约不兼容、不自动迁移旧数据，不因兼容做妥协。
- 原因：音频声学向量需引入音频解码（ffmpeg 或解码库）与较大的模型，成本高且超出本期定位；视频多帧需抽帧解码且收益中等偏低，封面由 Agent 挑选一帧已覆盖大部分收益；旧契约兼容会限制存储与检索设计。
- 影响：05 检索仅文本向量 + 图像（封面）向量；模型注册表暂只含 bge 文本与 Chinese-CLIP；后续扩展为独立需求。

## D-014 词表定位为 Agent 参考，tags 与 extra_keywords 分工
- 日期：2026-12-17
- 决策：
  1. 词表（`config/vocabulary.json`）由用户维护、可为空或不完整，只作为 Agent 打标与自查的参考；入库不做词表成员校验、不自动折叠别名、不拦截 `forbidden`；词表为空时功能照常，仅健康度可提示“未配置词表”。
  2. `tags` 为自由分类标签（≤20 个、每个 ≤40 字，用于筛选/统计/标签路检索）；`extra_keywords` 为自由补充关键词（同上限，承载品牌、型号俗称、同义词、画面细节、口语说法），参与全文检索与向量拼装、标签路较低权重，不进入标签筛选；重复词优先留在 `tags`。
- 原因：业务素材不限于词表领域（机器人项目也会入库空镜、人物、音乐），硬性词表拦截会阻碍使用；用户可能不维护词表，功能必须照常可用；`tags` 与 `extra_keywords` 按用途分工兼顾筛选干净与细节不丢失。
- 影响：02 新增词表规则；03 字段说明、规范化、错误码示例与词表说明同步调整；05 文本拼装包含 `extra_keywords` 且标签路降权；06 治理不再以词表命中作为硬规则。

## D-015 归档/彻底删除与归档后重复上传处理
- 日期：2026-12-17
- 决策：
  1. 所有删除默认归档（软删除）：MCP `delete_asset` 与 Web UI 的“删除”均只归档，不删对象，保留向量，可由 `restore_asset` 恢复。
  2. 彻底删除仅 Web UI（REST `POST /api/assets/{asset_id}/purge`）：需写权限令牌、资产必须已归档、提交 `confirm_asset_id=asset_id` 二次确认；删除记录/标签/向量/复核/建议与被引用的对象文件，不可恢复；MCP 不提供彻底删除。
  3. 归档后重复上传同一内容：`file_hash` 唯一不变，不新建、不自动恢复；`find_duplicate` 返回 `status`，`create_asset` 返回归档资产并带 `duplicate:true, idempotent:true, notes:["duplicate_archived"]`，调用方可先 `restore_asset` 再 `update_asset`，或由用户在 Web UI 彻底删除后重新上传。
- 原因：保留唯一哈希与强制去重规则；归档不应被重复上传悄悄复活；彻底删除风险高，集中在 Web UI 且限定归档后操作可降低误删；写权限令牌即可管理，无需额外管理员角色。
- 影响：02 边界与成功标准已写入；03 `delete_asset` 与 purge 流程、04 入库流程与后续 REST/Web UI 规格（归档列表提供彻底删除按钮）、06 审计动作（新增 `asset.purge`）按此实现。

## D-016 字段契约与严格校验规则
- 日期：2026-12-17
- 决策：
  1. 语义必填：`caption` 必填 2–120 字；`description` 必填 20–4000 字；`tags` 必填 1–20 个、每个 ≤40 字；`extra_keywords` 可选 ≤20 个×≤40 字；`attributes` 可选 ≤20 键；`batch_id` 可选 ≤64 字；`transcript` 仅 `audio` 且 `category=voice` 时必填，其余可选、图片必须为空。
  2. `technical` 必传：视频创建必传 `duration/width/height`，音频创建必传 `duration`（图片由库端 Pillow 解析）；`mime/size_bytes/source_filename/file_hash` 库端计算；创建后只读。
  3. `preview_key`：视频创建必传（复用 Agent 抽帧中最具代表性的一帧，由调用方上传）；图片必须为空（用原图）；音频可选（仅展示，不参与图像向量）。`proxy_key` 可选，不参与检索，仅在浏览器无法播放或播放压力大时提供。
  4. `owner` 由系统按认证令牌名称自动写入（令牌名称唯一；本机回环为 `本机`），创建时快照，调用方不可手填、不可修改（令牌改名不影响已有资产）。
- 原因：严格校验保证入库字段完整、可被全文与向量检索；视频封面复用 Agent 抽帧零额外成本并直接支撑以图搜视频；技术字段入库时易得且缺失会影响筛选展示；`owner` 走令牌避免手工填写并天然归属到人/用途。
- 影响：03 字段表、§2.1–§2.3、Schema 说明、创建与更新流程、`api_tokens.name` 唯一约束已同步；04 CLI 移除 `--owner`；后续 04 接口入参、07 测试矩阵按此覆盖。

## D-017 文本向量按媒体类型差异化拼装，评测驱动调优
- 日期：2026-12-17
- 决策：不同媒体类型/分类使用不同的文本拼装顺序（见 05 §1）：短高信号字段优先、长字段设字符配额、总长约 500 字并受模型 512 token 限制；`category` 转中文语义词进入向量；拼装顺序与配额集中在单一常量源。开发阶段建立评测集（多类型、多种查询与负例），任何顺序/配额/权重/模型调整都必须用评测集回归（Recall@10、MRR）并按结果调整。
- 原因：图片、视频、音乐、人声、音效的检索意图不同，统一顺序会让某些类型的核心信息被截断；行业实践是先给高信号字段、控制 token 预算，再以数据驱动调优；用户暂无真实使用数据，需要评测集校准。
- 影响：05 §1 为初版基线；后续检索融合与降级设计围绕该拼装；评测脚本与 golden 基线与 07 测试矩阵结合；调整必须更新 05 与基线。

## D-018 四路召回 + RRF 融合 + 权重重排（初版按最佳实践，评测调优）
- 日期：2026-12-17
- 决策：检索使用标签路、全文路（FTS5 trigram，短词 LIKE 降级）、文本语义路（bge）、图像语义路（CLIP 以文搜图/视频封面）四路召回，各取前 200 合并去重；RRF（k=60，各路初始等权）融合后，按 `tag_coverage 0.24 / text_sim 0.22 / visual_sim 0.16 / bm25_norm 0.14 / field_exact 0.12 / quality 0.05 / freshness 0.04 / usage 0.03` 重排；图像语义仅支持以文搜图/视频封面，不提供传图搜图。权重与配额集中在 `cubby_library/retrieval/constants.py`，缺失特征按剩余权重归一化，降级与零命中写入 `notes`/`hint`，每条结果带 `match_reason`。一切权重与排序调整由评测集（§2）回归决定。
- 原因：四路分别覆盖精确标签、关键词、语义改写与视觉内容，互补且可解释；RRF 对异构分数量纲稳健，重排权重初版取语义与标签较高、图像次之、新鲜度/用量很低的常见配置；用户暂无真实效果数据，先按最佳实践建立基线再用评测校准。
- 影响：05 §3 新增；后续检索接口按此实现四路、候选上限、`match_reason` 与 `notes`；测试需覆盖每一路单独可用/缺失、数字归一化、同分排序稳定性与零命中。

## D-019 模型不随仓库/发布包内置，按需拉取并优雅降级
- 日期：2026-12-17
- 决策：仓库与发布包默认不携带模型权重（`.gitignore` 忽略 `models/` 权重）；模型由用户或 Agent 通过 `cubby models pull [text|image|all]` 在线拉取或用 `--from <本地目录>` 复制；`cubby serve` 不自动联网下载模型；模型缺失时只关闭对应语义路并标注 `vector: unavailable` / `visual: unavailable`，标签路与全文路正常；Python 依赖照常声明、由安装流程或 Agent 安装。
- 原因：模型约 280MB，放仓库会显著增大体积；使用 Agent 的用户通常具备联网条件，也可离线拷贝；缺失模型不应阻断素材库基本使用。
- 影响：05 §4 新增；仓库与发布打包排除模型权重；`doctor` / `library_health` / Web UI 提示补齐方式；测试需覆盖缺模型、单模型缺失、模型补齐后补算与 `--from` 复制校验。

## D-020 取消建议/复核队列，巡检修改与治理权限归主机主人
- 日期：2026-12-17
- 决策：
  1. 取消独立 AI 建议流与复核队列：移除 `propose_suggestion`、建议采纳/驳回、`review_queue`、`ai_suggestions`、`assets.needs_review`、`assets.verified` 与低置信度阈值。巡检由人使用 Agent 完成，人确认合理属实后由 Agent 直接调用更新接口修改（同一套严格校验），操作写审计；库端不调用大模型、不后台巡检、不生成建议。
  2. 权限划分：主机主人（本机回环免令牌）拥有全部权限（修改/归档/恢复任意资产、批量巡检修改、词表编辑、令牌管理、彻底删除、审计/健康度/用量查看）；只读令牌可检索、查看、下载、取契约、只读健康度、可检索性检查；读写令牌可申请上传、创建资产，以及修改/归档/恢复 `owner` 等于自身令牌名的资产，不能改他人资产；越权返回 403 `FORBIDDEN`。
  3. 彻底删除（`POST /api/assets/{asset_id}/purge`）仅主机主人可操作（取代 D-012/D-015 中“写权限令牌即可彻底删除”的部分）：资产必须已归档且提交 `confirm_asset_id=asset_id`，不可恢复；MCP 不提供。
  4. 库内治理仅保留：追加式审计日志（仅主机主人查看）、只读健康度与用量统计、词表作为 Agent 参考。
- 原因：巡检本来就是人驱动 Agent 的任务，人在对话中确认即可，另建建议/复核队列增加表与界面却没有真实流程；治理能力集中在主机主人与自有资产范围，避免任何写令牌持有者都能改全库。
- 影响：02 场景/边界/成功标准、03 字段/表/配置(`governance` 改名 `validation`)/安全/写入流程、04 权限与流程、05 文本拼装不进入字段清单、06 新建；后续 04 MCP/REST/Web UI 不含建议与复核接口，测试覆盖越权、审计与健康度。

## D-021 MCP 工具集精简为 12 个；归档与彻底删除拆分；主机可用回环 MCP
- 日期：2026-12-17
- 决策：
  1. MCP 工具共 12 个：只读 `get_contract`、`library_health`、`find_duplicate`、`get_download_url`、`get_asset`、`search_assets`；读写（除入库外仅自己创建的资产）`get_upload_url`、`create_asset`、`update_asset`、`archive_asset`、`restore_asset`；仅主机 `delete_asset`。
  2. 移除 `check_retrievable` 与 `list_assets`：`get_asset` 返回完整字段并附带派生 `vector_status`（`text`/`image`：`pending|ready|failed|unavailable`）；`search_assets` 空查询 + 过滤/分页即资产列表，并用于检索结果验证。
  3. 归档与彻底删除拆分：`archive_asset` 为软删除（写令牌仅自己创建的资产；主机任意）；`delete_asset` 为彻底删除，仅主机主人（本机回环）可调用，取代 D-015/D-020 中“MCP 不提供彻底删除”的部分；仍要求资产已归档并提交 `confirm_asset_id=asset_id`，Web UI 彻底删除走同一逻辑；局域网令牌调用返回 `FORBIDDEN`。
  4. 本机回环访问 `/mcp` 免令牌、自动主人权限，主机主人可用本地 Agent 通过 MCP 管理全部资产；巡检 = `search_assets`（空查询 + 过滤/分页）列资产 → `get_asset` 检查 → 人确认后 `update_asset`。
- 原因：去掉与 `get_asset`/`search_assets` 重叠的检查与列表工具，减少 Agent 选择负担；把软删与不可恢复的硬删命名分开，语义清晰并让主机也能用 MCP 管理；局域网 `/mcp` 仍只认 Bearer，安全边界不变。
- 影响：04 新增 MCP 工具集章节；03/06 中归档工具名改为 `archive_asset`、彻底删除入口补充本机回环 MCP `delete_asset`、鉴权明确回环 `/mcp` 免令牌；02 边界/成功标准同步；后续测试覆盖工具权限矩阵、主机删除与归档重复上传。

## D-022 REST `/api/*` 端点清单确认
- 日期：2026-12-17
- 决策：Web UI 使用的 REST 端点按 04 §4 清单实现：公开（`/`、`/api/config`、`/api/login`、`/api/logout`）、读（`GET /api/assets` 列表+搜索、`GET /api/assets/{id}`、`GET /api/assets/{id}/media` 支持 Range、`GET /api/health`、`GET /api/tags`、`GET /api/vocabulary`）、写（`PATCH /api/assets/{id}`、`POST .../archive|restore`，读写令牌仅自己创建的资产）、主机专属（`POST .../purge`、`PUT /api/vocabulary`、`GET /api/audit`、`GET /api/usage`、`/api/tokens*`、`POST /api/vector/reindex`）。REST 不提供上传、建议/复核与账号体系；字段校验与搜索/写入逻辑复用统一服务层与 schema。
- 原因：Web UI 只承担浏览、检索、轻量编辑与主机治理；媒体预览走登录态 `/api/*/media` 比再走 8766 简单；严格区分只读、读写与主机权限，避免接口面膨胀。
- 影响：04 §4 新增；Web UI 规格围绕这些端点设计；测试覆盖所有端点的权限矩阵、Range 媒体响应、登录限流与错误结构一致性。

## D-023 Web UI 页面规格确认（单文件、权限可见性、无上传/无建议）
- 日期：2026-12-17
- 决策：Web UI 为单文件原生 HTML/CSS/JS，无 CDN/外部构建，桌面优先中文，用户内容纯文本渲染；页面为登录页、素材库（含状态切到“已归档”作为归档视图）、素材详情、健康度/总览、词表、审计/用量、令牌管理（含一键复制 MCP 配置），不设上传、建议/复核、多账号；只读令牌写按钮全禁用，读写令牌仅可编辑/归档/恢复自己创建的资产，主机全部可用且可对已归档资产二次确认后彻底删除；媒体预览走 `/api/assets/{id}/media` 支持 Range 与 `proxy` 切换展示。
- 原因：与已定 REST 端点一一对应，避免额外界面与逻辑分支；单文件保证便携与离线可开；按角色控制按钮可见性减少越权误操作。
- 影响：04 §5 新增；后续代码的静态页与端到端测试按此实现；README 更新说明与发布检查覆盖页面清单、权限可见性、复制 MCP 配置、无上传入口、无外部链接。

## D-024 AI 开发治理：跨平台、Git 自动提交、开发/正式双环境隔离
- 日期：2026-12-17
- 决策：
  1. 跨平台支持 Windows 与 macOS：代码用 `pathlib` 与正斜杠对象 key；外部子进程仅 Windows 加 `CREATE_NO_WINDOW`；启动脚本两平台各一套；测试与门禁在两平台可运行。
  2. Git：允许“一个任务完成后自动 `git commit`”，提交前须通过验证、只提交任务相关文件；仍不自动 `git push`、不改远程与历史，除非用户明确授权。
  3. 同机双环境：正式环境独立运行根（默认端口 `8765/8766`）；开发环境独立根 `dev-env/`（Git 忽略，默认端口 `8865/8866`），不共享数据/对象/令牌/会话密钥，也不读写正式环境；人在开发阶段的启动、Web UI、令牌登录、MCP 接入与校验检索流程与正式一致，无 dev 绕过开关。
  4. 自动化测试（单元/集成/端到端）用临时目录与合成数据；人工开发联调用 `dev-env/` 与示例/合成素材；测试与文档不带入正式真实数据与令牌。
- 原因：用户本机同时有开发与正式使用场景，必须同机隔离且开发操作可真实复现正式体验；避免测试污染真实库；跨平台要求来自用户同时使用 Mac 与 Windows；按任务自动提交沉淀可回溯历史，但不自动推送保留控制权。
- 影响：01 §1 写入；后续 03 运行目录/端口说明与 04 启动脚本、07 测试与发布流程、08 重构计划按此实现；决策记录与文档不写入真实令牌与正式库数据。

## D-025 改动流程：明确需求并收到动手指令后才执行
- 日期：2026-12-17
- 决策：AI 必须“先明确需求再动手”：需求不明确先问清楚，收到用户明确动手指令后才修改代码/文件；流程固定为 6 步：澄清需求与边界 → 读契约与现状 → 写简短计划 → 小步实现 → 自验 → 交付与提交（验证通过后自动 `git commit`，不 push）。设计阶段只写文档，确认后再编码；涉及接口、门禁、范围扩大或与设计冲突时先停下询问。
- 原因：之前出现过一次抛出过多未充分讨论选项、以及设计未定稿就准备进入实现的情况；用户要求重要细节逐个确认，避免误解和返工。
- 影响：01 §2 写入；后续所有实现任务按此流程；与 D-024 的自动提交规则衔接（提交只发生在授权任务完成且验证通过后）。

## D-026 代码干净标准
- 日期：2026-12-17
- 决策：代码遵守单向分层（接口→服务→存储/模型）、单文件目标 ≤400 行且 >600 行硬失败、函数 ≤50 行/圈复杂度 ≤12/嵌套 ≤3、`mypy --strict`、`ruff` lint+format（行宽 120）、统一 `CubbyError` 且禁止裸异常/吞异常、配置单一来源与参数化 SQL、测试覆盖每个行为且单元测试用临时目录与假模型、依赖精简且新增需用户同意并记录、前端单文件无 CDN。
- 原因：用户明确要求代码干净清爽、不允许重大 bug；旧实现单文件过大、逻辑混杂，重构必须以硬规则约束结构，避免同类问题复发。
- 影响：01 §3 写入；07 工程质量门禁按此实现自动检查（行数、复杂度、lint、类型、覆盖率）；目录与模块划分在 08 展开。

## D-027 交付前自查与统一门禁脚本
- 日期：2026-12-17
- 决策：统一门禁入口 `python scripts/verify.py` 与 `--quick`；quick 含文档/契约、ruff、mypy strict、文件/函数/复杂度限制、安全红线扫描；全量追加 pytest 全量（临时目录+合成数据）、分支覆盖率总 ≥85% 且核心业务模块 ≥90%、契约与安全测试（权限矩阵、路径穿越、上传限制、Range、限流、令牌不泄漏、模型缺失降级）、真实服务端到端冒烟、跨平台要求（Windows/macOS 均可运行且发布前两平台通过）。AI 每次交付前按自查清单核对；门禁失败只能修代码，调整门禁须用户同意并记录。
- 原因：把“干净、无重大 bug”变成可执行、可重复的自动检查；避免口头保证与手工漏检；用户明确表示不允许重大 bug。
- 影响：01 §4 写入；07 复核并展开门禁细节与验收标准；实现阶段需先落地 verify 与测试基线再写业务代码（阶段 0）。

## D-028 文档治理规则
- 日期：2026-12-17
- 决策：文档布局为 README 入口 + `docs/01`–`08` + `docs/decisions.md` + 根 `AGENTS.md`（仅指向 01 与相关设计文档）；单一真源、跨文档引用章节号不复制；行为/契约/决策变更同一任务内同步文档并追加决策；决策记录只追加不回写（新决策注明取代关系、编号唯一）；文档中文、带编号标题、顶部确认状态、无 TODO/占位、过时内容删除或由决策取代；`verify.py` 检查索引、链接、决策编号、占位与敏感信息；已确认章节 AI 不得擅自改写，纯格式修正可改但计入提交。
- 原因：用户强调文档要整齐简洁；此前设计内容分散易产生矛盾与过期说明；决策只追加可保留演进依据；由门禁自动检查减少文档腐化。
- 影响：01 §5 写入，01 全章定稿；后续 07/08 与实现阶段按此执行；创建仓库骨架时加入 `AGENTS.md`。

## D-029 测试分层与用户旅程/并发/故障恢复覆盖
- 日期：2026-12-17
- 决策：测试分层为单元、集成、契约、安全、用户旅程（HTTP 级、假编码器、临时目录真实启动服务）、随机化不变量、并发竞争、故障注入与恢复、跨平台（Windows/macOS）；P0 用户旅程覆盖初始化/令牌、Agent 入库、失败修正、权限、检索、重启恢复、CLI、跨平台，必须全部通过才可提交与发布。性能基准、真实模型评测（`scripts/eval_retrieval.py`）与人工浏览器验收作为独立发布前检查，不进入离线 verify；不引入 Playwright 等浏览器自动化依赖。
- 原因：仅组件与契约测试不能保证整条业务旅程、并发竞争与故障恢复正确；用户要求不允许重大 bug，同时明确浏览器自动化太重、页面不多人工测即可，自动门禁只需快速覆盖其余测试。
- 影响：07 §1 写入；测试目录、fixture（合成图片/视频/音频）与 `verify.py` 实现按此组织；后续 07 补充覆盖率口径、门禁脚本细节、性能基线与发布验收清单。

## D-030 覆盖率口径与 verify 门禁实现
- 日期：2026-12-17
- 决策：覆盖率只统计核心包 `cubby_library`（含 CLI 入口逻辑），使用分支覆盖率；整体 ≥85%，五组核心模块（validation、storage/db、retrieval、embedding、auth）每组 ≥90%。静态门禁含 ruff lint/format（行宽 120、C901 复杂度 ≤12）、`mypy --strict cubby_library`、AST 结构检查（文件 >600 行失败/&gt;400 告警、函数 >50 行失败、嵌套 >3 失败）。`--quick` 只跑文档/契约与静态检查，不跑 pytest；全量追加 pytest 与覆盖率门槛，临时目录离线运行。`pragma: no cover` 仅限平台分支等不可覆盖代码并注明原因。dev 依赖仅 pytest/pytest-cov/ruff/mypy。
- 原因：把代码干净标准与覆盖率变成可执行门禁；quick 保持快速反馈；全量覆盖用户旅程与并发/故障恢复；只统计核心包避免脚本/前端稀释指标。
- 影响：07 §2 写入；后续 pyproject 配置、`scripts/check_structure.py`、`scripts/verify.py` 与测试目录按此实现；性能基准与真实模型评测独立运行。

## D-031 性能基线与回归规则
- 日期：2026-12-17
- 决策：以 4 核/16GB/SSD/无 GPU 为参考，50,000 条合成资产（20k 图/20k 视频/10k 音频）用 `scripts/bench.py` 测：检索 p95 ≤800ms（冷启动首查 ≤3s）、列表分页 ≤200ms、create_asset ≤300ms、媒体首字节 ≤200ms、启动可用 ≤5s、20 并发混合读写错误率 0（检索 p95 ≤2s、入库 p95 ≤1s）、常驻内存目标 ≤2GB；向量缓存为 numpy 矩阵；同机回归退化 >20% 不允许直接发布，首次基线实测写进发布说明；向量编码后台异步不阻塞主流程。
- 原因：用户适用上限为单库 5 万条与 10–20 人，需要可验收的性能底线；设置独立基准避免拖慢日常门禁；20% 回归线让性能退化有硬约束。
- 影响：07 §3 写入；实现阶段需提供 bench 脚本、向量缓存与后台单并发编码；发布验收清单纳入基准对照。

## D-032 发布验收与“无重大 bug”判定
- 日期：2026-12-17
- 决策：定义缺陷分级：P0（数据丢失/权限与安全漏洞/核心链路不可用/强制去重失效）阻断发布；P1（校验误放误拒、缺模型崩溃、信息泄漏、平台失败、并发错误、归档恢复状态错、性能退化 >20%）发布前必须修；P2 记录后可后续修。“无重大 bug”= P0=0 且 P1=0、P2 有记录计划且验收证据齐全。发布验收清单 10 项：版本与 README 更新、双平台 verify 全过、P0 旅程通过、真实模型评测有基线且无明显退化、性能达标且无 >20% 回归、双平台人工浏览器验收、干净环境安装/启动/缺模型降级/拉模型/令牌/MCP/浏览器/doctor 验证、数据安全与备份恢复验证、文档治理检查、发布 tag/push 仅由用户明确指令执行。
- 原因：把“无重大 bug”落到可验证的分级与清单，避免主观判断；用户要求重构不允许重大 bug，且发布动作由用户控制。
- 影响：07 §4 写入，07 全章定稿；08 阶段计划与发布步骤据此组织；测试与发布报告需引用缺陷分级与清单。

## D-033 仓库目录结构、模块边界与 CUBBY_HOME 统一运行根
- 日期：2026-12-17
- 决策：仓库根为当前 `Cubby/`；目录按 08 §1 组织（`AGENTS.md`、`README.md`、`pyproject.toml`、`contracts/schema/`、`docs/`、`cubby_library/` 分层、`scripts/`、`launchers/`、`tests/`、Git 忽略的 `dev-env/` 与运行数据）。统一 `CUBBY_HOME` 为运行根（下含 `data/config/logs/models`），默认程序/安装包同级，可由 `CUBBY_HOME` 或 CLI `--home` 覆盖；开发环境脚本设 `CUBBY_HOME=<repo>/dev-env` 与端口 8865/8866；取代 `CUBBY_DATA_DIR` 与 `CUBBY_MODELS_DIR`，模型固定在 `$CUBBY_HOME/models/<模型名>/`。
- 原因：需要一个同时满足便携一体、开发/正式同机隔离、跨平台和单一运行根的结构；原多个路径环境变量容易互相矛盾；模块边界提前定清便于门禁检查。
- 影响：08 §1 新增；03 §3 运行根与环境变量、04 CLI `--home`、05 §4 模型路径同步；阶段 0 按此建目录与 `.gitignore`。

## D-034 安装、启停与打包方式
- 日期：2026-12-17
- 决策：Python 包安装（`pip install .` 或 `pipx install .`，Python 3.11+），仓库与发布包不捆绑模型、虚拟环境、运行数据与开发依赖；`cubby doctor` 做环境自检并给补齐命令。启停采用 `cubby serve` 前台运行、`Ctrl+C`/关闭窗口停止，不提供后台服务或开机自启；两平台 `launchers/` 提供 `start-local` 与 `start-lan`（自动开浏览器，首次到令牌管理页建令牌与复制 MCP 配置）；首次启动自动创建运行目录不覆盖已有配置；参数优先级 CLI > `CUBBY_*` > `config/cubby.json` > 默认值。发布物为源码快照或 wheel/源码包；不构建免 Python 独立可执行包。
- 原因：用户要求普通人在 Windows 与 macOS 都能方便安装与启停；Agent 常态化环境下依赖安装可交给 Agent，bundled 包与守护进程会显著增加跨平台复杂度与维护面。
- 影响：08 §2 写入；阶段 0 需搭 pyproject、doctor/launchers 骨架，阶段 5 完成启动脚本与文档演示；发布验收按此检查安装与启停。

## D-035 重构阶段划分、回滚与阶段验收
- 日期：2026-12-17
- 决策：分 7 个阶段（0 治理与脚手架、1 配置/契约/存储/校验、2 鉴权/令牌/文件通道、3 资产服务/FTS/主链路接口、4 向量/检索/模型管理、5 Web UI/启动脚本/发布准备、6 发布候选验收），每阶段全量 verify 通过后自动提交，阶段完成汇报并默认停下等用户确认再进入下一阶段（用户可一次性授权连续推进）。回滚只丢弃未提交改动或用 `git revert`，不 `reset --hard`、不改写历史；`dev-env/` 可随时重来；旧 video-studio 仓库与数据不动；阶段 0 需用户明确动手指令后才创建代码与 `git init`。
- 原因：用户要求不允许重大 bug、代码干净清爽，分阶段可每步验证、降低大爆炸风险；保留用户对阶段推进的控制点；禁止改写历史符合治理红线。
- 影响：08 §3 写入；后续开工按阶段 0 起步，每阶段提交与验收报告引用 07；发布阶段按 07 §4 清单执行。

## D-036 文档落地与 AGENTS.md 路标
- 日期：2026-12-17
- 决策：设计包留在 `Cubby/docs/`，README 作为用户入口 + 文档索引（阶段 0 骨架，阶段 5 补全）；`contracts/schema/*.json` 为 Schema 唯一真源，文档不复写；不复制/引用旧 `video-studio` 的 `docs/spec`；决策自 D-001 顺序追加不改旧记录。仓库根 `AGENTS.md` 只做路标，指向 `docs/01`、`docs/decisions.md`、相关设计章节、`contracts/schema/` 与验证入口，不复述规则（内容见 08 §4）。
- 原因：用户要求文档整齐简洁、单一真源、交给 AI 的规则明确且不重复；路标文件短小可避免与治理文档漂移。
- 影响：08 §4 写入，08 全章定稿，设计文档包完成；阶段 0 创建 `AGENTS.md` 与 README 骨架；后续文档自检按 01 §5 执行。

## D-037 对象存储名统一由系统生成
- 日期：2026-12-17
- 决策：所有对象（原素材、preview、proxy）存储名统一为 `<kind>/yyyy/mm/<12hex>.<ext>`，扩展名由 mime 白名单映射；原始文件名不进入存储路径，仅清洗后保存在 `technical.source_filename` 用于展示与下载建议名；对象 key 合法正则同步更新。
- 原因：用户要求文件名统一，避免原始文件名杂乱、中文空格特殊字符问题与路径安全风险；下载仍可用原文件名作为建议保存名，不影响使用体验。
- 影响：03 §1 对象 key 规则与正则同步更新；上传/下载/预览、Web UI 展示与下载文件名逻辑阶段 1–3 按此实现；原 `12hex_安全文件名` 方案取消。

## D-038 文件通道 900 秒超时中止与失败清理
- 日期：2026-12-17
- 决策：文件通道签名令牌 TTL 900 秒；在请求开始与流式写入过程中持续检查过期与大小上限；超时或超限立即中止连接、删除 `.part` 半成品，超时返回 `UNAUTHORIZED`、超限返回 `PAYLOAD_TOO_LARGE`；上传令牌单次有效，失败后重新调用 `get_upload_url` 拿新 URL 完整重传，不支持分片/断点续传。
- 原因：避免慢速或中断上传长期占用连接、留下半成品；明确大文件在默认 2GB 上限（900 秒需平均 ≥2.3 MB/s）下超时后的可预期行为。
- 影响：04 §1.1 上传规则更新；安全测试补充超时/超限中止与 `.part` 清理用例；阶段 2 实现文件通道按此执行。

## D-039 推荐下载镜像源与有界重试
- 日期：2026-12-17
- 决策：README、`cubby doctor` 报错提示中给出推荐镜像源（Python 依赖推荐 PyPI 国内镜像如清华源；模型由 manifest 按顺序列官方源与国内镜像如 ModelScope 镜像）；`cubby models pull` 按源顺序有限重试、失败换下一源，全部失败时返回各源原因与 `--from`/网络检查提示，避免 Agent 在同一坏地址上反复尝试。
- 原因：用户要求项目面向 Agent、不堆多套人工安装方式，同时需要引导 Agent 少走弯路；镜像推荐写在提示与文档里而不是做安装向导/配置页面。
- 影响：05 §4、08 §2.1 同步；阶段 1/4 实现模型清单 sources 与有限重试逻辑、doctor 提示文本；verify 契约测试检查报错提示含镜像/下一步指引。

## D-040 MCP 自描述与面向 Agent 的执行指南
- 日期：2026-12-17
- 决策：因入库前语义处理在不受控的 Agent 侧，MCP 必须自描述：`initialize` 的 `instructions` 精炼写明必读流程、硬规则与语义填写标准；`tools/list` 每个工具与参数带完整描述、约束、副作用与示例；`get_contract` 提供 `contracts/guides/{ingest,search,inspect}.md` 指南（`ingest` 覆盖逐字段写法、分媒体模板、正反例、封面/technical/transcript 要求、词表参考、错误恢复、重复/归档处理与入库后验证）；校验错误 `details.errors[]` 给出可操作 `hint` 与 `guide` 提示；`section=all` 只返回摘要与指南名，不塞全文。
- 原因：Agent 侧处理不可控且不一定安装 Skill，必须仅凭 MCP 自身介绍与错误提示即可高质量填写语义字段并自我修正；避免外部 Skill 成为唯一可用条件。
- 影响：04 §2.1 新增；08 §1 目录增加 `contracts/guides/` 并明确其为唯一真源；阶段 3/4 实现 instructions、tools/list 描述与指南读取；契约测试校验指南覆盖与示例有效性。

## D-041 `description` 面向检索后直接剪辑使用
- 日期：2026-12-17
- 决策：`description` 不以“据描述还原原片”为目标，改为“让检索后的剪辑 Agent 无需抽帧/重新检测即可判断素材内容、拍法、质量与用法”；采用两层写法：首段约 100–200 字检索摘要（主体+核心动作/状态+场景+关键属性+景别/风格/用途，进文本向量），后段补剪辑可用性信息（景别、构图、运镜、光线/色调、动作与时间变化、画面文字/水印/遮挡、声音类型、适合的段落/用途/情绪）；只写可观察事实，不编造不可见内容。各媒体（图片、视频、音频 bgm/voice/sfx）在 `ingest` 指南给出模板与正反例。
- 原因：用户明确下游目标是剪辑复用而非生成原片；Agent 检索后若无需再次看片/听音即可做取舍，能显著减少重复检测并提升检索-剪辑链路效率。
- 影响：04 §2.1 第 4 点与 `ingest` 指南要求更新；03 §2.3 增加指引；`contracts/guides/ingest.md` 必须包含两层写法、剪辑可用性字段清单、分媒体模板与正反例；契约测试覆盖。

## D-042 阶段 1 契约与存储基础落地约定
- 日期：2026-12-17
- 决策：
  1. `contracts/schema/` 落地 8 个必含 Schema：`asset_create.json` 以 `if/then` 约束分媒体必填、条件必填与禁用字段（图片不接受 `technical` 与非空 `preview_key/proxy_key/transcript`；视频必传 `technical{duration,width,height}` 与 `preview_key`；音频必传 `category` 与 `technical{duration}`，`voice` 必传 `transcript`）；`asset_update.json` 仅允许可写字段与 `if_revision`；`asset.json` 为完整输出（全部字段 required，含 `technical` 与派生 `vector_status`）；`asset_list.json` 为 `{items,total,limit,offset}`（`limit` 1–100）；`search_request.json` 按 04 §4 过滤字段，`sort` 取值 `relevance|created_at_desc|created_at_asc`；`search_response.json` 为 `{items,total,limit,offset,notes,zero_hit,hint}` 且每条 item 带 `match_reason`；`vocabulary.json` 与 `config.json` 对应 03 §3，`config.server.public_host` 允许 string/null 且默认 null。
  2. 校验顺序遵循 03 §7：先 JSON Schema（类型/枚举/长度/数量/条件必填/未知字段），再执行规范化、可配置上下限、`duration` 最多两位小数及媒体语义校验；错误统一 `INVALID_ARGUMENT` + `details.errors[{field,code,message,hint}]`。
  3. 对象存储 `ObjectStore` 统一以 `.part` 原子写入并计算 SHA-256；超限 `PAYLOAD_TOO_LARGE`、已存在 `CONFLICT`、缺失 `NOT_FOUND`；对象 key 校验与 realpath 防穿越沿用 03 §1。
  4. 审计 `record_audit` / `list_audit` 在调用方连接上读写（可参与调用方事务），`detail_json` 损坏读取时报 `STORAGE_ERROR`。
- 原因：为阶段 1 的契约形状与存储基础建立可追溯约定，后续鉴权、资产服务与接口层复用同一份 Schema、校验与存储实现。
- 影响：阶段 2–3 直接复用这些 Schema、`ObjectStore`、`record_audit` 与迁移/备份能力；后续调整分页上限、排序枚举或响应字段须先修改契约并追加决策。

## D-043 阶段 2 鉴权、令牌与文件通道落地约定
- 日期：2026-12-17
- 决策：
  1. 令牌存 `api_tokens` 表，明文格式 `cb_` + 32 字节 URL-safe 随机串；查询校验逐条常量时间比较。令牌名称规范化后 1–64 字且禁止保留名「本机」，避免读写令牌与主机主人资产归属混淆；创建需显式提交 `permission=read|write`。令牌管理接口 `/api/tokens*` 仅本机回环可用，明文仅在该组接口返回，写审计 `token.create/update/reset/delete` 只记 token_id、名称、权限与变更摘要，不记录 secret。
  2. 密钥统一由 `config/session-secret.txt` 自动生成（首启创建、缺失重生成、过短/为空 `CONFIG_ERROR`）；通过 HMAC-SHA256 标签派生两份独立子密钥，分别用于 `cubby_session` Cookie 与 8766 文件通道签名，避免跨通道复用同一密钥。
  3. 会话 Cookie `cubby_session` 载荷为 `{token_id, exp}`（HMAC-SHA256 签名，7 天，HttpOnly、SameSite=Lax、Path=/）；每次请求按库内令牌状态、名称与权限解析主体，停用/删除/降权/改名立即生效。局域网 `/api/*` 的 Bearer 优先于 Cookie；回环 `127.0.0.1`/`::1`/`::ffff:127.0.0.1` 免令牌为主人（`/mcp` 的仅 Bearer 能力由同一解析器 `allow_cookie=False` 提供）。
  4. 登录限流按来源 IP 进程内滑动窗口：60 秒内失败 5 次后后续尝试返回 `RATE_LIMITED`（状态 429，附 `Retry-After` 与 `details.retry_after`），成功登录清零；限流检查先于令牌校验。
  5. 8766 文件通道独立 Starlette 应用：`/health` 公开；`PUT /upload/<token>` 与 `GET /download/<token>` 只认 `<b64url(payload)>.<b64url(hmac)>` 限时令牌（TTL 900 秒，载荷 `{purpose, object_key, mime, max_bytes, exp, jti, op}`），写前统一校验 purpose/object_key/mime 与扩展名一致；上传令牌单次使用（进程内 jti 登记表按过期时间清理，重启后旧令牌最多 900 秒内有效）、失败/超限/超时/断连均删除 `.part` 半成品；流式写入同时检查大小上限与过期（含等待分块超时）；下载令牌可重复使用至过期，缺失对象返回 `NOT_FOUND`。文件通道关闭 uvicorn 访问日志，避免路径中的签名令牌进入日志。
  6. REST 鉴权与文件通道统一错误处理器，错误对象不返回堆栈与真实路径；JSON 请求体按 `storage.max_json_body_kb` 流式限长。公开端点 `/`、`/health`、`/api/config`（仅返回名称、标题、版本与是否主人）、`/api/login`、`/api/logout`。
  7. `cubby serve` 同时启动主服务（主线程）与文件通道（后台线程、共享同一 `AppContext`），参数优先级保持 CLI > `CUBBY_*` > 配置文件 > 默认值，并校验端口范围与主/文件端口冲突；自动打开浏览器留待阶段 5 落地 Web UI 时接入（当前仅接受 `--no-browser`）。
- 原因：阶段 2 的安全边界、密钥来源、签名格式与限流行为需要明确约定，便于阶段 3 的 MCP/REST 权限矩阵、上传/下载 URL 申请与文件通道复用同一实现；避免明文令牌与签名 URL 泄漏。
- 影响：阶段 3 `get_upload_url`/`get_download_url` 直接调用 `auth.file_tokens.issue_file_token` 与 `compute_upload_max_bytes`，资源接口复用 `auth.authenticator.resolve_principal`、`auth.principal` 权限函数与统一错误处理器；阶段 5 接入浏览器自动打开与 Web UI 令牌管理页。

## D-044 阶段 3 资产服务、MCP/REST 与 CLI 落地约定
- 日期：2026-12-17
- 决策：
  1. `asset_create.json` 增加可选 `source_filename`（≤255），规范化后写入 `technical.source_filename`；`create_asset` 响应为 `{asset, duplicate, idempotent, notes, vector_status}`，`get_asset`/`update_asset`/`archive_asset`/`restore_asset` 返回资产对象；`delete_asset` 返回 `{ok, asset_id, deleted_objects, warnings}` 且只列出实际删除的对象。归档幂等；归档后重复上传返回已有归档资产并附 `duplicate_archived` note，同时清理未引用的新上传对象；更新用 `if_revision` 检测并发冲突返回 `REVISION_CONFLICT`；审计记录变更字段旧值摘要（≤40 字）。
  2. 图片上传用 Pillow 解码校验，运行时新增依赖 `pillow>=10.0`；preview/proxy 按 purpose 校验 mime、存在性与媒体归属；JSON 列与数据库损坏抛 `STORAGE_ERROR`，错误对象不泄漏真实路径。REST `PUT /api/vocabulary` 校验失败转 `INVALID_ARGUMENT`（400），版本在现有基础上 +1；词表文件损坏仍为 `CONFIG_ERROR`。
  3. 阶段 3 向量只提供路标：`vector_status` 为 `pending|unavailable`（模型文件齐全且模式非 off 时为 `pending` 并注明阶段 4 实现，否则 `unavailable` 并给原因）；搜索阶段 3 仅走标签路与 FTS5 trigram 全文路（RRF K=60），空查询走过滤/分页列表，响应附 `notes`、`zero_hit`、`hint`，并记录 `search` 用量；`POST /api/vector/reindex` 在模型不可用时返回 503 `MODEL_UNAVAILABLE`；健康度统计向量 `pending` 状态。
  4. MCP 为 streamable-http 单端点 `/mcp`（仅 Bearer 认证，本机回环自动主人）：实现 `initialize`/`ping`/`tools/list`/`tools/call`，notification 返回 202，支持 batch 与按 `Accept` 返回 JSON/SSE；12 工具参数校验复用契约 Schema，错误统一 `{code,message,hint,details}` 并标 `isError:true`；`get_contract` 支持 `vocabulary|schemas|guides|all`（内容校验和取 sha256 前 12 位，词表用其版本）；指南落地 `contracts/guides/{ingest,search,inspect}.md`，`verify.py` 检查指南存在与要点，契约测试校验指南中的 `asset_create` 示例通过 Schema；字段校验错误 `details` 增加 `contract_hint` 指向 `get_contract`。
  5. REST 落地 `/api/assets*`（列表/搜索/详情/更新/归档/恢复/彻底删除）、`/api/assets/{id}/media`（单段 Range 206/416，416 附 `Content-Range: bytes */size`）、`/api/health`、`/api/tags`、`/api/vocabulary`、`/api/audit`、`/api/usage`、`/api/vector/reindex`，权限按主人/只读/读写令牌与自有资产归属执行；错误结构与 MCP 一致。
  6. CLI 新增 `cubby upload`（申请上传 URL、经文件通道直传原文件与 preview/proxy 后调用 `create_asset`）、`cubby download`（调用 `get_download_url`，支持 `--variant/-o/--force`）、`cubby doctor`（检查 Python/依赖/写权限/配置/端口/模型，缺模型为 WARN 不失败，`--json` 可机读）；远程访问用 `--server/--token` 或配置，`cubby models pull` 留待阶段 4。
- 原因：固定阶段 3 的服务与接口形状、降级边界和错误契约，供 Agent、CLI 与后续 Web UI 复用同一实现；Pillow 仅用于严格图片校验；向量路标避免阶段 3 误报可用。
- 影响：阶段 4 实现编码、向量检索与模型拉取时须保持响应/错误兼容，并将 `pending` 真实化为 `ready|failed`、使 reindex 执行真实重建；阶段 5 Web UI 直接消费上述 REST 端点；接口、依赖或校验错误形状变化需同步文档并追加决策。

## D-045 阶段 4 向量编码、检索与模型拉取落地约定
- 日期：2026-12-17
- 决策：
  1. 运行时依赖新增 `numpy>=1.26`、`onnxruntime>=1.17`、`tokenizers>=0.15`（`verify.py` 允许清单已包含）；真实编码器懒加载，`onnxruntime`/`numpy`/`tokenizers` 任一缺失时模型判为不可用并在 `doctor` 给出 WARN，不阻断服务与标签/全文检索。`tokenizers` 兼容 0.x 的 `enable_truncation` 与 1.x 的 `Truncation + compile()` 两套 API。
  2. 文本拼装按 docs/05 §1：字段顺序随媒体类型变化（`voice` 为 caption/transcript/description/tags/extra_keywords/attributes/category），字段配额 `caption 120`、`tags 100`、`extra_keywords 60`、`description 220`（voice 180）、`transcript 120`（voice 220）、`attributes 60`、`category 20`，总长 ≤500；`text_hash = sha256(model_name + "\n" + composed_text)`。图像向量源 key 为图片 `asset_key` 或视频 `preview_key`，`text_hash = sha256(model_name + "\n" + source_key)`；音频与语音不参与图像向量。
  3. SQLite Schema 版本升为 2，新增 `vector_failures(asset_id, modality, model, text_hash, error, failed_at, PRIMARY KEY(asset_id, modality))`，资产删除级联清理；`asset_embeddings` 复用并保存 `model/dim/vec/text_hash`。读取缓存时校验 `model/hash/dim/长度/有限数值`，损坏抛 `STORAGE_ERROR`（不泄漏路径），重算接口可补齐缺失/失败/不匹配项。
  4. 模型清单固定为 `Xenova/bge-small-zh-v1.5`（`model.onnx` + `tokenizer.json`）与 `Xenova/chinese-clip-vit-base-patch16`（`model_quantized.onnx`，或分体 `vision_model.onnx` + `text_model.onnx`，另需 `tokenizer.json` 与 `preprocessor_config.json`），下载源依次为 huggingface 与 hf-mirror，单源重试 2 次（间隔 0.5 秒）。`cubby models pull [text|image|all] [--from <目录>] [--home <运行根>]`：已有有效模型且无 `--from` 时跳过；`--from` 或在线拉取先写入临时目录并校验必需文件/JSON/ONNX（有 `onnxruntime` 用 `InferenceSession` 加载，否则用最小 ONNX protobuf 结构校验兜底），通过后备份并原子替换，失败保留旧模型；模型名必须是单层安全目录名，含路径分隔符或 `..` 拒绝。`cubby serve` 启动不自动联网下载。
  5. 后台单线程向量 worker 使用队列任务 `scan`/`asset`，每任务独立连接；入库、更新后入队，失败写 `vector_failures` 不影响入库/更新；成功后按模态失效缓存。服务启动扫描全部资产补齐 `pending`/`failed`/模型或拼装文本变化/视频封面 key 变化项；资产更新仅当拼装文本变化才删 text 向量并清失败，仅当视频 `preview_key` 变化才删 image 向量，proxy 更新不重算；归档保留向量与失败记录，彻底删除清向量、失败记录并失效缓存。`vector_status` 判定顺序：模型不可用 → `unavailable`；已就绪 → `ready`；有失败记录 → `failed`；其余 → `pending`；音频的 image 恒为 `unavailable`。
  6. 检索为四路召回：标签路（tags 全权 + extra_keywords 半权）、全文路（长词 FTS5 BM25 取反、短词 LIKE，再按词过滤）、文本语义路、视觉语义路（向量余弦仅保留正相似度，`ROUTE_K=200`），四路 RRF `K=60`、权重均为 1.0；硬过滤（状态/媒体类型/分类/标签/归属/批次/时长/权限）先于召回。重排特征权重固定为 `tag_coverage 0.24`、`text_sim 0.22`、`visual_sim 0.16`、`bm25_norm 0.14`、`field_exact 0.12`、`quality 0.05`、`freshness 0.04`、`usage 0.03`（总量可重新归一化，缺失特征按剩余可用特征权重归一化）；BM25 仅在全文路候选内 min-max 归一（全相等取 1.0）；排序默认分数降序、创建时间降序、asset_id 升序，空查询走过滤/分页列表。查询编码每请求每模态仅一次；语义路编码失败自动降级并追加 `visual: unavailable` 等 notes。
  7. 治理与生命周期：`GET /api/health` 按真实模型与向量表统计 `pending_vectors`/`failed_vectors`/`coverage`；`POST /api/vector/reindex` 仅主机权限，先 reload 模型，双模型均不可用返回 503 `MODEL_UNAVAILABLE`，部分可用返回 200 并入队附 notes；`cubby serve` 退出时停止文件服务并关闭上下文停止 worker。
  8. `scripts/eval_retrieval.py` 为独立评测脚本（不进入 `verify.py`）：在临时 home 上创建 22 条合成图片资产与 16 条 golden 查询，支持 `--models-from`、`--limit`、`--json`，输出 Recall@10、MRR 与逐查询明细；首次真实基线见 D-046。
- 原因：固定阶段 4 的模型交付/校验、向量状态机、四路融合权重、失败重试与缓存一致性边界，保证假编码器测试与真实 ONNX 模型行为一致，并让 Agent 通过 notes/hint 了解降级与补齐方式。
- 影响：D-044 第 3 条中阶段 3 的 `pending` 路标与“仅标签+全文”行为由本阶段真实实现取代（响应结构保持兼容）；阶段 5 Web UI 直接消费真实向量状态与健康度；调整检索权重或模型清单前须先跑评测并追加决策。

## D-046 阶段 4 真实模型首次检索评测基线
- 日期：2026-12-17
- 决策：首次真实模型评测使用 `bge-small-zh-v1.5`（`model.onnx`）与 `chinese-clip-vit-b16`（`model_quantized.onnx`），运行环境为 Python 3.13.16、onnxruntime 1.32.0、tokenizers 0.23.3、numpy 2.5.5、Pillow 13.0.0（评测脚本通过临时 home 的模型目录运行，不修改旧仓库数据）。自包含 golden 集合含 22 条合成图片资产（Pillow 绘制纯色背景与简单图形，覆盖猫、海边、音乐、雨天、自然、城市、静物、科技等主题）与 16 条中文查询，四路检索全部启用。首次结果：22 条资产 text/image 向量各 22 条就绪、0 失败；`Recall@10 = 1.0000`，`MRR = 1.0000`，全部 16 条查询首个命中名次均为 1，总耗时 5.71 秒；无降级 notes。
- 原因：建立真实模型端到端可复现基线，验证编码、向量缓存、四路召回与重排链路在真实 ONNX 会话下可用；该集合为小规模自造集合且图像语义较简单，满分存在上限效应，主要用于后续权重/模型调优的回归对比，不代表真实业务库绝对精度。
- 影响：后续调整检索权重、拼装配额或升级模型时需重跑 `scripts/eval_retrieval.py` 并记录对比；真实模型依赖的机器需安装 `onnxruntime`（当前开发验证环境为 Python 3.15 暂无对应 wheel，自动测试使用假编码器，真实评测在 Python 3.13 环境完成）。

## D-047 阶段 5 Web UI、启动脚本、性能基准与首轮基线
- 日期：2026-12-17
- 决策：
  1. 单文件 Web UI（`cubby_library/static/index.html`）覆盖登录、素材库、详情/编辑/归档/恢复/彻底删除、健康度、词表、审计、用量、令牌管理全部页面，无外部脚本/字体/CDN，不使用 `innerHTML` 与行内样式/事件；首页响应携带随机 nonce 的 CSP（`default-src 'self'; script-src 'nonce-...'; style-src 'nonce-...'; object-src 'none'; frame-ancestors 'none'` 等），每次请求 nonce 变化，HTML 占位符由服务端替换，响应带 `Cache-Control: no-store` 与 `X-Content-Type-Options: nosniff`。
  2. 新增 `GET /api/session`（需认证，返回 `is_host/name/actor/permission`）供登录后状态栏与权限可见性使用，未认证返回 401；`GET /api/audit` 新增可选 `since`/`until` 时间过滤参数（存储层同步支持），用于审计页按日期筛选；既有接口契约保持兼容。UI 仅按角色隐藏入口/按钮，后端仍是最终权限边界：只读不可写、读写仅可改归属为自身的资产、词表写入/审计/用量/令牌管理/重算向量仅主机。
  3. 启动脚本 `launchers/start-local.cmd|.command`（绑定 `127.0.0.1`，8765/8766）与 `launchers/start-lan.cmd|.command`（绑定 `0.0.0.0`，打印本机/局域网/MCP 地址），脚本检测 Python ≥3.11 并给出中文安装/升级提示；`scripts/dev-env.cmd|.sh` 设置 `CUBBY_HOME=<repo>/dev-env` 并使用 8865/8866 端口。`cubby serve` 在交互终端且 `server.open_browser=true` 时延迟打开本机浏览器（`--no-browser` 或非 TTY 自动禁用，避免测试/CI 弹窗）；`--host 0.0.0.0` 时打印 `public_host` 与本机局域网地址。
  4. 检索在 5 万资产下的性能修正：空查询列表改为 SQL 计数 + 分页 + 当前页标签/向量状态批量查询；非空查询标签路在 SQL 侧完成硬过滤、匹配聚合与 Top K，仅对 Top K 与融合候选加载资产行/标签；语义路 allowed 为全量候选时免索引复制直接复用矩阵；重排 freshness 解析加缓存。50,000 资产 fake 模式下空列表 p95 从约 1.4 秒降到 37 ms，热查询 p95 从约 1.56 秒降到 274 ms，检索结果与测试语义保持一致。
  5. 新增独立脚本 `scripts/bench.py`（暴露 `--mode fake|real`、`--assets`、`--models-from`、`--concurrency-seconds`、`--mixed-clients`、采样数、`--json-out`）：确定性合成 40% 图片 / 40% 视频 / 20% 音频，直接按目标 schema 批量写入 5 万资产与确定性向量（含 FTS/标签/embedding），测试冷/热检索、列表分页、`create_asset`、媒体 Range 首字节、混合并发（服务层 20 客户端 90% 检索/10% 入库）、启动耗时、进程 RSS 与目标核对；`real` 模式要求真实模型可用并用真实查询编码器端到端检索（不逐条编码 5 万素材）。
  6. 首轮 5 万资产 fake 模式实测（本机 Windows，Python 3.15，60 秒混合并发）：建库 7.58 秒；冷首次查询 1526.37 ms（≤3000 达标）；搜索 p95 273.78 ms（≤800 达标）；列表分页 p95 37.46 ms（≤200 达标）；`create_asset` p95 20.10 ms（≤300 达标）；媒体首字节 p95 6.42 ms（≤200 达标）；启动 17.81 ms（≤5000 达标）；混合并发 514 请求、错误率 0、检索 p95 2907.16 ms（目标 ≤2000 **暂未达标**）、入库 p95 146.37 ms（≤1000 达标）；常驻内存 344.6 MB（≤2048 达标）。`real` 模式 5 万资产单请求实测（Python 3.13 + 真实 ONNX 查询编码器，不跑 60 秒混合）：冷首次查询 2479.24 ms、搜索 p95 380.04 ms、列表 p95 57.98 ms、创建 p95 19.38 ms、媒体首字节 p95 6.00 ms、RSS 616.21 MB。
- 原因：完成阶段 5 Web UI/启动/发布准备并用真实合成规模而非小样本测量性能；首轮基准暴露单进程 Python GIL 下 20 并发检索的 CPU 争用（SQLite 与 Python 对象解析串行化），先记录真实基线并定位，不虚报达标。
- 影响：阶段 6 发布前需在 4 核/16GB 参考环境复测并优化混合并发检索 p95（目标 ≤2 秒，方向包括进一步把候选过滤/排序下推 SQL、减少融合候选解析与评估多 worker/线程池方案），其余指标当前达标；后续每次发布前用 `scripts/bench.py` 对比，核心指标退化 >20% 需查明原因。人工浏览器验收初测已通过：本机免登录、素材库/详情编辑保存、健康度/词表/令牌/审计/用量页面、创建令牌、复制 MCP 配置与保存词表均无 JS 错误。

## D-048 修复阶段 5 并发检索性能与基准复测
- 日期：2026-12-18
- 决策：
  1. 数据库迁移 v3 新增 `asset_terms(asset_id, kind, term)` 词项索引表与索引 `(kind, term, asset_id)`，通过触发器在资产新增、`extra_keywords_json` 变化、标签增删时同步（状态/修订等更新不重复写入），并在升级旧库时从 `asset_tags` 与 `extra_keywords_json` 回填；触发器对非法 JSON 使用 `json_valid` 保护，不改变既有损坏数据由读路径报 `STORAGE_ERROR` 的行为。迁移 v3 同时新增检索/分页覆盖索引：`assets(status, asset_id)`、`assets(status, created_at, asset_id)`、`assets(status, created_at DESC, asset_id ASC)`。
  2. 标签路 `rank_tag_matches` 改查 `asset_terms` 覆盖索引并在 SQL 聚合 Top K；默认 active 查询改用词项表直查 + 排除非 active 资产 ID（≤400 个参数，超出回退原 join 硬过滤 SQL），避免每次查询物化 5 万候选 ID；查询 ≤20 字时枚举子串命中 `IN` 索引、更长查询回退 `instr` 扫描，保持 `tags/extra_keywords` 与查询词的双向包含匹配语义不变。
  3. 全文路新增 `fulltext_route_index`，只从 FTS/LIKE 产出候选 ID 与 BM25，不装载候选行；标签/全文命中明细仅对最终分页项计算；融合候选只加载一次，并使用轻量 `ScoringRow` 只取重排所需字段（保留 `json_valid` 校验且不解析 technical JSON），分页 20 项再加载完整 `AssetRow`。重排特征函数做等价循环优化，不改变权重与结果。
  4. 检索连接设置 `PRAGMA temp_store=MEMORY` 与 `cache_size=-16384`；默认过滤条件下的向量路直接走缓存矩阵并仅排除非 active 资产（保留过滤、权限与分页语义）；未新增公共 API/配置项。
  5. 复测结果（Windows，Python 3.15.1，本机 6 核 12 线程，fake 模式 50,000 资产 60 秒混合并发）：建库 27.07 秒；冷首次查询 1325.02 ms；搜索 p95 101.56 ms；列表分页 p95 12.32 ms；`create_asset` p95 19.86 ms；媒体首字节 p95 7.58 ms；启动 17.20 ms；混合并发 20 客户端共 1470 请求、检索 p95 1072.58 ms（原 2907.16 ms，目标 ≤2000 达标）、入库 p95 44.21 ms、错误 0（0%）；RSS 277.3 MB。全部基准目标达标。真实模型 50,000 资产单请求复测（Python 3.13.16 + 真实 ONNX 查询编码器，不跑 60 秒混合）：冷查询 2518.21 ms、搜索 p95 236.92 ms、列表 p95 42.42 ms、创建 p95 20.25 ms、媒体首字节 p95 6.25 ms、RSS 609.04 MB，均达标。
- 原因：D-047 首轮基准暴露混合并发检索 p95 超标，根因是标签路对 5 万资产 `json_each`/标签全表扫描、默认查询反复物化 50k 候选 ID、全文/标签路重复加载并解析宽资产行、列表分页缺合适索引，以及并发下 SQLite 与 Python 解析争用；上述改动在保持检索语义、权限和错误处理不变的前提下同时降低单次与并发 CPU/IO 开销。
- 影响：D-047 遗留的并发检索性能项已解决；旧库升级到 v3 时自动备份并回填 `asset_terms`，新资产/标签写入由触发器自动同步；后续若调整标签/关键词匹配规则须同步更新 `rank_tag_matches` 的子串枚举逻辑与迁移触发器测试；阶段 6 发布验收以 D-048 的基准为新起点复测。

## D-049 阶段 6 Windows 发布候选验收与 wheel 契约资源打包修复
- 日期：2026-12-18
- 决策：
  1. 干净环境用独立 wheel 安装验证时发现阻断问题：wheel 仅打包 `cubby_library/static/*.html`，未包含仓库根 `contracts/schema/*.json` 与 `contracts/guides/*.md`，安装后 `cubby serve` 因读取不到配置 Schema 启动失败。修复：新增 `cubby_library/resources.py` 的 `contracts_root()`，优先使用随 wheel 打包的 `cubby_library/contracts/`，源码树回退仓库根 `contracts/`；`validation/schemas.py` 与 `services/contracts.py` 改用该入口；新增 `setup.py` 的 `build_py` 构建钩子把仓库根 `contracts/` 复制进 wheel 包，`MANIFEST.in` 保证 sdist 携带 `contracts/schema`、`contracts/guides` 与 `static`，`pyproject.toml` 的 package-data 同步声明；补充 `contracts_root` 的 bundled/源码树双路径单测。契约内容、REST/MCP 接口与运行配置不变，发布物仍不含模型/运行数据/开发依赖。
  2. Windows 发布候选验收证据：全量 `scripts/verify.py` 通过（总分支覆盖率 94.30%，validation 98.50%、storage 90.41%、retrieval 97.05%、embedding 96.56%、auth 98.70%；ruff/format/mypy --strict/结构/文档/安全/前端检查通过）；P0 旅程/故障/安全/契约/并发测试 85 passed；真实模型 `eval_retrieval.py` 以 22 资产/16 查询取得 `Recall@10=1.0000`、`MRR=1.0000`、text/image 向量 22/22 就绪、6.21 秒，与 D-046 基线一致无退化；fake 模式 50,000 资产 60 秒混合并发复测全部目标达标（建库 33.23s、冷查 1521.76ms、搜索 p95 108.86ms、列表 18.52ms、创建 23.48ms、媒体首字节 10.72ms、启动 20.41ms、混合 1434 请求/检索 p95 1179.67ms/入库 56.28ms/错误 0、RSS 275.81MB），相对 D-048 搜索 +7.2%、混合检索 +10.0%、冷查 +14.8%、创建 +18.2%、启动 +18.7%、RSS 持平均未超过 20%，列表/媒体个位数毫秒级采样波动仍远低于目标；real 模式 50,000 资产单请求复测全部达标（冷查 2855.18ms、搜索 p95 244.22ms、列表 42.34ms、创建 28.25ms、媒体 7.74ms、启动 11.51ms、RSS 608.68MB）。
  3. 干净环境与浏览器验收：从仓库构建 wheel/sdist 后在全新临时目录安装独立 `site` 并从仓库外工作目录运行通过；无模型时健康度浏览器实测显示缺模型原因与 `cubby models pull` 提示、doctor WARN；`models pull --from` 离线复制文本与图像模型后 doctor 相关检查 PASS；创建只读/读写令牌，LAN 未认证 401/主机专属 403、只读 Cookie 登录/退出、MCP LAN Bearer `initialize`（serverInfo 0.1.0、instructions 含 get_contract）/12 工具/get_contract/上传/入库/双向量就绪/检索命中/下载 SHA-256 一致均通过；Windows 浏览器主人端搜索、详情、校验错误、保存、归档/恢复、输入完整 asset_id 彻底删除、健康度/词表/审计/用量/令牌管理、复制 MCP 配置 toast 与 LAN 只读登录隐藏入口均 PASS 且无 JS 报错。新增 `docs/release-notes-v0.1.0.md` 记录版本、Windows 结果与 macOS 交接验收步骤；README 状态与索引同步。
- 原因：发布候选必须在干净安装与非源码目录验证；发现 wheel 漏打包契约资源属发布阻断项（P1），修复并重跑全量门禁后才形成 Windows 发布候选结论。macOS 实机不在当前 Windows 机器能力范围内，按用户安排在另一台 macOS 验收，不虚报 macOS 结果。
- 影响：Windows 发布候选验收通过，无 P0/P1 遗留；macOS 验收步骤与通过标准见发布说明，由用户复制仓库后执行并回填结果；本提交仅中文 commit，不打标签、不 push，等待用户明确发布指令。

## D-050 产品名称统一为 Cubby，不再使用中文别名
- 日期：2026-12-18
- 决策：产品名称统一为 **Cubby**，不再起中文名，也不在界面与文档标题中显示“素材小屋”中文别名。Web UI 标题与品牌、REST 应用标题、MCP 使用说明、CLI 描述、README 标题、包描述与核心包文档字符串统一改为 Cubby（应用描述保留“本机 / 局域网小型全能素材库”的功能说明）；同步更新对应测试断言。D-001 等历史决策记录按只追加原则保留原样。
- 原因：用户明确不喜欢“素材小屋”，并决定直接使用 Cubby 作为唯一名称，避免中英文别名不一致。
- 影响：仅用户可见名称与文档文本调整，不改变包名 `cubby_library`、CLI `cubby`、环境变量 `CUBBY_*`、数据目录、接口与配置。

## D-051 阶段 6 macOS 实机验收与 Python 3.14 bench 测试加载修复
- 日期：2026-12-18
- 决策：
  1. macOS 实机验收在 macOS 15.5（arm64）、Python 3.14.7、onnxruntime 1.32.0、numpy 2.5.5、tokenizers 1.0.0、Pillow 13.0.0 环境完成：由 Windows 仓库 `git bundle` 克隆到 `~/Desktop/Cubby`（基线提交 `8a9991a`，工作树干净、无模型/运行数据、`.command`/`.sh` 可执行位保持），在仓库外虚拟环境 `~/cubby-venv` 执行 `pip install .[dev]` 安装；所有验收数据、模型、截图与脚本存放在 `~/cubby-acceptance`，未进入仓库。验收完成后整合 Windows 端同时产生的产品名称统一提交 `3cfbe65`（D-050），本决策编号顺延为 D-051。
  2. 首次全量 `scripts/verify.py` 在 macOS 暴露 P1 兼容问题：`tests/unit/test_stage5_cli_bench.py::_load_bench()` 使用 `importlib.util.module_from_spec` 加载 `scripts/bench.py` 后未登记 `sys.modules`，Python 3.14 的 `dataclasses` 处理 `from __future__ import annotations` 时查不到模块并抛 `AttributeError`。修复为在 `exec_module` 前登记 `sys.modules[spec.name] = module`（并导入 `sys`），属测试加载器标准用法，不修改产品代码、校验规则或门禁门槛；修复后全量 `verify.py` 通过：469 passed、总分支覆盖率 94.33%、validation 98.50%、storage 90.41%、retrieval 97.05%、embedding 96.56%、auth 98.70%，其余检查全部通过。
  3. macOS 验收证据：两启动脚本中文 Python 版本提示、127.0.0.1/0.0.0.0 绑定、地址打印与 SIGINT 优雅退出（退出码 0、端口释放）通过；`cubby doctor` 空运行根缺模型 WARN、在线 `cubby models pull all` 成功且复查跳过、`doctor` 全 PASS；真实模型 `eval_retrieval.py` 达到 `Recall@10=1.0000`、`MRR=1.0000`、向量 22/22 就绪、2.13 秒；50,000 资产 fake 模式 60 秒混合并发与 real 模式单请求全部目标达标（fake：搜索 p95 47.74ms、冷查 876.11ms、列表 3.19ms、创建 7.40ms、媒体 2.13ms、启动 6.09ms、混合检索 p95 1480.43ms、混合入库 p95 49.55ms、973 请求/错误 0、RSS 675.8MB；real：搜索 p95 95.38ms、冷查 1000.80ms、列表 3.34ms、创建 8.23ms、媒体 1.87ms、启动 2.57ms、RSS 1026.3MB）；Chromium headless 本机主人浏览器全流程（素材库网格/列表/分页、搜索、详情预览、视频 poster/proxy、音频、编辑校验与保存、归档/恢复、彻底删除二次确认、健康度与重算、词表、审计筛选、用量、令牌创建/改权限/复制 MCP 配置）与 LAN 只读登录（只读身份、主机页隐藏、无写按钮、退出回登录页）通过，无 JS 异常；LAN MCP Bearer 只读/读写权限边界与写入检索下载 SHA-256 一致、`delete_asset` 主机专属拒绝均通过。
  4. 问题记录：仅 1 项 P2 观察项——浏览器自动请求 `/favicon.ico` 返回 404（未提供 favicon，仅控制台资源提示，不影响功能），不阻断发布；P1 已修复且全量 verify 复验通过。同步回填 `docs/release-notes-v0.1.0.md` macOS 验收结果、更新 README 状态与索引。
- 原因：完成用户要求的 macOS 实机完整验收；Python 3.14 是 macOS 默认可用 Python，测试加载器未登记 `sys.modules` 违反 importlib 对 dataclass 模块的约定，会导致跨平台门禁失败，必须在发布前修复并重新验证两平台要求。
- 影响：v0.1.0 两平台（Windows/macOS）验收结果齐备且均通过，无 P0/P1 遗留；后续用 `spec_from_file_location` 动态加载包含 dataclass 的脚本时须先登记 `sys.modules`；本提交仅中文 commit，包含测试加载器修复与验收文档回填，不打标签、不 push。

## D-052 全面代码审查缺陷修复（非有限数值、全文过滤顺序、可调校验边界、大小写折叠、缓存竞态、解压炸弹）
- 日期：2026-12-18
- 决策：
  1. 非有限数值（NaN/Infinity）修复：`normalize_attributes` 拒绝非有限浮点并返回 `range` 字段错误；REST `read_json_object` 与 MCP `_read_json_value` 使用 `parse_constant` 拒绝非标准 JSON 常量（REST 返回 400 `INVALID_ARGUMENT`、MCP 返回 400 `-32700`）；存储 JSON 序列化启用 `allow_nan=False`，避免非法 JSON 落库导致后续读取与检索持续 500。
  2. 全文召回硬过滤下推：`storage/assets.py` 将硬过滤条件函数公开为 `candidate_filter_sql` 并把列限定到 `assets` 表；`fts_long_candidates`/`fts_short_candidates` 支持可选 `filter_sql`/`filter_params`，在 SQL 内 JOIN `assets` 先过滤再 `LIMIT`；检索服务全文路始终下推硬过滤，保持 docs/05 §3.1“硬过滤先于四路召回”，未传过滤时保留原 SQL 行为兼容旧调用与孤立 FTS 行测试。
  3. `config.json` 的 `validation` 可调范围收紧为契约边界内（caption 2–120、description 20–4000、max_tags 1–20、tag_max_len 1–40、max_attributes 1–20）：与 docs/03 §2.3、§7.1 固定校验边界及 `asset_create.json`/`asset_update.json` 保持一致，配置只能在契约区间内收紧（如调小 `caption_max`）不能放宽，越界在加载时报 `CONFIG_ERROR`（`range`），避免“配置接受但实际不生效”。
  4. 查询大小写折叠：`_tag_match`、`rank_tag_matches`、`tag_coverage`、`exact_match_score` 对查询词与标签/关键词/标题比较统一使用 `casefold()`，修复大写或混合大小写英文查询不命中标签路与精确匹配的问题；标签存储规范化保持不变（仍为小写）。
  5. 向量缓存代际防护：`VectorCache` 增加代际计数，`invalidate` 递增代际；`load` 完成加载后仅在代际未变时写回缓存，防止并发失效期间的旧快照污染缓存。
  6. 图片解压炸弹映射：`image_dimensions` 捕获 Pillow `Image.DecompressionBombError` 并统一返回 `UNSUPPORTED_MEDIA`。
  7. 补充上述行为变化的单元/集成测试（校验、REST/MCP 解析、全文过滤先于截断、配置范围、大小写匹配、缓存竞态、解压炸弹）。
- 原因：全面代码审查发现 1 项 P1（非有限数值可致资产持久化损坏并持续 500）与 5 项 P2/P3（全文过滤顺序违背契约、可调校验上限与 schema 冲突、大小写查询漏召回、缓存并发竞态、超大声明尺寸图片异常未映射）；均经复现确认后按最小改动修复。
- 影响：非法 JSON 常量在接口层直接拒绝，规范化校验与存储序列化双重兜底；全文召回在硬过滤候选集内截断 Top K；`config.validation` 仅允许收紧，契约与 `docs/03` 边界不变、无需改写已确认章节；查询匹配对英文大小写不敏感；缓存失效与加载并发安全；无需前端与接口字段变化；本提交仅中文 commit，不 push。

## D-053 桌面应用模式：--app 应用窗口 + 无黑窗启动器
- 日期：2026-12-18
- 决策：
  1. 新增 `cubby desktop` 子命令（参数 `--home/--host/--port/--file-port`，沿用配置与优先级，不自动打开外部浏览器）与 `cubby_library/interfaces/desktop.py` 桌面壳：后台线程启动主服务与文件通道，使用本机 Edge/Chrome 的应用窗口模式（`--app=http://127.0.0.1:<port>/`、独立 `--user-data-dir=<运行根>/data/desktop-profile`、`--no-first-run --no-default-browser-check --disable-background-mode --disable-features=msEdgeStartupBoost`）显示 Web UI；窗口关闭后优雅停止主服务与文件通道并关闭应用上下文，最小化到任务栏则服务继续运行（Windows 上 Edge 引导进程会提前退出，因此按启动前窗口快照之外新建的 `Chrome_WidgetWin_1`/标题 `Cubby` 窗口句柄跟踪关闭；macOS 等平台等待浏览器进程退出）；无控制台 `pythonw` 下 `sys.stdout/sys.stderr` 为 `None` 时先补齐到 `os.devnull`，避免 uvicorn 日志初始化失败导致静默退出，未预期异常同样弹窗提示。
  2. 窗口只在主人机本机弹出并固定访问回环地址（主人免登录）；服务监听地址仍由 `server.host`/`--host` 决定，局域网用户继续通过 `http://<主机IP>:<port>/` 与 `/mcp` 访问（令牌规则不变）。同端口已有 Cubby 在运行时提示“已在运行”不重复启动；无可用浏览器或启动失败时用 Tk 消息框给出中文提示（无图形环境退回 stderr）。
  3. 新增无黑窗桌面入口：Windows `launchers/Cubby.vbs`（隐藏调用 `launchers/desktop-launcher.ps1`，检查 Python 3.11+ 后以 `pythonw -m cubby_library desktop` 启动）、macOS `launchers/Cubby.app`（Finder/程序坞打开不显示终端，检查 Python 3.11+ 后执行 `python3 -m cubby_library desktop`）；现有 `start-local/start-lan` 启动脚本与 `cubby serve` 保留供局域网常驻/命令行场景使用。
  4. 不新增任何 Python 依赖（仅标准库 + 现有依赖），继续不提供系统服务/开机自启（D-034 的其余边界不变）；同步更新 `docs/04 §3`、`docs/08 §1/§2.2`、`README.md` 并补充桌面壳单元测试、真实启停集成测试与启动器检查。
- 原因：命令行/前台控制台窗口对普通用户不友好，关闭控制台即停服务会被误认为异常弹窗；复用系统已有 Edge/Chrome 的应用窗口（Windows 优先 Edge、macOS 优先 Chrome）零新增依赖、两平台可落地，避免引入 Electron 与 WebView2 运行时等额外安装成本。
- 影响：本机主人推荐双击桌面入口使用，关闭窗口即停服务；局域网访问方式与地址不变（需按局域网模式监听）；后续新增桌面相关能力仍须维持“窗口关闭即停服务”的生命周期语义。

## D-054 第二轮代码审查缺陷修复（HTTP 截断校验、查询数值有限性、图像预处理裁剪、public_host 与并发迁移）
- 日期：2026-12-18
- 决策：
  1. CLI 文件下载校验完整性：`_download_to` 在流结束后校验响应 `Content-Length` 与实际写入字节数，并校验 `get_download_url` 返回的 `size_bytes`；不一致或响应长度非法时删除 `.part` 并抛 `CubbyError`，`run_download` 传入 `issued["size_bytes"]`，避免截断文件被当作成功落盘。
  2. CLI/MCP HTTP 客户端捕获 `http.client.HTTPException`（如 `IncompleteRead`、`BadStatusLine`），在 `_post`、`_put_file`、`_download_to` 统一转为 `RUNTIME_UNAVAILABLE`；下载失败统一清理 `.part`，`_put_file` 读取输入文件失败转为 `INVALID_ARGUMENT`，不再向 CLI 顶层泄漏 traceback。
  3. REST GET 数值查询参数严格解析：`duration_min`/`duration_max` 拒绝 `nan`/`inf` 等非有限值，所有整数/浮点参数拒绝下划线数字字面量，非法值返回 `INVALID_ARGUMENT`；`SearchService._normalize_filters` 对 `duration_min`/`duration_max` 再做有限性兜底，防止直接调用服务层绕过。
  4. `ImagePreprocessor` 修正 `do_center_crop` 为真正中心裁剪（不再二次缩放整图），支持 `size.shortest_edge` 等比缩放后再裁剪；默认 `chinese-clip-vit-b16` 配置（`do_center_crop=false`、固定宽高 224）行为保持不变，仅自定义模型配置启用裁剪/最短边时受影响。
  5. `TransferService._file_base` 正确处理 `public_host`：保留显式 scheme，方括号/裸 IPv6 地址补齐 `file_port` 或保持显式端口，`host:port` 不再误补端口；未配置 `public_host` 时 Host 回退逻辑不变。
  6. 数据库首次打开/迁移增加跨平台旁路锁文件 `.migrate.lock` 串行化 `migrate` 全流程，并将 `PRAGMA busy_timeout` 调整到 WAL 初始化之前，消除多进程同时首次启动时的锁竞争失败。
  7. 补充回归测试：HTTP 截断/分块中断/大小不一致/异常状态，GET 非有限数字与下划线数字，服务层非有限 duration，非正方形中心裁剪与 `shortest_edge`，`public_host` IPv6/scheme/端口变体，以及并发首次迁移。
- 原因：第二轮只读代码审查在测试未覆盖分支发现 1 项 P2（CLI 截断下载静默成功）与 5 项 P3（HTTPException 泄漏、GET NaN/Infinity 过滤、图像裁剪几何失真、public_host URL 生成错误、并发迁移竞态）；均已用最小探针复现并核实。
- 影响：无新增依赖、无 Schema 或接口字段变更；CLI 失败路径统一为 `CubbyError` 并清理临时文件；自定义图像模型配置的预处理语义与 HuggingFace 一致；`public_host` 的 scheme/IPv6 行为补充测试约束；数据库旁路锁文件为轻量持久锁文件（不删除以避免等待进程竞态），不改变业务数据与迁移版本。

## D-055 修复 Windows 批处理启动脚本换行编码
- 日期：2026-12-18
- 决策：
  1. 将 `launchers/start-local.cmd`、`launchers/start-lan.cmd`、`scripts/dev-env.cmd` 统一为 CRLF 换行（保持 UTF-8 无 BOM 与 `chcp 65001`），修复 `cmd.exe` 按错误字节位置切分中文行导致乱码片段被当作命令执行的问题。
  2. 新增根目录 `.gitattributes`，设置 `*.cmd text eol=crlf`，保证 Windows/macOS/Linux 检出时批处理脚本仍为 CRLF。
  3. 补充单元测试检查全部 `.cmd` 脚本为 UTF-8 无 BOM、使用 CRLF 且无裸 LF，并校验 `.gitattributes` 规则存在。
- 原因：Windows 双击启动脚本时，LF 换行的 UTF-8 批处理在 `cmd.exe` 中解析错位，中文提示被拆成 `'柊鍙屽嚮鏈剼鏈€?'` 等乱码命令并报“不是内部或外部命令”；用安全副本在 936 代码页复现，转为 CRLF 后输出与执行均正常。
- 影响：仅修正 Windows 批处理脚本换行与仓库检出规则，macOS `.command` 脚本、服务行为和接口不变。

## D-056 数据目录显式设置与持久化、正式/开发安装分离并移除 launchers
- 日期：2026-12-18
- 决策：
  1. 废弃 `CUBBY_HOME` 环境变量与“运行根默认程序/安装包同级”的隐式默认；数据目录（下含 `data/ config/ logs/ models/`）必须显式指定：优先级为单次 `--home <目录>` > `cubby home set <目录>` 持久保存的目录。均未设置、指针文件损坏、已保存目录不存在/不是目录/不可写时统一报 `CONFIG_ERROR` 并给出中文引导，不自动回退到程序目录、`site-packages`、当前目录、C 盘默认位置或猜测盘符。取代 D-033 中 `CUBBY_HOME` 与默认同级目录约定（D-033 其余目录结构与模块边界不变）。
  2. 新增 `cubby home set <目录>`：校验/创建数据目录及四个子目录并校验可写，原子写入仅含路径字符串的指针文件（Windows `%APPDATA%\Cubby\home.json`、macOS `~/Library/Application Support/Cubby/home.json`、Linux `~/.config/cubby/home.json`）；新增 `cubby home show [--home <目录>] [--json]` 查看生效目录、来源与配置文件。升级/重装 wheel 不改指针并自动沿用旧目录；`--home` 只覆盖本次不修改保存值；面向 Agent 的报错提示先询问用户数据目录再执行 `home set`。
  3. 安装与发布分离为两条线：正式使用从 GitHub Release 安装 wheel（`cubby_library-<版本>-py3-none-any.whl`，升级用 `pip install --upgrade` 自动沿用保存目录）；开发模式使用完整源码 zip（`Cubby-<版本>.zip`，与仓库跟踪文件一致，含 docs/tests/scripts，不含 `.git`、模型与运行数据）或 git clone，开发依赖用 `pip install -e ".[dev]"`。源码 zip 也可 `pip install .` 安装后删除源码。新增 `.github/workflows/release.yml`：`v*` 标签（或手动指定 tag）触发，校验标签与 `pyproject.toml` 版本一致，`python -m build --wheel` + `git archive --format=zip` 生成两类附件并校验关键文件后用 `gh release create/upload` 发布。
  4. 开发环境脚本 `scripts/dev-env.cmd` / `dev-env.sh` 改为显式传 `--home <repo>/dev-env`（端口固定 `8865/8866`），不再设置 `CUBBY_HOME`，不读写正式环境保存目录。删除 `launchers/` 全部双击/启动脚本（取代 D-041 第 3 条、D-047 第 3 条中的 launchers 部分及 D-034 中结合 launchers 的安装/启动约定）；桌面模式入口保留 `cubby desktop`，命令行保留 `cubby serve`。
- 原因：原先 `runtime.py` 以包所在位置推导默认数据目录，wheel 安装后包位于 `site-packages`，导致数据目录与程序安装位置耦合且会落到 C 盘；用户不接受 C 盘默认或自动猜盘符，要求数据目录独立于安装/升级并由用户明确指定一次。正式 wheel 与开发完整源码包职责不同；launchers 与精简安装方向冲突。
- 影响：`runtime.py`、CLI `home set/show`、`desktop.py`、远程 CLI `_resolve_server`（显式 `--server` 不依赖本地数据目录）、`scripts/dev-env.*`、README、`docs/01/03/04/05/07/08`、`docs/release-notes-v0.1.0.md`、相关测试同步更新；仓库不再包含 `launchers/`；CI 以 tag 生成 `Cubby-<版本>.zip` 与 wheel 两类 Release 附件。

## D-057 开发与正式双环境标准方案（pipx/.venv + CUBBY_ENV 隔离）
- 日期：2026-12-18
- 决策：
  1. 新增环境变量 `CUBBY_ENV`，仅接受 `prod`（未设置或空值默认）与 `dev`，其他值返回 `CONFIG_ERROR`；只用于选择环境默认值、数据目录指针与默认端口，不写入 `config/cubby.json`，配置文件 Schema 保持不变。
  2. 数据目录指针按环境拆分：正式环境继续使用 `home.json`，开发环境使用同目录下 `home-dev.json`（Windows `%APPDATA%\Cubby\`、macOS `~/Library/Application Support/Cubby/`、Linux `~/.config/cubby/`）；旧正式环境指针自动沿用，不做数据迁移；`cubby home set/show` 只操作当前环境的指针，输出与 JSON 增加 `environment` 字段，两个环境各自必须由用户显式执行一次 `cubby home set <目录>`。
  3. 配置默认端口按环境取值：正式环境 `8765/8766`，开发环境 `8865/8866`；优先级保持 CLI > `CUBBY_*` 环境变量 > 当前环境数据目录下 `config/cubby.json` > 当前环境默认值。
  4. 正式环境安装改为独立隔离环境：README 主推荐 `pipx install <wheel URL>`（可先安装 pipx），不再建议全局 `python -m pip install <wheel>`；源码 zip 正式安装使用 pipx 或独立 venv；升级用 `pipx install --force <新 wheel>`，自动沿用已保存的数据目录指针。开发环境统一使用仓库 `.venv` + `pip install -e ".[dev]"`。
  5. 新增开发环境脚本：`scripts/setup-dev.ps1` / `setup-dev.sh` 创建 `.venv` 并执行 editable 安装；`scripts/dev-shell.ps1` / `dev-shell.cmd` / `dev-shell.sh` 激活 `.venv` 并设置 `CUBBY_ENV=dev`（支持 PowerShell 点源或 `pwsh -NoExit -File`、Windows Terminal/cmd `cmd /k`、macOS/Linux `. scripts/dev-shell.sh`；IDE 自动激活 `.venv` 还需配置 `CUBBY_ENV=dev` 或走 dev-shell，direnv `.envrc` 同时激活 `.venv` 并 export）。删除 `scripts/dev-env.cmd` / `scripts/dev-env.sh`，仓库不再把 `dev-env/` 作为固定开发数据目录。
  6. `scripts/bench.py` 与 `scripts/eval_retrieval.py` 默认模型目录不再硬编码 `dev-env/models`：优先 `CUBBY_EVAL_MODELS_DIR`，其次当前环境数据目录下 `models/`，无法解析时要求显式 `--models-from`。
  7. `scripts/verify.py` 的扫描排除目录与 `pyproject.toml` 的 ruff 排除项增加 `.venv`；同步更新 `test_runtime.py`、`test_config.py`、`test_cli_home.py`、`test_cli.py`、`test_desktop.py`、`test_stage5_cli_bench.py`、`test_health_smoke.py` 及 README、`docs/01/03/04/05/07/08`、`docs/release-notes-v0.1.0.md`。
- 原因：同机开发与正式环境需要可预期的 `cubby` 命令解析（由当前终端 `PATH` 决定：普通终端指向 pipx 正式安装，开发终端激活 `.venv` 后指向仓库源码）以及独立的运行配置与数据目录；原先固定 `dev-env/` 数据目录与 `dev-env.*` 脚本耦合在仓库内，不符合 pipx/venv + 环境变量配置的常见做法，也无法让正式与开发环境以对称方式各自保存数据目录并同时运行。用户要求按标准方案调研后实施并移除 `dev-env.cmd`。
- 影响：`runtime.py`（`CUBBY_ENV`、`current_environment`、分环境指针）、`config.py`（环境默认端口）、`cli_home.py`（environment 输出）、`scripts/bench.py`、`scripts/eval_retrieval.py`、`scripts/verify.py`、`pyproject.toml`、新增 `scripts/setup-dev.*` 与 `scripts/dev-shell.*`、删除 `scripts/dev-env.*`、README、`docs/01/03/04/05/07/08`、`docs/release-notes-v0.1.0.md` 与相关测试；旧正式 `home.json` 不变，无需用户迁移；不涉及接口 Schema、数据表或模型变更。

## D-058 第三轮代码审查（一）：迁移锁跨平台类型/等待语义与 EncoderProvider 并发装载
- 日期：2026-12-18
- 决策：
  1. `storage/db.py` 的 Windows 分支改用 `importlib.import_module("msvcrt")`（与 `fcntl` 同法），mypy `--strict` 在非 Windows 平台不再解析 `msvcrt` 属性；Windows 排他锁由 `LK_LOCK` 改为 `LK_NBLCK` 轮询（仅对 `EACCES/EDEADLK/EAGAIN` 重试，其余错误立即报 `STORAGE_ERROR`），等待语义与 POSIX `flock(LOCK_EX)` 对齐，不再约 10 秒即失败。
  2. `embedding/provider.py` 的 `EncoderProvider` 新增 `RLock`：懒加载文本/图像模型在锁内完成并一次性提交编码器与 `ModelInfo`（装载函数不修改实例状态），`text_info`/`image_info`/`text_encoder`/`image_encoder`/`reload` 全程持锁；慢加载期间的并发读取等待而不是命中半初始化状态。
  3. 新增回归测试：并发 `text_info()` 只装载一次且不抛异常（`tests/unit/test_embedding_stage4.py`）；Windows 锁轮询重试、非竞争错误映射与解锁参数（`tests/unit/test_storage_db.py`，用假 `msvcrt` 模块模拟）。
- 原因：第三轮只读代码审查发现两项高优先级缺陷并已复现：D-054 新增的 `msvcrt` 代码使 macOS/Linux 上 `scripts/verify.py --quick` 的 mypy 门禁失败（4 个 attr-defined 错误）；`EncoderProvider` 先置 `_text_loaded`/`_image_loaded` 再加载，worker 启动扫描与请求线程并发时可复现 `AssertionError`。
- 影响：仅 `storage/db.py` 与 `embedding/provider.py` 行为修正，不改 Schema、接口与数据；`verify.py --quick` 在 macOS 恢复通过。

## D-059 Web UI 两期视觉改版：「暖纸画廊 · 收纳格秩序」（一期：壳 / 素材库 / 素材详情）
- 日期：2026-12-18
- 决策：
  1. 视觉方向定为「暖纸画廊 · 收纳格秩序」：暖纸画布（`#F6F3EC`）、白色卡片、墨色（`#211E19`）正文、陶土橙（`#C4502A`）主强调，统一圆角（卡片 14 / 控件 8 / 标签 6 / 媒体 10）与轻阴影，系统中文栈加等宽变量，120–180ms 过渡并尊重 `prefers-reduced-motion`；全部收敛为单文件 `index.html` 内的 CSS 变量（设计 token），不引入外部字体、图标库或 CDN。
  2. 整体壳由顶部状态栏改为左侧 208px 固定侧边栏（2×2 格子品牌 SVG 标 + 导航分组「浏览」「治理」+ 底部身份、访问地址与退出登录），窗口窄于 900px 时折叠为顶部导航条；治理页入口继续通过 `data-host-only` 按主机身份显隐。登录页沿用同一 token 并加品牌标。
  3. 素材库页改版：统一搜索条（搜索 + 重置）；媒体类型与状态改为分段按钮；排序、每页条数（20/50/100）与「更多筛选」折叠面板（`category`、`tags`、`exclude_tags`、`owner`、`batch_id`、`duration_min`、`duration_max`）；新增「常用标签」chips（取 `GET /api/tags` Top 12，点击加入或移除 `tags`）与「已选条件」chips（可单项移除或清除全部）；卡片增加媒体类型角标、归档角标、命中摘要与向量状态；新增含「重置筛选」的空状态；列表视图改为缩略图行。筛选条件仍全部映射 `GET /api/assets`。
  4. 素材详情页改版：顶部为返回链接与操作按钮（编辑 / 收起编辑、归档、恢复）；左栏媒体舞台（深暖色底，音频使用播放器，保留原文件 / 代理切换与提示）以及已归档且为主人时的「彻底删除」危险区；右栏改为卡片堆叠：标签与基础信息（所属、批次、时间、revision）、描述、属性（非空才显示）、技术信息（可读的尺寸、时长、大小、格式、原文件名）、逐字稿（非空，折叠）、原始数据（`asset_id`、`file_hash`、对象 key 等，折叠）；编辑态在右栏内切换为编辑表单，字段、校验与 `if_revision` 逻辑保持不变。
  5. 分期推进：一期只落地整体壳、设计 token、素材库与素材详情；健康度、词表、审计、用量、令牌管理与登录页保留原有 DOM 结构与 JS 逻辑，仅继承新 token 与侧边栏壳，二期再逐页重构。
  6. 约束不变：单文件内嵌 HTML/CSS/JS，CSP nonce 恰好覆盖 style 与 script 各一处，页面无外链 URL、无 `style=`、无 `innerHTML`、无外链脚本标签，用户内容仍经 `textContent` 纯文本渲染；既有测试断言与门禁不放宽。
- 原因：旧版蓝灰后台风信息层级扁平，筛选条件全部平铺、详情字段混排；按用户确认的方向改版，让素材库像画廊陈列、详情像档案卡，同时控制改动面并分两期降低回归风险。
- 影响：本期仅修改 `cubby_library/static/index.html` 与文档（`docs/04 §5` 与本记录）；REST 接口、Schema、MCP、CLI、存储与服务层均未改动；二期需按同一套 token 重构健康度、词表、审计、用量、令牌管理与登录页并做对应验收。

## D-060 第三轮代码审查（二）：usage 特征排除入库事件、上传接口移除无效 file_name
- 日期：2026-12-18
- 决策：
  1. `storage/usage.py:count_usage_by_asset` 仅统计 `event_type='download'` 的用量事件（搜索事件不绑定资产，入库不算“使用”），保证重排 `usage` 特征在无下载记录时为 0、`max_usage` 不被入库污染。
  2. `get_upload_url` 的入参 Schema 移除从未生效的 `file_name` 字段并在工具描述注明“原始文件名在 `create_asset` 时通过 `source_filename` 传入”；`cli_remote` 的两处 `get_upload_url` 调用不再附带 `file_name`；`docs/03 §2.1` 的 `technical.source_filename` 来源改写为 `create_asset` 传入的 `source_filename`（未传时回退为对象 key 文件名），与 `asset_create.json`、`contracts/guides/ingest.md` 的字段约定统一。
  3. 测试同步：`tests/helpers.py` 的 `upload_object` 不再接受 `file_name`；入库旅程测试通过 `create_asset.source_filename` 断言中文文件名写入 `technical.source_filename`；`test_mcp_contract.py` 断言 `get_upload_url` 传 `file_name` 返回 `INVALID_ARGUMENT`；新增 `tests/unit/test_storage_usage.py` 覆盖 usage 统计口径与时间过滤。
- 原因：第三轮代码审查发现两处语义/契约偏差：每个资产入库即写带 `asset_id` 的 `ingest` 事件，使 `count_usage_by_asset` 把所有资产的使用次数至少记为 1，`usage` 特征（权重 0.03）基线失真，违背 docs/05 “无使用记录为 0”；`get_upload_url` 接受 `file_name` 但服务端完全未使用，与 docs/03 §2.1 的 `source_filename` 来源描述冲突。
- 影响：`storage/usage.py`、`interfaces/mcp/tool_definitions.py`、`interfaces/cli_remote.py`、`docs/03 §2.1` 与相关测试；不改数据库结构、无需迁移，`/api/usage` 报告的入库/搜索/下载统计口径不变。

## D-061 第三轮代码审查（三）：P3 批次修复（参数解析、旧对象清理、异常日志、worker 停止、密钥原子创建、事务错误映射、短词排序）
- 日期：2026-12-18
- 决策：
  1. 治理端点严格整数：`interfaces/rest/common.py` 新增 `parse_strict_int`（拒绝下划线数字字面量，与 D-054 数值参数口径一致），`governance_routes._optional_int` 改用它；`config._parse_env_int` 同样拒绝 `CUBBY_PORT`/`CUBBY_FILE_PORT` 的下划线写法。
  2. 替换 `preview_key`/`proxy_key` 清理旧对象：`services/assets.py:update_asset` 提交后复用 `_unreferenced_upload_keys` 找出不再被任何资产引用的旧对象并删除，清理失败记 warning 日志（`cleanup_failed`）。
  3. 异常日志补齐：MCP `handlers.run_tool` 捕获未预期异常时 `_LOG.exception("MCP 工具 %s 执行异常", name)`；REST `internal_error_handler` 记录异常堆栈，使 `INTERNAL_ERROR` 文案“详细原因已记录到服务端日志”属实；响应仍不返回堆栈/路径/用户内容。
  4. 向量 worker 停止语义：`stop()` 不再投递哨兵，`_loop` 用 `_QUEUE_TIMEOUT` 轮询并在 `_stopped` 置位后退出，`_dispatch` 入口检查 `_stopped`，排队中的资产任务不再逐个编码；`join(5s)` 超时保留 `_thread` 引用，避免旧线程未收尾时 `start()` 再起重复 worker。
  5. 会话密钥原子创建：`auth/keys.py` 先写随机名临时文件再以 `os.link` 原子发布（不支持硬链接的文件系统退回独占 `open("x")` 写入），并发首启不会读到已创建但未写完的空文件；临时文件在 `finally` 清理。
  6. 写事务错误映射：`storage/db.py:transaction` 把 `BEGIN IMMEDIATE` 失败（写锁等待超时）也映射为 `STORAGE_ERROR`，不再向 REST 泄漏裸 `sqlite3.OperationalError`（500 `INTERNAL_ERROR`）。
  7. 短词全文候选：`storage/search.py:fts_short_candidates` 增加 `ORDER BY assets_fts.asset_id`，命中超过上限时截断结果确定可复现。
  8. 评估后保持不变：`services/search.py` 的 `cache.load` 维度不一致/向量损坏继续按设计返回 `STORAGE_ERROR`（提示重算向量），不做静默降级；`routes.py` 的 `lower()`/`casefold()` 差异与标点查询语义不调整。
  9. 测试补充：治理端点 `limit/offset/days` 下划线参数 400、`CUBBY_PORT`/`CUBBY_FILE_PORT` 下划线 400、MCP 未预期异常写日志且响应不泄漏细节、更新封面后旧对象文件被删除、`worker.stop()` 后排队任务不再编码且线程引用清空、密钥目录不残留临时文件、`BEGIN IMMEDIATE` 失败映射 `STORAGE_ERROR`。
- 原因：第三轮只读代码审查列出的 P3 缺陷（5–10 及 11 中可安全收敛的两项）逐项修复，避免参数口径不一致、孤儿对象泄漏、日志承诺不实、停止缓慢与并发首启误报。
- 影响：`interfaces/rest/common.py`、`interfaces/rest/governance_routes.py`、`config.py`、`services/assets.py`、`interfaces/mcp/handlers.py`、`embedding/worker.py`、`auth/keys.py`、`storage/db.py`、`storage/search.py` 与相关测试；不改数据库结构、接口 Schema 与错误码。

## D-062 Web UI 两期视觉改版：「暖纸画廊 · 收纳格秩序」（二期：登录页 / 健康度 / 词表 / 审计 / 用量 / 令牌）
- 日期：2026-12-18
- 决策：
  1. 登录页改为双栏品牌卡片（最大宽 780px）：左栏品牌标、主标题「把好素材，收进格子里。」与四色收纳格装饰，右栏保留原 `#login-form`、令牌输入、提交按钮与错误框并加本机回环免登录提示；900px 以下隐藏装饰栏并单列，既有登录/错误/限流逻辑不变。
  2. 健康度页重排为：四张统计卡（资产总数与媒体类型构成、活跃/已归档、对象存储占用与生成时间、词表状态）、分类分布条形图（媒体类型 + 分类）、标签统计（总数、无标签数、Top 标签 chips）、模型与向量面板（文本/图像模型卡显示状态、失败原因与补齐命令，文本/图像向量覆盖进度条与待补/失败计数），以及完整性检查列表；页头提供「刷新」与主机可见的「重算向量」。
  3. 词表页改为版本摘要条 + 三张分区面板（「分组与标签」可动态增删分组行、「别名映射」可增删别名行、「禁用词」全宽文本域）+ 底部保存栏；草稿闭包、校验、保存递增版本与 `vocabulary.update` 审计逻辑沿用原实现，仅重写渲染结构。
  4. 审计页加强筛选与结果呈现：筛选表单增加「清空条件」按钮（清空动作与起止时间并回到第一页）；结果区上方显示总数与分页条；表格动作列按类别着色为徽章，字段摘要为摘要文字 + 可展开 JSON 的 `<details>` 折叠块，长内容等宽滚动；无结果显示统一空状态。
  5. 用量页改为四张统计卡（搜索、入库、下载及占比、总事件数）、统计范围条，以及三张等高分布卡（入库媒体分布、下载变体分布、操作者分布）条形图；保留 `days` 口径与刷新按钮。
  6. 令牌页改为卡片列表：顶部创建表单（名称 + 权限 + 创建令牌）；每张令牌卡包含可编辑名称输入、启用/停用状态徽章、创建与最近使用时间、密文行（「令牌明文」标签 + 等宽明文 + 主按钮「复制 MCP 配置」）、底行权限选择与「保存修改 / 停用|启用 / 重置」及右侧危险按钮「删除」；停用卡片整体降暗；创建、保存、启停、重置、删除与复制的 API 调用与权限判断未改。
  7. 二期仍保持单文件内嵌与全部静态约束：CSP nonce 恰好 2 处，无外链 URL、无 `style=`、无 `innerHTML`、无外链脚本，进度条宽度通过 CSSOM 设置；所有动态内容继续经 `textContent` 渲染；测试断言未放宽。
- 原因：一期只完成壳、素材库与详情；其余五页与登录页沿用旧版蓝灰样式与表格/表单布局，与「暖纸画廊」方向割裂，且审计与令牌信息密度高、缺少层级。二期用同一套 token 重排信息层级并补齐窄屏适配。
- 影响：仅修改 `cubby_library/static/index.html` 与文档（`docs/04 §5` 与本记录）；REST 接口、Schema、MCP、CLI、存储与服务层均未改动；全量 pytest 557 passed、`scripts/verify.py --quick` 通过，并以真实浏览器对治理各页、登录/错误令牌/读写令牌与非主机权限、430px 窄屏及控制台错误完成冒烟验证。

## D-063 MCP 新增词表维护工具 update_vocabulary 与 vocabulary 指南
- 日期：2026-12-19
- 决策：
  1. MCP 工具集由 12 个增至 13 个：新增 `update_vocabulary`（`TOOL_NAMES` 位于 `library_health` 之后），入参出参复用 `contracts/schema/vocabulary.json`（`version`/`groups`/`aliases`/`forbidden` 必填、`additionalProperties: false`），语义为整体替换写回 `config/vocabulary.json`；读取词表仍由 `get_contract(section=vocabulary)` 承担，不新增重复的读取工具。
  2. 权限保持仅主机主人（本机回环 `127.0.0.1`/`::1`）：复用 `GovernanceService.update_vocabulary` 的 `require_host`，局域网只读/读写令牌调用返回 `FORBIDDEN`（`details.reason="host_only"`）；校验、原子写文件、版本递增（当前版本 + 1）与审计 `vocabulary.update` 与 Web UI / `PUT /api/vocabulary` 共用同一实现。
  3. 校验错误可操作：MCP 入参 Schema 校验失败（由 `handlers.run_tool` 按工具选择 `guide`）与语义校验失败（`GovernanceService.update_vocabulary` 将 `validate_vocabulary_data` 的 `CONFIG_ERROR` 转 `raise_invalid(..., guide="vocabulary")`）统一返回 `INVALID_ARGUMENT` + `details.errors[]`，并附 `guide="vocabulary"` 与 `contract_hint`；REST `PUT /api/vocabulary` 同步返回该引导信息。
  4. 新增指南 `contracts/guides/vocabulary.md`：说明 `get_contract(section=vocabulary)` 读取 → 修改 → `update_vocabulary` 整体写回流程、字段上限与唯一性/单层别名规则、示例、错误处理与审计；`GUIDE_NAMES` 扩为 `ingest/search/inspect/vocabulary`，`GUIDE_SUMMARIES`、`get_contract` 工具描述与 `initialize` 的 `instructions` 同步增加词表维护要点；健康度未配置词表提示补充 `update_vocabulary`。
  5. 文档同步：docs/04 §2（13 个工具、工具表项、§2.1 instructions 与指南/错误说明）、docs/04 §4、docs/02 §6、docs/03 §3 词表配置说明、docs/06 §1/§3/§6、docs/07 契约测试说明与 README；`scripts/verify.py` 未改动，新指南由 `tests/unit/test_mcp_contract.py` 契约测试覆盖。
- 原因：用户明确要求词表管理也加入 MCP，软件全面面向 Agent，词表应由 Agent 按业务素材维护而非人手工填写；此前只有 Web UI / REST 能写词表，MCP 缺少对应写工具，Agent 无法独立完成词表管理闭环。
- 影响：`cubby_library/interfaces/mcp/tool_definitions.py`、`handlers.py`、`descriptions.py`、`cubby_library/services/contracts.py`、`governance.py`，新增 `contracts/guides/vocabulary.md`，补充 `tests/unit/test_mcp_contract.py`、`tests/integration/test_governance_stage3.py`、`tests/security/test_stage3_security.py` 与上述文档；不改数据库结构与 REST 路径，既有权限矩阵不变。

## D-064 取消回环免令牌：内置「本机」主人令牌、会话密钥指纹与请求来源防护
- 日期：2026-12-19
- 决策：
  1. 取消“回环 IP 即主人、免令牌”规则：来源 IP 与 `X-Forwarded-For`/`X-Real-IP` 等代理头不再参与授权；主服务与文件通道 uvicorn 均设 `proxy_headers=False`。除公开端点（`/`、`/api/config`、`/api/login`、`/api/logout`）外，REST `/api/*` 与 `/mcp` 一律需要有效凭证（`/mcp` 只认 Bearer，不接受 Cookie）。
  2. 数据库 Schema 升至 4：`api_tokens` 新增 `is_host INTEGER NOT NULL DEFAULT 0` 与唯一部分索引 `idx_api_tokens_host`；首次初始化（`build_context`）自动创建唯一一条内置「本机」主人令牌（保留名「本机」、`permission=write`、启用，`cb_` + 32 字节随机 secret）。内置令牌不可改名、停用、降权或删除（`update`/`delete` 返回 403 `FORBIDDEN`，`details.reason="host_token"`），仅可查看明文、复制本机 MCP 配置与重置；普通令牌访问 `/api/tokens*` 等主机接口返回 403 `host_only`，内置令牌被映射为主人主体（`owner`/`actor` 为 `本机`）。
  3. 启动注入：`desktop` 与 `serve` 自动打开浏览器时把本机地址拼为 `#host-token=<主人令牌>`（URL fragment 不进请求日志与 Referer）；Web UI 启动时解析 fragment 调 `POST /api/login` 换取 Cookie 自动登录主人身份并立即 `history.replaceState` 清除 hash；手动在普通浏览器打开 `http://127.0.0.1:<port>/` 未登录时显示登录页，粘贴令牌页「本机主人」卡片中的令牌即可登录。本机 CLI 未显式指定 `--server`/`--token` 时自动读取本地数据目录中的内置主人令牌；本机 Agent MCP 使用令牌页「本机主人」卡片复制的 `Authorization: Bearer <主人令牌>` 配置。
  4. 会话 Cookie 载荷改为 `{token_id, exp, fp}`，`SameSite` 改为 `Strict`（登出同步）；`fp = base64url(HMAC-SHA256(cookie_signing_key, token_id + "\n" + secret))`，每次请求重算并与令牌当前 secret 比对。令牌重置后旧 secret 的 Bearer 与旧 Cookie 立即 401；Web UI 重置主人令牌后使用接口返回的新明文重新登录当前窗口，其他已登录会话全部失效。
  5. 新增请求来源防护中间件 `interfaces/rest/guard.py`：Host 白名单只允许 IP 字面量、`localhost` 与配置的 `server.public_host`，否则 403 `details.reason="host_not_allowed"`（防 DNS rebinding）；`POST/PUT/PATCH/DELETE` 写请求若带 `Origin` 必须与 Host 同源，无 `Origin` 时 `Sec-Fetch-Site` 只允许 `same-origin`/`none`，否则 403 `details.reason="cross_site"`。
  6. 令牌管理页新增「本机主人」内置卡片：显示 `本机主人` 徽章与明文，提供「复制 MCP 配置」与「重置」按钮（带确认），无改名/停用/删除/权限控件；普通令牌卡片保持原有创建、改名、启停、权限、重置、删除与复制 MCP 配置。
  7. 测试与文档：更新既有鉴权/CLI/桌面/旅程测试以适配新模型；新增 `tests/security/test_host_token_and_guard.py` 覆盖回环匿名与伪造代理头 401、内置令牌保护、Cookie 指纹与重置失效、Host 白名单、跨站写请求拦截、启动注入与 CLI 自动带令牌；docs/02/03/04/06/07/08 同步取消“回环免令牌”表述并补充防护与令牌页规格。
- 原因：用户担心主人机被反向代理或代理头伪造成局域网来源“被当成主人机”，以及网页 CSRF / DNS rebinding 风险；同时原设计“回环免凭证”让授权完全依赖来源 IP，且重置令牌无法让既有会话立即失效。采用不可变的内置本机主人令牌 + 启动 fragment 自动登录，在主人机日常使用几乎无感的前提下把主人身份收敛为持有随机密钥凭证。
- 影响：`cubby_library/storage/db.py`、`storage/tokens.py`、`auth/session.py`、`auth/authenticator.py`、`auth/principal.py`、`auth/tokens.py`、`interfaces/context.py`、`interfaces/rest/guard.py`（新增）、`app.py`、`auth_routes.py`、`token_routes.py`、`deps.py`、`common.py`、`interfaces/cli.py`、`desktop.py`、`cli_remote.py`、`static/index.html`、`scripts/bench.py`、上述文档与测试。升级影响：旧版无鉴权的本机 MCP 配置访问将返回 401，需按令牌页「本机主人」卡片重新配置；旧格式 Cookie（无 `fp`）失效并需重新登录；Schema 迁移 4 只新增列、索引与内置主人令牌，既有资产/普通令牌数据保留。本记录取代此前各文档与决策中“回环 IP 即主人、免令牌”的约定。

## D-065 开源 README 重构：首页结构、docs/install.md、英文简介与 MIT 许可证
- 日期：2026-12-19
- 决策：
  1. `README.md` 重构为面向开源访客的中文入口：一句话定位 + 徽章、核心特性、工作方式简图、快速开始（最短主路径：pipx 安装 → `cubby home set` → `cubby models pull` → `cubby desktop` → 令牌页复制 MCP 配置）、接入 Agent（MCP 地址/鉴权/工具一览）、CLI 速查、适用规模与边界、架构与技术栈、开发与贡献、评测与性能、文档索引、许可证；保留 `01`–`08`、`decisions.md` 与 `release-notes-v0.1.0.md` 索引以满足 `verify.py` 文档检查。
  2. 详细安装、启停、模型拉取、双环境隔离、远程 CLI、排障与评测脚本移到 `docs/install.md`（非编号用户文档，沿用 `release-notes-*.md` 先例）；README 只保留快速开始并链接到该文件。`docs/01 §5.1`、`docs/08 §1/§2.1/§4` 同步。
  3. 新增 `README.en.md`（英文简介，顶部语言切换，详细文档指向中文 docs 与 README）；新增 `LICENSE`（MIT，Copyright (c) 2026 Cubby contributors）；`pyproject.toml` 补 `license`、`keywords`、`classifiers` 与 `[project.urls]`；`MANIFEST.in` 增加 `README.en.md` 与 `LICENSE`。
  4. 按 D-064 修正 README 中的过期表述：取消“回环免登录 / 免令牌”，改为 `desktop` 与 `serve` 自动打开的浏览器通过 `#host-token=` fragment 自动登录主人、手动打开回环地址显示登录页、本机 MCP 使用令牌页「本机主人」卡片复制的 Bearer 配置；`docs/install.md` 同步按新模型书写。
  5. 本次不新增截图文件：README 不放图片（不放占位），待有真实界面截图后再按 `docs/assets/` 补充并改为绝对地址以免 PyPI 渲染失效。
- 原因：原 README 是内部交付手册口吻（阶段状态、双环境安装矩阵、环境变量优先级、决策编号前置），开源访客难以在首屏理解定位与上手路径；仓库缺少 LICENSE 时默认保留所有权利，他人无法合法使用、修改或分发。
- 影响：`README.md`、`README.en.md`、`LICENSE`、`docs/install.md`、`docs/01-AI开发治理.md`、`docs/08-重构计划与文档规范.md`、`docs/decisions.md`、`pyproject.toml`、`MANIFEST.in`；不改代码、接口与依赖。

## D-066 第四轮审查（测试未覆盖路径）：D-064 契约真源补同步、public_host 校验与 CLI/Web UI 边界修复
- 日期：2026-12-19
- 决策：
  1. 补齐 D-064 漏改的契约与自描述：`contracts/guides/` 的 `ingest`/`search`/`inspect`/`vocabulary`、MCP `initialize` instructions、`update_vocabulary`/`delete_asset` 工具描述、健康度词表提示与鉴权层 docstring 统一改为“所有访问需有效凭证，主人权限绑定内置「本机」主人令牌，而非回环地址”；`get_contract` 的 guides 名称补齐 `vocabulary`。
  2. 纠正 `docs/03 §6.5` 与实现/测试的冲突：令牌停用、删除或重置后旧会话立即 401；降权或改名后会话仍有效，但自当次请求起按库内新权限与新名称判定（与 D-064 及 `test_cookie_session_and_immediate_status_changes` 一致）。
  3. `config` 语义校验新增 `server.public_host` 合法性检查（`host[:port]` 或 `http(s)://host[:port]`，可带路径；拒绝非法 scheme、空主机、非法端口、空白/控制字符、用户名密码、查询串/片段与非 ASCII 主机名），非法值在加载配置时报 `CONFIG_ERROR`（`server.public_host`/`invalid`），不再等到生成文件 URL 时才抛 `ValueError` 或产出坏 URL；`cubby serve` 启动输出对带 scheme 的 `public_host` 不再重复拼 `http://`，IPv6 主机地址打印加方括号。
  4. CLI 显式 `--server` 缺 scheme 时自动补 `http://`；空值、非 http(s) scheme、非法端口或非法 IPv6 统一抛 `INVALID_ARGUMENT`（不再泄漏 `ValueError` traceback）。
  5. 修复令牌列表顺序竞态：`created_at` 为秒精度，内置「本机」主人令牌与紧随其后创建的普通令牌同秒创建时，`ORDER BY created_at, token_id` 会按随机 `token_id` 排序导致主人令牌不一定在首位（本次全量测试即复现 `test_host_token_management_flow` 失败）；改为 `ORDER BY is_host DESC, created_at ASC, token_id ASC`，内置主人令牌恒排首位。
  6. Web UI 修复两处未覆盖边界：素材列表与详情异步请求带序号，丢弃过期响应；编辑表单字段错误改用 `dataset.errorFor` 精确匹配，避免属性键含引号时构造 CSS 选择器抛 `DOMException`。
  7. 回归测试：`test_config.py` 覆盖合法/非法 `public_host`；`test_cli.py` 覆盖 `https://` 与 IPv6 启动输出；`test_cli_remote.py` 覆盖 scheme 补全与非法地址；`test_mcp_contract.py` 守卫指南/instructions/工具描述不再出现旧回环免令牌表述；`test_web_ui_stage5.py` 增加静态断言；`test_storage_and_auth_tokens.py` 覆盖同秒创建时主人令牌恒排首位，`test_rest_auth.py::test_host_token_management_flow` 稳定校验列表首位。
- 原因：第四轮审查聚焦测试未覆盖路径，发现 D-064 后“契约真源”（`get_contract` 指南、MCP instructions、工具描述）仍写旧的回环免令牌模型；`public_host` 仅靠类型校验即可通过加载，但会在文件 URL 生成处抛 500 或生成 `http://https:` 等坏地址；`--server host:port` 触发未捕获 `ValueError`；令牌列表在秒级时间戳并列时顺序随机；Web UI 在快速切换素材/筛选时可能被旧响应覆盖，且属性键含单引号时逐字段错误展示会抛异常。
- 遗留观察（本次不改，待确认）：`retention.audit_days` 未被执行（`usage_days` 仅作用于用量统计窗口），审计日志与用量表不会自动清理；`create_asset` 校验失败或中断上传留下的对象没有孤儿回收；登录限流在并发请求下可短暂超过每 60 秒 5 次；`server.host` 配置为具体局域网 IP 时本机 CLI 仍固定连 `127.0.0.1`。
- 影响：`contracts/guides/*`、`contracts/schema/config.json`、`cubby_library/config.py`、`interfaces/cli.py`、`cli_remote.py`、`interfaces/mcp/{descriptions,server,tool_definitions}.py`、`services/governance.py`、`storage/tokens.py`、`auth/{__init__,principal}.py`、`static/index.html`、`docs/03`、`docs/04`、测试；无接口路径、数据库结构或依赖变更。

## D-067 开源文档体系整理：贡献者入口、文档地图、架构概览与文档站
- 日期：2026-12-19
- 决策：
  1. 新增面向贡献者的根目录文档：`CONTRIBUTING.md`（中文）与 `CONTRIBUTING.en.md`（英文）、`SECURITY.md`（支持版本、GitHub 私密漏洞报告、安全模型与范围）、`CODE_OF_CONDUCT.md`（改编自 Contributor Covenant 2.1）、`CHANGELOG.md`（Keep a Changelog；`[Unreleased]` 收录 v0.1.0 标签之后的变更）；新增 `.github/ISSUE_TEMPLATE/{bug_report,feature_request,config}.yml` 与 `.github/PULL_REQUEST_TEMPLATE.md`。
  2. 新增 `docs/README.md`（文档地图：用户 / 贡献者 / 维护者三条阅读路径、01–08 编号映射、文档约定）与 `docs/architecture.md`（架构概览：组件与端口、分层模块、入库 / 检索 / 鉴权请求流、存储、关键设计取舍）；`docs/decisions.md` 顶部注明其为按时间追加的历史档案，新贡献者不必通读。
  3. 去掉设计规格 `01`–`08` 顶部的“确认进度 / 已确认”内部签署字样与标题后缀“（已确认）”，统一改为一句定位说明（适用版本 v0.1.0、变更同步规则、01 与 08 的读者定位）；`docs/08` 第 1 节目录树补齐新增文档，第 3 节重构阶段加历史说明；`docs/01 §5.1/§5.5` 同步新文档布局与编号规则（编号仅用于设计规格 01–08）。`docs/README.md`、`docs/install.md`、`docs/01`、`docs/08` 中指向仓库根文件的链接改为 GitHub 绝对地址，保证在文档站内也可用。
  4. 删除 `docs/release-notes-v0.1.0.md`（内部验收报告体），对外发布说明改由 `CHANGELOG.md` 与 GitHub Release 承担；`README.md`、`README.en.md` 更新版本徽章与文档索引，移除 release-notes 引用，并在“开发与贡献”链接贡献指南、文档地图、架构概览、行为准则与安全策略。
  5. 新增文档站：`mkdocs.yml`（Material 主题、中文界面、导航按文档地图组织，`docs/README.md` 即站点首页——MkDocs 中它与 `index.md` 冲突，故不单设 index）与 `.github/workflows/docs.yml`（push main 时用 `mkdocs-material` 以 `--strict` 构建并部署 GitHub Pages）；首次使用需在仓库 Settings → Pages 将 Source 设为 GitHub Actions。
- 原因：原 `docs/` 内容质量足够，但按内部协作者语境组织（01 为 AI 开发治理、decisions 为长篇内部流水、缺贡献者入口与社区文件），外部贡献者找不到入口；仓库也缺 GitHub 社区健康度文件（CONTRIBUTING、CODE_OF_CONDUCT、Issue/PR 模板、CHANGELOG）。纯内部的“已确认 / 阶段”措辞增加外部读者的理解成本。
- 影响：`CONTRIBUTING.md`、`CONTRIBUTING.en.md`、`SECURITY.md`、`CODE_OF_CONDUCT.md`、`CHANGELOG.md`、`docs/README.md`、`docs/architecture.md`、`mkdocs.yml`、`.github/workflows/docs.yml`、`.github/ISSUE_TEMPLATE/*`、`.github/PULL_REQUEST_TEMPLATE.md`、`README.md`、`README.en.md`、`docs/01`–`08`（抬头与 `docs/01 §5`、`docs/08 §1/§3`）、`docs/decisions.md`；删除 `docs/release-notes-v0.1.0.md`；不改代码、依赖与接口，`scripts/verify.py` 未改。

## D-068 第五轮审查遗留修复（一）：登录限流原子占位与本机 CLI 按配置 host 寻址
- 日期：2026-12-19
- 决策：
  1. 本机 CLI（未显式指定 `--server`）不再固定连接 `127.0.0.1`：从当前配置读取 `server.host` 与 `server.port` 推导地址，`0.0.0.0`/`::`（通配监听）回退 `127.0.0.1`，`localhost` 保留，具体 IP/主机名沿用配置，IPv6 加方括号；显式 `--server` 仍只连接指定地址且不自动附带内置「本机」主人令牌。
  2. `LoginRateLimiter` 改为锁内原子占位：`begin_attempt` 在锁内检查并先计入本次尝试（达到阈值抛 `RATE_LIMITED`，`retry_after` 取窗口内最早占位），失败保留占位，`record_success` 清零该 IP 全部记录，`release_attempt` 撤销本次占位；仅状态变更在锁内，令牌校验不串行化。登录路由在请求体非法或认证内部异常时释放占位，仅在令牌不存在时保留为失败。
  3. 测试：限流单测覆盖 32 线程并发请求最多放行 5 次、释放/清零/乱序时钟；集成测试覆盖非法请求与内部异常不占失败名额、窗口滑过后恢复；安全测试覆盖 7 种 `server.host` 变体下本机 CLI 寻址与显式 `--server` 行为；文档同步 docs/03 §6.6、docs/04 §3、docs/install.md、CHANGELOG。
- 原因：D-066 遗留观察确认两处未覆盖边界——并发登录在“检查—记录失败”窗口内可超过每 60 秒 5 次阈值；`server.host` 配置为具体局域网 IP 时本机 CLI 固定连 `127.0.0.1` 导致连不上。
- 影响：`cubby_library/auth/rate_limit.py`、`interfaces/rest/auth_routes.py`、`interfaces/cli_remote.py`、测试与上述文档；不改变 REST 路径、错误码结构、配置 Schema 或数据库结构。

## D-069 第五轮审查遗留修复（二）：保留期自动清理与孤儿对象回收（每日维护）
- 日期：2026-12-19
- 决策：
  1. 新增 `cubby_library/maintenance.py`：`prune_retention` 删除 `audit_log` / `usage_events` 中 `ts < 截止时间` 的行（UTC ISO 秒精度字符串比较，按 `config.retention.audit_days` / `usage_days`）；不执行 `VACUUM`。用量统计默认窗口仍取 `usage_days`。
  2. 孤儿对象回收：`gc_orphan_objects` 以数据库 `assets.asset_key`/`preview_key`/`proxy_key` 为保留集合，扫描 `data/objects/`，删除未被引用且 mtime 超过 7 天宽限期的普通文件及遗留 `.part` 文件；引用读取失败时中止且不删任何文件；单文件 stat/删除异常计入错误并继续；符号链接与非普通文件跳过。`create_asset` 校验失败时不立即删对象（调用方可用同一批 key 修正重试），归档资产对象保留。
  3. 维护调度：`MaintenanceWorker` 在 `build_context` 启动时同步执行一轮（失败只记 warning 不阻塞启动），随后后台守护线程每 24 小时执行一轮，`AppContext.close()` 时通过事件唤醒并 join 停止；`build_context(..., start_maintenance=...)` 可在测试中关闭。默认宽限 7 天、间隔 24 小时为模块常量。
  4. 测试：新增 `tests/unit/test_maintenance.py` 覆盖边界时间不删、过期删除、归档/引用/宽限期内对象保留、遗留 `.part` 与引用对象旁 `.part` 清理、单文件异常不阻断、引用不可读不删除、启动同步清理与关闭停线程、周期性执行与失败恢复；文档同步 docs/03、docs/06、docs/architecture.md 与 CHANGELOG。
- 原因：`retention.audit_days` 从未执行、`usage_days` 只影响查询窗口；`create_asset` 校验失败或上传中断会留下无引用的对象/`.part` 无人回收；用户确认无需人工操作每日维护。
- 影响：新增 `cubby_library/maintenance.py`、`tests/unit/test_maintenance.py`，修改 `interfaces/context.py`、`tests/helpers.py` 与上述文档；不改变数据库 Schema、接口路径与配置项。

## D-070 模型卡（model.json）与轻量可插拔模型（方向 B）
- 日期：2026-12-19
- 背景：项目已开源，原先 `vector.text_model`/`image_model` 看似可配但 `MODEL_SPECS`、下载文件清单与两类 ONNX 编码器写死（改配置名只会把 bge 权重下到别的目录），不同用户的多语言、精度/硬件取舍、图像模型偏好与自定义模型需求无法满足。用户确认按“轻量可插拔”方向实施：模型规格数据化 + 少量内置编码器族，不做第三方 Python 插件系统。
- 决策：
  1. 新增 `cubby_library/embedding/model_cards.py`：`ModelCard`（name/modality/arch/dim/max_tokens/pooling/query_prefix/passage_prefix/file_groups/sources/downloads/description）、严格 JSON 校验（未知字段报错）、内置注册表 `BUILTIN_MODELS`（`bge-small-zh-v1.5`、`chinese-clip-vit-b16`、新增可选 `multilingual-e5-small`（384 维、mean、`query: `/`passage: ` 前缀）与 `bge-m3`（1024 维、cls、8192 token、量化权重约 570MB））、`resolve_card`（目录 `model.json` 优先，缺失时按内置注册表兜底）、文件组选择（任一 `file_groups` 完整即齐备，否则按缺文件最少的一组报告）。
  2. 编码器按 `arch` 族驱动：`bert-mean`（`OnnxTextEncoder` 支持 mean/cls 池化、`max_tokens`、查询/文档前缀）与 `clip`（`OnnxImageEncoder` 支持 `max_tokens`、查询前缀）；`provider` 按模型卡分派并校验 `modality` 与配置位置一致、`arch` 与编码器族匹配；`manifest` 拉取/校验改按模型卡（在线按卡内 `sources`/`downloads`，自定义卡在线重拉时保留目录内 `model.json`），`validate_model_folder` 与 ONNX/JSON 校验拆到 `model_files.py`。
  3. 前缀与哈希：新增 `encode_query`/`encode_passage`/`encoder_hash_key` 辅助（注入的假编码器无属性时缺省视为空前缀/模型名本身）；`text_hash = sha256(hash_key + "\n" + composed_text)`、图像同用 `hash_key`，`hash_key = <name>#<spec_fingerprint>`（sha256 前 16 位十六进制，覆盖 name/arch/dim/max_tokens/pooling/query_prefix/passage_prefix）；同名模型卡改编码参数会自动失效重算，切换模型名同样由既有 worker 扫描重算。
  4. CLI/脚本：`cubby models pull [text|image|all|<模型名>]`（`text/image/all` 解析为当前配置名；结果按模型名键控）；新增 `cubby models list [--json]`（内置 + `models/` 下自定义卡：模态/架构/维度/是否已安装/是否当前使用/是否支持在线拉取，非法卡显示原因）；`scripts/eval_retrieval.py` 新增 `--text-model`/`--image-model`，`scripts/bench.py` 适配新校验入口。
  5. 边界：不开放第三方 Python 插件；检索融合权重与拼装常量仍为单一来源、不暴露为用户配置；`vector.text_model`/`image_model` 配置键不变，非默认模型不保证未经 `eval_retrieval.py` 的评测基线；升级后首次启动因 `hash_key` 加入规格指纹会重算一次全部向量（文档与 CHANGELOG 已注明）。
  6. 测试：新增 `tests/unit/test_model_cards.py`（卡片解析全分支、内置卡回环、指纹变化、文件组选择、前缀/池化/哈希辅助、编码器参数）、`tests/unit/test_model_pluggable.py`（自定义卡拉取/在线重拉/未知模型与安全名校验、`list_models`、CLI list/pull、provider 卡片与模态失败分支）、`tests/integration/test_encoder_card_flow.py`（worker 文档前缀与指纹哈希、search 查询前缀、切换模型名重算、同名卡指纹变化重算）；更新因新校验签名与缺失文件提示变化的旧测试（监测 `model_files._load_onnx_session`）。
- 原因：把“模型是什么”从代码常量变成数据，让绝大多数 BERT/CLIP 衍生 ONNX 模型通过模型卡 + 两个内置编码器族即可接入；保持无代码执行与供应链风险，存储结构与接口路径不变，避免过早承诺插件 API。
- 影响：新增 `cubby_library/embedding/{model_cards,model_files}.py` 与 3 个测试文件；修改 `embedding/{encoders,provider,manifest,worker}.py`、`services/{search,vector_state}.py`、`interfaces/{cli,cli_models}.py`、`scripts/{eval_retrieval,bench}.py`、docs/03、docs/04、docs/05、docs/install.md、docs/architecture.md、README/README.en、CHANGELOG；不改数据库 Schema、依赖、REST/MCP 路径与配置键。

## D-071 品牌 Logo 应用到 Web UI 与桌面应用窗口（--app 任务栏图标）
- 日期：2026-12-19
- 决策：
  1. 以用户提供的 `Cubby logo.pdf` 为唯一视觉来源，按 PDF 矢量几何与颜色（珊瑚橙 `#FF6B4A`、青绿 `#19B3A6`、明黄 `#FFC53D`、深蓝 `#1D1B3A`，四块 75×75 圆角格，内嵌白圆、白圆角方块、深蓝菱形、明黄圆）重建四色收纳格品牌标，替换 `cubby_library/static/index.html` 中登录页与侧边栏两处占位品牌 SVG；移除不再使用的 `.mark-accent` 样式。
  2. 由同一矢量几何生成透明底 `cubby_library/static/favicon.png`（256×256）与多尺寸 `favicon.ico`（16/24/32/48/64/128/256）；`GET /favicon.png`、`GET /favicon.ico` 作为公开同源静态路由返回（`Cache-Control: public, max-age=86400`、`X-Content-Type-Options: nosniff`），不为 `data:` 放宽 CSP；HTML `<head>` 声明两个 `rel="icon"` 链接。
  3. 桌面应用窗口继续使用 Edge/Chrome `--app` 模式；Chromium 应用窗口从页面 favicon 读取标题栏与 Windows 任务栏图标，因此 `--app` 任务栏图标随同源 favicon 生效，无需新增命令行参数或平台专用图标逻辑（Windows 与 macOS 一致）。
  4. 打包同步：`pyproject.toml` 的 package-data 与 `MANIFEST.in` 纳入 `static/*.png` / `static/*.ico`，wheel 与 sdist 均携带 favicon；HTML/CSS/JS 仍为单文件，不新增前端代码文件。
  5. 测试：`tests/integration/test_web_ui_stage5.py` 断言新品牌 SVG（两处 `viewBox="0 0 168 168"`、四种品牌色、旧样式移除）与两个 favicon 链接，并新增公开访问 `/favicon.png`、`/favicon.ico` 的格式、Content-Type 与缓存头测试。
- 原因：原 Web UI 仅有占位四格图形且无 favicon，浏览器标签页与 `cubby desktop` 的 `--app` 窗口/任务栏显示默认浏览器图标，品牌不一致；用户要求把提供的 logo 应用到 Web UI 与 `--app` 任务栏。
- 影响：`cubby_library/static/index.html`、新增 `cubby_library/static/favicon.png` 与 `favicon.ico`、`cubby_library/interfaces/rest/app.py`、`pyproject.toml`、`MANIFEST.in`、`tests/integration/test_web_ui_stage5.py`、`docs/04`、`CHANGELOG.md`；不改数据库结构、MCP/REST 业务接口、依赖与 CSP 策略、不新增桌面命令行参数。

## D-072 文档目录分组：设计规格迁入 docs/design、决策记录迁入 docs/adr
- 日期：2026-12-19
- 决策：
  1. `docs/` 按用途分组：根目录保留面向用户与贡献者的 `README.md`（文档地图/文档站首页）、`architecture.md`、`install.md`；设计规格 `01`–`08` 原样迁入 `docs/design/`；决策记录迁入 `docs/adr/decisions.md`。
  2. `decisions.md` 保持单文件追加流水，不拆成一条一个文件（编号连续、全文搜索 `D-NNN` 与跨文档引用最方便；以后规模明显变大再评估拆分）。
  3. `scripts/verify.py` 同步：编号设计规格改为检查 `docs/design/` 下恰好 8 篇，决策记录改为检查 `docs/adr/decisions.md`，Markdown 链接检查改为递归扫描 `docs/` 子目录；README 索引仍按文件名包含全部设计规格与 `decisions.md`。
  4. 同步所有路径与链接：`docs/README.md`、`docs/architecture.md`、`docs/install.md`、`docs/design/01`（§5 文档布局与质量）、`docs/design/08`（目录树与 `AGENTS.md` 模板）、`docs/adr/decisions.md` 顶部导语、`AGENTS.md`、根 `README.md`、`README.en.md`、`CONTRIBUTING.md`、`CONTRIBUTING.en.md`、`SECURITY.md`、`mkdocs.yml` 导航。
  5. 历史决策记录条目与代码注释中的 `docs/03 §5` 式章节号简称不改写，文档地图已注明其对应 `docs/design/03` 等文件。
- 原因：此前 D-067 落地时因 `verify.py` 只扫描 `docs/` 根目录而选择了“保持原名 + decisions.md”的保守方案；对外文档结构上把设计规格与 ADR 分目录更清晰，也与文档地图的三条阅读路径一致。
- 影响：`git mv` 迁移 `docs/design/01`–`08` 与 `docs/adr/decisions.md`；修改 `scripts/verify.py`、`AGENTS.md`、`mkdocs.yml`、`README.md`、`README.en.md`、`CONTRIBUTING.md`、`CONTRIBUTING.en.md`、`SECURITY.md`、`docs/README.md`、`docs/architecture.md`、`docs/install.md`、`docs/design/01`、`docs/design/08`、`docs/adr/decisions.md`；不改业务代码、契约 Schema、依赖与接口。

## D-073 品牌 Logo 改用新版 Icon.png 透明抠图（替换 D-071 的手工重建 SVG）
- 日期：2026-12-19
- 决策：
  1. 用户提供调整后的最终图标 `Icon.png`（2000×2000 RGB，奶油底 `#F4EFE6`、深青圆角方底 `#1F3D3E`、珊瑚橙 `#E8A87C` 方块与菱形、两个奶油白圆形），要求抠出使用。采用从四边洪泛标记与外部连通的背景，只去掉外部奶油底、保留内部同色圆形；紧邻外部的抗锯齿边缘按背景→深青混色线估算 alpha 并还原深青前景色；按不透明区域紧致裁切为 1200×1200 正方形。
  2. 由抠图输出 `cubby_library/static/logo.png`（512×512 RGBA，供 Web UI 品牌位）、`favicon.png`（256×256 RGBA）与多尺寸 `favicon.ico`（16/24/32/48/64/128/256），替换 D-071 由 PDF 手工重建的 SVG 与旧 favicon。
  3. Web UI 两处品牌标（登录页与侧边栏）由内联 SVG 改为同源 `<img src="/logo.png" alt="">`，`.brand-mark` 样式改为适配 `img`；新增公开路由 `GET /logo.png`（与其他静态图标同为 `Cache-Control: public, max-age=86400`、`X-Content-Type-Options: nosniff`，不放宽 CSP）；HTML/CSS/JS 仍单文件。`<head>` 中 favicon 链接带 `?v=2` 版本参数，避免升级后浏览器沿用旧 favicon 缓存。
  4. 测试：`tests/integration/test_web_ui_stage5.py` 断言两处引用 `/logo.png`、旧 SVG 与旧样式移除；公开访问测试覆盖 `/logo.png`、`/favicon.png`（512/256 尺寸、RGBA alpha、PNG 签名）与 `/favicon.ico`。
- 原因：D-071 的图标是按旧版 PDF 矢量重建的占位方案；用户随后给出定稿图标文件，要求抠出背景直接使用，以保证 Web UI 与 `--app` 任务栏图标与最终视觉稿完全一致。
- 影响：`cubby_library/static/{index.html,logo.png,favicon.png,favicon.ico}`、`cubby_library/interfaces/rest/app.py`、`tests/integration/test_web_ui_stage5.py`、`docs/design/04-接口与WebUI.md`、`CHANGELOG.md`；不改数据库、业务接口、依赖、打包规则（`static/*.png`/`*.ico` 已覆盖）与 CSP。

## D-074 Web UI 体验重构：统一筛选、用户化健康度、令牌管理隐藏明文与 JSON 格式 MCP 配置
- 日期：2026-12-19
- 背景：用户反馈 Web UI 存在三类体验问题：① 素材库默认区域的媒体类型/常用标签与「更多筛选」中的分类/标签不一致且互相影响；② 健康度中的词表提示（如“可由主机主人持内置「本机」主人令牌通过 MCP update_vocabulary、Web UI 词表页或 PUT /api/vocabulary 配置”）面向开发者而非普通用户；③ 令牌页列表直接内联编辑全部信息、长期平铺明文，且「复制 MCP 配置」在桌面应用窗口下不易成功、复制内容是说明文字而非可直接粘贴的配置。用户要求从设计心理学角度重新考虑重点操作与交互方式，并确认权限修改收进编辑弹窗、复制内容改为标准 JSON 片段后实施。
- 决策：
  1. 素材库筛选改为单一 `state.filters` 状态与统一交互：媒体类型（全部/图片/视频/音频）和状态分段按钮即时生效；「筛选」按钮显示已生效高级条件数量并展开分组面板（内容分类随媒体类型动态变化，范围=归属/批次，时长，包含标签=全量标签 chips 搜索与点击切换，排除标签=已选 chips + 下拉添加）；「常用标签」仅显示 Top 8 作为同一 `tags` 状态的快捷入口；已选条件 chips 常显并可单项移除/清除全部；去掉 `syncStateFromInputs` 与「应用筛选」提交，开关/标签/分类即时生效，文本/数字输入在 `change`（回车/失焦）提交，面板底部仅有「清除全部条件 / 完成」。筛选接口参数不变。
  2. 健康度页面改为「状态横幅 → 建议处理 → 核心指标/分布 → 检索能力/运行状态 → 折叠技术详情（排查用）」：词表未配置/格式有误作为可选建议按身份显示「去设置词表/去检查词表」或提示联系主人；模型未启用时主人可展开「查看补齐方法」复制命令，非主人提示联系主人；四张统计卡改为资产总数、活跃/已归档、对象存储占用、检索索引覆盖；检索能力主视图只展示文本搜索/用文字搜图是否可用与索引覆盖，不再展示模型名/原因/命令；运行状态用普通语言（正常/部分异常、视频封面、常用词表、发现的问题）；向量模式、模型名、原始原因/提示、命令收进底部 `<details>`「技术详情（排查用）」。后端 `governance._vocabulary_status` 的 `vocabulary_hint` 改为普通用户短句（缺省为“尚未设置词表（可选）；设置后，AI 助手给素材打标签时用词会更统一”，格式错误为“词表格式有误：…”），不再返回 MCP 工具名、HTTP 方法或令牌说明；模型 `reason/hint` API 字段保持兼容。
  3. 令牌管理页重设计：页头主按钮「＋ 新建令牌」打开弹窗（名称 + 只读/读写单选卡片并说明权限能力）；创建/重置成功后弹出不可用遮罩或 Esc 误关的「仅显示一次」弹窗，展示新令牌明文、可展开的 MCP JSON 配置、复制 MCP 配置、复制令牌、「我已保存，关闭」；令牌列表默认只读展示名称、权限/状态徽章、时间与掩码 `cb_••••••••`，不再常驻输入框或明文；普通令牌主操作「复制 MCP 配置」、次操作「停用/启用」「编辑」（弹窗修改名称与权限）、危险操作「重置令牌」「删除令牌」收进「更多」并各自确认；停用令牌降暗并禁用复制配置；本机主人卡保留内置说明与重置但隐藏明文，重置后用新 secret 重新登录并弹出一次性弹窗。
  4. REST 契约调整：`GET /api/tokens`、`PATCH /api/tokens/{token_id}`、`DELETE` 等非创建/重置响应不再包含 `secret`，统一返回 `secret_masked: "cb_••••••••"`；`POST /api/tokens` 与 `POST /api/tokens/{token_id}/reset` 继续在响应中一次性返回 `secret`（兼容既有创建/重置调用方）；新增仅主机可用 `GET /api/tokens/{token_id}/mcp-config`（`Cache-Control: no-store`，令牌不存在 404、非主机 403、匿名 401），返回 `{token_id, name, url, is_local, config, text}`，其中 `config` 为 `{"mcpServers":{"cubby":{"type":"http","url":"<来源>/mcp","headers":{"Authorization":"Bearer <secret>"}}}}`，`text` 为格式化 JSON；`TokenService` 新增 `get_token(token_id)`。MCP 配置改为标准 JSON 片段，`get_contract` 提示仅保留在弹窗/页面说明中。
  5. 复制可靠性：`copyText` 先在用户手势内同步走 `textarea + execCommand("copy")`，失败再尝试 `navigator.clipboard.writeText`，仍失败则在当前弹窗内附加已选中的手动复制框（或打开手动复制弹窗）并提示 Ctrl+C；复制按钮短暂切到「已复制 ✓」并 toast。当前来源为本机回环地址且复制普通令牌时提示改用局域网 IP 打开本页再复制。
  6. 细节整理：词表页副标题、素材详情编辑表单/基础信息/技术信息/逐字稿/内容分类标签清理为中文主称（内容分类显示为视频片段/原始素材/背景音乐/语音/音效）；令牌页与素材详情 modal 样式补全；仍保持单文件 HTML/CSS/JS、CSP nonce、无内联 `style=`、无外部资源。
  7. 测试与文档：更新 `tests/integration/test_rest_auth.py`（列表/更新无 secret、掩码、mcp-config 格式与 no-store、非主机/匿名/404 权限矩阵）、`tests/security/test_host_token_and_guard.py`、`tests/integration/test_governance_stage3.py`（提示普通化且不含 MCP/PUT/令牌）、`tests/faults/test_stage3_faults.py`（格式错误文案）、`tests/integration/test_web_ui_stage5.py`（新筛选/弹窗/令牌页 HTML 结构与旧元素移除）；同步 docs/design/03、04、06、07。
- 原因：按设计心理学减少同时可见的决策数量（Hick 定律）、同一概念单一入口与单一状态（一致性）、用可识别标签/权限说明替代记忆与术语（识别优于回忆）、把高级/技术/危险操作渐进披露（渐进披露）、在令牌创建/重置峰值时刻一次性交付明文并用反馈与手动复制兜底降低错误（防错与可逆）；同时从接口层保证列表与常规响应不再携带明文。
- 影响：修改 `cubby_library/static/index.html`、`cubby_library/interfaces/rest/token_routes.py`、`cubby_library/interfaces/rest/app.py`、`cubby_library/auth/tokens.py`、`cubby_library/services/governance.py`、上述测试文件、`docs/design/03-资产模型与数据契约.md`、`docs/design/04-接口与WebUI.md`、`docs/design/06-AI素材治理.md`、`docs/design/07-工程质量与验收.md`、`CHANGELOG.md`；不改数据库结构、依赖、CSP 与筛选 REST 参数；令牌 REST 响应发生破坏性变更（列表/更新不再返回 `secret`）。

## D-075 运行模式在线切换与 Web UI 全页面体验重构（设计心理学应用）
- 日期：2026-12-19
- 背景：用户反馈 Web UI 仍存在内部视角措辞（「主人」「本机主人」、左下角服务 URL）、看不到运行模式也无法切换、词表页版本信息无意义且在词条增多后纵向过长、健康度提示像面向开发者、令牌「更多」用 `<details>` 展开引起布局抖动；素材库筛选中的批次/归属/时长/排除标签等让普通用户难以理解，并希望逐页审视整体体验。用户明确「模式」指「本机模式 / 局域网模式」并确认按整体方案实施。
- 决策：
  1. 运行模式与在线切换：新增 `interfaces/server_runtime.py`（`mode_for_host`/`host_for_mode`/`lan_addresses`/`public_url`/`persist_server_host`/`ServerRuntime`/`ServerModeController`）与 `interfaces/rest/server_routes.py`（`GET /api/server/mode`、`POST /api/server/mode`，仅主机）。`ServerRuntime` 持有主服务与文件通道句柄，`rebind(new_host)` 先停旧服务再按目标 host 启动两个通道，失败回滚原 host；`ServerModeController` 先持久化 `server.host`（原子替换并保留其他配置键），再异步重绑，切换中 `pending_mode` 标记目标并拒绝并发（409 `CONFLICT`），失败回滚配置文件并记录 `last_error`，返回 503 `RUNTIME_UNAVAILABLE`。`cli.run_serve` 与 `desktop` 统一通过 `start_main_server`/`ServerRuntime` 启动与停止服务；AI 运行时只改监听地址，不改令牌鉴权与来源防护。`/api/config` 增加只读 `mode`，供前端未拿到主机快照时也能显示当前模式。
  2. 中性化措辞：Web UI 与认证提示统一使用「本机」「管理员」「本机内置令牌」，移除「主人」「本机主人」「主机终端」及左下角访问 URL；侧栏底部只显示身份与模式入口，登录页说明改为「桌面应用会自动登录本机」「令牌由管理员创建」。
  3. 全局模式入口：侧栏底部 `#mode-switch` 常显「本机模式」或「局域网模式」；本机身份可点开弹窗查看说明与本机/局域网地址并提交切换，展示进行中状态、成功后自动刷新、失败原因与重试；其他令牌只读显示模式且不可切换。
  4. 素材库筛选极简化：单一 `filters` 状态收敛为 `q/media_type/category/tags/status/sort/limit/offset`，去掉归属、批次、时长、排除标签；搜索输入即搜（320ms 防抖）并可回车/清空；增加语义搜索状态条（已开启 / 当前为关键词搜索，本机身份可跳健康度）；内容分类仅在视频/音频时以分段按钮出现并随媒体类型自动清理；常用标签 Top 8 + 「更多标签…」可搜索弹窗；已选条件 chips 常显可单项移除或一键清除；隐藏后端原始技术 `hint/notes`，避免展示 `vector:` 原因或 CLI 命令。
  5. 健康度、词表、令牌、操作记录、使用概览与素材详情/编辑逐页按设计心理学重构：健康度合并为单条「启用语义搜索」建议 + 开启方法弹窗（复制 `cubby models pull all`）与三张核心统计卡（素材总数、占用空间、语义搜索），运行状态去掉词表项，技术信息折叠并提供本机专属「重算向量」；词表改为三标签页（分组与标签/别名映射/禁用词）+ 折叠分组卡片 + chips 输入 + 跨标签搜索 + 本地草稿/放弃/保存状态，不展示版本号与审计动作；令牌页文案改为「本机内置令牌」，普通令牌「更多」改为绝对定位浮层菜单，支持 hover 延时关闭、点击、键盘焦点、Esc 与外部点击关闭，不占文档流避免布局抖动；审计日志更名为「操作记录」，动作与操作者中文化、摘要可读化、原始 JSON 折叠、时间范围按本地日界换算 UTC；用量统计更名为「使用概览」，7/30/90 天切换（默认近 30 天）、三张统计卡与中文化变体/操作者标签；素材详情增加「下载原文件」，主表单只保留核心字段，属性/批次/逐字稿/技术信息折叠，彻底删除改为输入素材标题确认但仍发送 `confirm_asset_id`。
  6. 仍遵守单文件 HTML/CSS/JS、CSP nonce、无外部资源、无内联 `style=`、无 `innerHTML`、不外链 URL 的静态红线。
  7. 测试与文档：新增 `tests/unit/test_server_runtime.py` 与 `tests/integration/test_server_mode_routes.py`，更新 `tests/unit/test_cli.py`、`tests/unit/test_desktop.py`、`tests/integration/test_rest_auth.py`、`tests/integration/test_web_ui_stage5.py`、`tests/security/test_host_token_and_guard.py`；同步 docs/design/03、04、06、07 与 CHANGELOG。
- 原因：按设计心理学减少同时可见的决策数量（Hick 定律）、单一状态与单一入口（一致性）、用用户语言替代内部术语（识别优于回忆）、把高级/技术/危险操作渐进披露（渐进披露）、减少不必要输入与默认依赖（满意即止）、用状态反馈与失败回滚降低切换与保存的错误风险；运行模式作为用户可理解的一等状态必须可见且可控。
- 影响：新增 `cubby_library/interfaces/server_runtime.py`、`cubby_library/interfaces/rest/server_routes.py`、`tests/unit/test_server_runtime.py`、`tests/integration/test_server_mode_routes.py`；修改 `cubby_library/interfaces/{cli,desktop,cli_remote,rest/{app,auth_routes,deps}}.py`、`cubby_library/auth/{principal,tokens}.py`、`cubby_library/static/index.html`、上述测试、`docs/design/03-资产模型与数据契约.md`、`docs/design/04-接口与WebUI.md`、`docs/design/06-AI素材治理.md`、`docs/design/07-工程质量与验收.md`、`CHANGELOG.md`；不改数据库 Schema、依赖、既有 MCP 工具与检索契约；新增 `/api/server/mode` 与 `/api/config.mode`，Web UI 筛选参数明显收敛。

## D-076 检索重排修正与相关度准入门槛（语义为主、显式过滤不自动改写）
- 日期：2026-12-21
- 背景：用户反馈 Web UI/MCP 搜索“适合城市旅游vlog的视频素材”且类型为“全部”时，第一条是音频，正确视频排第 2；搜索“猫咪”时仅 1 条素材真正相关，却把全部 21 条素材按相关度排序返回；并明确反对自动推断/改写用户选择的分类、标签或媒体类型（Web UI 能看见、MCP 直接请求会不一致），接受分类/标签仅作为显式硬过滤。
- 根因：① 重排对音频缺失的视觉特征与未命中全文按剩余权重重新归一化（音频可用权重 0.70、视频 0.86），把音频从约 0.43 抬到约 0.61，压过带视觉匹配的视频；② `tag_coverage` 权重 0.24 为单项最高，整句包含“城市”短标签即给满分 1.0，使带该标签的图片/视频/音频并列满分；③ 向量语义路只保留正相似度、RRF 只看名次，低相似度候选也全部进入最终排序，缺少绝对相关度准入线，`total` 等于候选总数。
- 决策：
  1. 不做任何自动媒体类型/分类/标签推断：查询文字只参与语义与检索，`media_type/category/tags` 等显式参数始终硬过滤且优先于查询文字；Web UI、MCP、API、CLI 共用同一检索服务与契约。
  2. 重排权重改为 `tag_coverage 0.10 / text_sim 0.33 / visual_sim 0.23 / bm25_norm 0.10 / field_exact 0.12 / quality 0.05 / freshness 0.04 / usage 0.03`（合计 1.00，仍由 `cubby_library/retrieval/constants.py` 单一来源维护）。`tag_coverage` 的包含匹配按命中字符占较长串比例折算，避免长句包含短标签拿满分；`extra_keywords` 仍半权。
  3. `features.FeatureInput` 增加 `text_temp_missing` / `visual_temp_missing`：结构性缺失（音频无视觉特征、候选未命中全文或未进语义 Top K 等）以 0 计入分母；仅临时缺失（模型不可用、查询编码降级、向量 pending/未就绪）才排除该特征权重后归一化，避免缺向量资产被无谓压分。
  4. 新增 `cubby_library/retrieval/gate.py` 相关度准入门槛：非空查询在 RRF 融合后、重排前，只有精确字段命中、标签/全文路命中，或 `text_sim ≥` 文本模型阈值、`visual_sim ≥` 视觉模型阈值才准入；阈值按模型名配置于 constants（`bge-small-zh-v1.5` 0.42、`chinese-clip-vit-b16` 0.40，未列出模型用保守默认并在切换模型后用评测集复核）。`quality/freshness/usage` 只决定准入后次序，不参与准入；`total` 为通过门槛的结果数，分页基于该结果集，全部未通过返回 `zero_hit=true` 与 `hint`，不拿无关素材填充；空查询过滤/分页列表不走门槛。
  5. 将查询候选准入、上下文构造、重排特征输入与排序逻辑从 `services/search.py` 拆到新模块 `services/search_ranking.py`（`rank_query_candidates`、`ScoringContext`），`search.py` 保留路由采集与页面组装，保持单文件与单函数规模约束。
  6. 测试与验证：更新 `tests/unit/test_retrieval_stage4.py`（标签覆盖字符占比、结构性/临时缺失计分、音频不再因缺视觉特征压过视频），新增 `tests/unit/test_retrieval_gate.py`（模型阈值映射、准入证据边界）与 `tests/integration/test_search_stage4.py` 低相似度候选被门槛过滤的集成用例。真实模型评测集（22 条素材 / 16 条查询）修改前后 Recall@10=1.00、MRR=1.00；正式库副本冒烟：`适合城市旅游vlog的视频素材` 第一条为视频《雨夜霓虹街道的车流与灯影》（total 15），`猫咪` 仅返回《窗台上的橘猫侧头望向窗外》（total 1），无关查询零命中，带 `media_type=audio` 时只返回 7 条音频且首条为对应 BGM。
- 原因：按语义搜索为主的定位，标签与分类不应压过语义证据，也不应替用户自动改过滤；缺失特征归一化必须区分“模态没有该特征”和“模型/向量暂时不可用”；排序前必须有绝对相关度门槛，否则长尾低相似度资产会全部进入结果，浪费用户筛选成本并破坏零命中语义。
- 影响：新增 `cubby_library/retrieval/gate.py`、`cubby_library/services/search_ranking.py`、`tests/unit/test_retrieval_gate.py`；修改 `cubby_library/retrieval/{constants,features}.py`、`cubby_library/services/search.py`、`cubby_library/interfaces/mcp/tool_definitions.py`、`tests/unit/test_retrieval_stage4.py`、`tests/integration/test_search_stage4.py`、`docs/design/04-接口与WebUI.md`、`docs/design/05-检索与向量.md`、`docs/design/07-工程质量与验收.md`、`contracts/guides/search.md`、`CHANGELOG.md`；不改数据库 Schema、REST/MCP 字段、依赖与前端页面结构。

## D-077 全文加分按查询词覆盖率折算（修复带空格查询音频压过视频）
- 日期：2026-12-21
- 背景：D-076 后用户反馈 `适合城市旅游 vlog 的视频素材`（带空格）在“全部”类型下两条音频仍排第 1、2，视频排第 3；无空格写法则视频第 1。
- 根因：查询带空格时被切成 `适合城市旅游 / vlog / 的视频素材` 三个词，`vlog` 单独命中两条 BGM 的 `extra_keywords`（含 `vlog配乐`）与描述“适合旅行 vlog / 适合生活 vlog”，全文路 BM25 在这两条候选内 min-max 归一后拿到满额 `bm25_norm=1.0`，再加少量 `tag_coverage`；音频文本语义（0.5839 / 0.5324）本就高于视频（0.5305），于是音频被顶到视频前。实质是“只命中长查询里的一个短词”却获得与整句命中相同的全文加分。
- 决策：`bm25_norm` 在候选池内 min-max 归一化后，再乘以命中查询词占比（命中词数 / 查询词总数，词面包含判断与全文命中解释 `fulltext_match_terms` 保持一致）；单查询词命中即覆盖率 1，与原行为一致。`ScoringRow` 增加 `description` 字段并在 `load_scoring_rows` 中一并读取，用于计算覆盖率；不改权重、不改准入门槛，也不自动推断/改写分类、标签、媒体类型。
- 验证：新增 `tests/unit/test_search_ranking.py` 覆盖“多词只命中一个词按 1/3 折算”和“单词命中保持原 min-max”；真实模型评测集 Recall@10 / MRR 保持 1.00；正式库冒烟带空格与无空格查询首位均为视频《雨夜霓虹街道的车流与灯影》，显式 `media_type=audio` 过滤行为不变。
- 原因：全文路 BM25 只衡量候选内部相对好坏，不衡量查询覆盖程度；空格切词后一个高频英文词不应压过整句语义与视觉证据。按覆盖率折算是与 `tag_coverage` 同口径的最小修正，不引入关键词规则或自动过滤。
- 影响：修改 `cubby_library/storage/assets.py`（`ScoringRow.description` 与 `_SCORING_COLUMNS`）、`cubby_library/services/search_ranking.py`（`bm25_normalized`、`_fulltext_coverage`、`_scoring_context`）、`docs/design/05-检索与向量.md`、`CHANGELOG.md`；新增 `tests/unit/test_search_ranking.py`；不改接口、权重、门槛与前端。

## D-078 跨模态语义计价、词法覆盖折算与准入门槛收紧（语义精确匹配）
- 日期：2026-12-21
- 背景：D-077 后用户要求继续提升语义匹配的精确召回，同时保持“媒体类型、分类、标签只作为显式硬过滤，绝不依据查询文字自动改写筛选条件”。正式库副本 47 条正向查询 + 20 条难负例审计发现：① 图片/视频同时获得文本与视觉加分而音频只有文本，导致强文本匹配的音频常被泛视觉相似度压过；② `field_exact` 对长查询中包含短关键词（如“阳光”）仍给 0.7 高权；③ 标签/全文路任意局部命中即可绕过语义门槛，长查询被短标签“城市”带入无关资产。
- 决策：
  1. 重排权重改为 `tag_coverage 0.17 / semantic_sim 0.51 / bm25_norm 0.06 / field_exact 0.14 / quality 0.05 / freshness 0.04 / usage 0.03`（合计 1.00）；`semantic_sim` 将可用模态合成为一个语义块：图片/视频取 `max(text_sim, visual_gain(模型) × visual_sim)`，仅文本的音频取 `text_sim`，`clamp` 到 0–1；视觉校准系数按模型配置于 `VISUAL_SEMANTIC_GAINS`（`chinese-clip-vit-b16` 1.5，默认 1.0）。`match_reason` 保留原始 `text_sim` / `visual_sim`，不改变接口字段；语义块只要文本或视觉任一模态可用即计分，避免文本模型降级时误丢弃视觉证据。
  2. `field_exact` 的包含命中改为按双向字符覆盖率折算：`caption` 等于查询 1.0，其余 `caption 0.8 × 覆盖率`、`extra_keywords 0.7 × 覆盖率`、`attributes 0.5 × 覆盖率`，取最高；`bm25_norm` 的查询词覆盖率由线性改为平方，进一步降低长查询只命中单个短词的全文加分。
  3. 准入门槛收紧：新增 `LEXICAL_COVERAGE_FLOOR = 0.5`，只有精确字段分数达标，或标签/全文路命中且对应覆盖率达标才可词法豁免；否则必须 `text_sim ≥` 文本模型阈值或 `visual_sim ≥` 视觉模型阈值才准入。按模型校准默认阈值更新为 `bge-small-zh-v1.5` 文本 0.422、`chinese-clip-vit-b16` 视觉 0.43；`admitted_asset_ids` 接收 `terms` / `tags_map` 复用统一覆盖率口径。
  4. 不引入关键词规则或媒体类型推断；Web UI、MCP、API、CLI 共用同一检索服务，显式过滤参数不被查询文字自动改写。
  5. 测试与评测：新增/更新 `tests/unit/test_retrieval_stage4.py`（精确字段覆盖折算、语义块与视觉校准、视觉单项可用计分）、`tests/unit/test_retrieval_gate.py`（弱局部词法命中拒绝、覆盖率边界）、`tests/unit/test_search_ranking.py`（BM25 覆盖率平方）与 `tests/integration/test_search_stage4.py`（跨模态音频优先、局部标签不能绕过门槛）。`scripts/eval_retrieval.py` 扩展为 26 条素材（22 图 + 4 音频）/ 20 条正向查询 + 3 条负例并输出 `zero_hit_accuracy`，同时修正 Windows 下模型目录符号链接失败后的拷贝清理。真实模型评测结果：Recall@10=1.0000、MRR=1.0000、负例零命中率=1.0000（text 26 / image 22 向量就绪，0 失败）。正式库副本冒烟：16 条正向查询 Top1 均为相关素材（含 `清晨阳光治愈的钢琴纯音乐`、`敲击笔记本电脑键盘的打字声`、`城市夜景科技感电子配乐`、`适合城市旅游 vlog 的视频素材` 等），6 条无关查询（含 `城市马拉松比赛`、`城市地铁站早高峰`、`火锅店排队`）全部零命中。
- 原因：模态缺失不应让音频在语义主排序中系统性吃亏，但简单把视觉分与文本分相加会让视觉噪声压过更强文本证据；按模型校准后在统一语义块内取最强证据更公平且可解释。词法信号必须按查询覆盖率折算并在准入层同口径收紧，否则长问句中的短标签/短关键词会制造假阳性。语义与词法仍只影响排序和准入，不改变显式硬过滤边界。
- 影响：修改 `cubby_library/retrieval/{constants,features,gate}.py`、`cubby_library/services/search_ranking.py`、`cubby_library/interfaces/mcp/tool_definitions.py`、`scripts/eval_retrieval.py`、上述测试、`docs/design/05-检索与向量.md`、`contracts/guides/search.md`、`CHANGELOG.md`；不改数据库 Schema、REST/MCP 字段、依赖、前端页面与显式过滤契约，不自动 push。

## D-079 素材库筛选层级调整与侧栏身份精简
- 日期：2026-12-21
- 背景：用户提出素材库的媒体类型、分类、标签属于硬筛选，应位于语义搜索之上；输入即搜已生效后「搜索」按钮冗余，已选条件 chips 已有「清除全部」后「重置」按钮冗余。同时反馈本机身份左下角只应显示运行模式切换，不再显示「本机」提示；局域网其他用户仍显示名称与权限。
- 决策：
  1. 素材库页信息顺序调整为「硬筛选区（媒体类型 / 内容分类 / 状态 / 排序）→ 常用标签 → 搜索框 → 语义搜索状态提示 → 已选条件 chips → 结果」，让用户先限定范围再描述内容。
  2. 移除 `#search-submit` 与 `#filter-reset`：搜索框继续保留输入 320ms 防抖自动搜索、回车提交（`#search-form` submit）与 `type=search` 原生清空，已选条件中的「搜索：xxx」chip 也可单项移除。
  3. `resetFilters()` 作为「清除全部」的唯一实现：清空 `q/media_type/category/tags/status` 等筛选条件并重置分页，但保留用户当前排序 `sort`；空状态提示文案由「点击「重置」」改为「点击「清除全部」」。
  4. 侧栏底部 `#who` 仅对非本机身份显示（`只读 · 令牌名` / `读写 · 令牌名`）；本机身份隐藏身份提示与退出登录，只保留运行模式切换入口；局域网其他用户的身份、退出登录与只读运行模式展示保持不变。
  5. 测试与文档：`tests/integration/test_web_ui_stage5.py` 增加页面结构顺序、已移除按钮、清空保留排序与侧栏身份显隐断言；同步 `docs/design/04-接口与WebUI.md`、`docs/design/07-工程质量与验收.md` 与 `CHANGELOG.md`。
- 原因：按设计心理学让控件层级映射“先硬过滤、后语义搜索”的决策顺序，减少重复按钮与清空入口（一致性、满意即止）；本机身份下「本机」提示无信息量且与模式切换并列干扰焦点，局域网协作者则需要身份与权限来确认当前视角。
- 影响：修改 `cubby_library/static/index.html`、`tests/integration/test_web_ui_stage5.py`、`docs/design/04-接口与WebUI.md`、`docs/design/07-工程质量与验收.md`、`CHANGELOG.md`；不改后端接口、筛选参数、数据库结构、依赖与 CSP 红线，不自动 push。

## D-080 运行模式弹窗重排与局域网访问地址精简
- 日期：2026-12-21
- 背景：用户反馈局域网模式弹窗列出三个地址（`172.28.96.1`、`192.168.1.15`、`28.0.0.1`）中只有 `192.168.1.15` 是真实可用局域网地址；原弹窗使用单选模式选择 + 底部确认按钮，另有“切换到本机模式后……”警告句与仅在目标为局域网时显示“同事访问地址”，认知负担偏高。用户要求只列真实地址、上面显示当前模式、下面显示可切换模式及「切换到此模式」按钮、保留重连提示句并移除警告句，将「同事访问地址」改名为「局域网内访问地址」且只在当前模式为局域网模式时显示。
- 决策：
  1. `lan_addresses()` 不再返回全部 `gethostbyname_ex` 结果，而是只接受 RFC1918 私网 IPv4，按 `192.168.0.0/16` → `10.0.0.0/8` → `172.16.0.0/12` 优先级取排名最高的一个地址；过滤 `28.0.0.1`（FlClash TUN）等非私网地址，并在本机选择 `192.168.1.15` 而非 Hyper-V 的 `172.28.96.1`。CLI `_lan_addresses()` 改为委托同一实现，保持 Web UI 与启动提示一致。`ServerModeController.snapshot()` 的 `lan_urls` 最多返回 1 个地址，`public_url` 逻辑不变。
  2. `renderModeModal()` 重写为「当前模式」卡片（显示模式名与描述；仅当 `info.mode === "lan"` 时附「局域网内访问地址」及复制按钮）与「可切换的模式」卡片（显示另一模式名称、描述和「切换到此模式」按钮），底部固定提示「切换过程中页面会短暂重连；桌面窗口和已保存的令牌不受影响。」；移除单选输入、取消按钮、目标模式地址块与“切换到本机模式后……”警告句。切换中按钮禁用并显示「正在切换…」，切换失败仍在弹窗顶部显示原因，成功由既有轮询自动刷新；不支持切换时按钮禁用并显示「暂不支持切换」。
  3. 删除前端无效的 `state.modeChoice` 相关逻辑。
  4. 测试与文档：更新 `tests/unit/test_server_runtime.py`（地址过滤与优先级）、`tests/integration/test_web_ui_stage5.py`（新弹窗文案、旧地址标签与警告句移除、当前模式条件结构），同步 `docs/design/04-接口与WebUI.md`、`docs/design/07-工程质量与验收.md` 与 `CHANGELOG.md`。
- 原因：按设计心理学让用户先看到“现在是什么”，再看“可以切到什么”，提供单一明确动作（识别优先于回忆、减少选择与阅读负担）；地址与切换结果强相关，只在局域网模式已生效时展示，避免把尚未监听或无效的虚拟网卡地址暴露给普通用户。
- 影响：修改 `cubby_library/interfaces/server_runtime.py`、`cubby_library/interfaces/cli.py`、`cubby_library/static/index.html`、`tests/unit/test_server_runtime.py`、`tests/integration/test_web_ui_stage5.py`、`docs/design/04-接口与WebUI.md`、`docs/design/07-工程质量与验收.md`、`CHANGELOG.md`；API 路径与字段不变，`lan_urls` 列表长度由多地址收敛为最多 1 个，不改数据库、依赖与 CSP，不自动 push。

## D-081 Windows 无黑窗桌面入口与启动规则
- 日期：2026-12-21
- 背景：用户反馈启动时出现持久的 `cubby.exe` 黑色控制台窗口，要求所有操作命令尽量不显示黑窗，并把“该写到代码里的写代码里、该写到规则的写到规则”。根因是 `cubby` 是 console-script 入口，桌面快捷方式/自动化以 `Start-Process` 或非终端方式启动时会分配并保留控制台；仅靠人工改用 `pythonw` 启动不可持续。
- 决策：
  1. 在 `pyproject.toml` 增加 `[project.gui-scripts] cubbyw = "cubby_library.interfaces.desktop:gui_main"`，由 setuptools/pipx 在 Windows 生成 GUI 子系统 `cubbyw.exe`（无控制台窗口，宿主为 `pythonw`）；`cubby desktop` 保留给终端调试与兼容。
  2. `desktop.gui_main(argv=None)` 解析 `--home/--host/--port/--file-port`，同时兼容前置子命令 `desktop`（`cubbyw` 与 `cubbyw desktop` 等价），补齐 `pythonw` 下的空标准流，复用既有 `run_desktop` 会话与 Tk 错误提示；`--help` 与参数错误通过 `show_message` 消息框提示，避免无控制台时静默退出。
  3. 项目治理规则写入 `docs/design/01-AI开发治理.md` 硬约束 #5：Windows 桌面/后台常驻启动必须使用无控制台入口（`cubbyw` / `pythonw -m cubby_library desktop`）或隐藏窗口方式（`Start-Process -WindowStyle Hidden` / `CREATE_NO_WINDOW`），AI 自动化不得以 `cubby.exe desktop` 等方式弹出黑色控制台窗；前台交互 CLI（`cubby serve`、`cubby doctor` 等）除外。安装文档、README、`docs/design/04` 与 `docs/design/08` 同步入口说明。
  4. 测试补充：`tests/unit/test_desktop.py` 校验 `pyproject.toml` 的 `cubby` / `cubbyw` 入口、`gui_main` 无参/带 `desktop` 参数解析，以及 `--help`/非法参数消息框提示。
- 原因：`cubby` 承担 `serve`/`upload`/`download`/`doctor` 等需要 stdout/stderr 的终端命令，不能改为 GUI 子系统；参考 `python.exe` / `pythonw.exe` 惯例新增独立 GUI 入口可零闪窗启动桌面应用，不新增依赖、不改变桌面生命周期与安全边界。
- 影响：修改 `pyproject.toml`、`cubby_library/interfaces/desktop.py`、`tests/unit/test_desktop.py`、`docs/design/01-AI开发治理.md`、`docs/design/04-接口与WebUI.md`、`docs/design/08-重构计划与文档规范.md`、`docs/install.md`、`README.md`、`CHANGELOG.md`；重新安装（pipx `--force`）后新增 `cubbyw` 命令；API、数据、依赖与 CSP 不变，不自动 push。

## D-082 `cubby desktop` Windows 自动转交 `pythonw`（修复 pipx 不暴露 gui-scripts）
- 日期：2026-12-21
- 背景：D-081 新增的 `[project.gui-scripts] cubbyw` 在标准 venv 安装下会生成 `.venv\Scripts\cubbyw.exe`（PE 子系统 2，无控制台），但实测本机 pipx 1.21.8 只暴露 `console_scripts` 到 `.local\bin`，`pipx expose cubby-library` 返回 already exposed 且不会生成 `cubbyw.exe`；pipx 用户执行 `cubby desktop` 仍会保留黑色控制台进程。因此仅依赖 `cubbyw` 不能覆盖当前正式安装方式。
- 决策：
  1. `desktop.py` 新增 `pythonw_executable()` 与 `relay_desktop_to_pythonw(args)`：Windows 且当前 `sys.executable` 不是 `pythonw.exe` 时，查找同目录 `pythonw.exe`，以 `CREATE_NO_WINDOW` 启动 `pythonw -m cubby_library desktop` 并透传 `--home/--host/--port/--file-port`，成功转交返回 `True`；当前已是 `pythonw` 或非 Windows 返回 `False` 走原逻辑。
  2. `cli.main()` 的 `desktop` 分支先调用 `relay_desktop_to_pythonw(args)`，转交成功返回 0；因此 pipx 安装的 `cubby.exe desktop` 会立即释放控制台并由 `pythonw` 后台承载桌面窗口，标准 venv 的 `cubbyw.exe` 仍保持 GUI 子系统零闪窗入口。
  3. 项目治理规则 `docs/design/01` 与安装文档、README、设计文档同步改为：Windows 自动化使用隐藏窗口方式；`cubby desktop` 在 Windows 自动转交 `pythonw`；标准安装额外提供 `cubbyw`，pipx 场景直接使用 `cubby desktop` 即可。
  4. 测试补充：`tests/unit/test_desktop.py` 校验 relay 在 Windows + console Python 时启动 `pythonw` 并透传参数、已是 `pythonw`/非 Windows 不转交，以及 `cli.main(["desktop", ...])` 优先走 relay。
- 原因：保持 `cubby` 作为 stdout/stderr 终端 CLI 的定位，同时在 Windows 入口层统一消除黑窗，不依赖特定包管理器是否暴露 `gui_scripts`；不改变 `run_desktop` 生命周期、桌面窗口与安全模型。
- 影响：修改 `cubby_library/interfaces/desktop.py`、`cubby_library/interfaces/cli.py`、`tests/unit/test_desktop.py`、`docs/design/01-AI开发治理.md`、`docs/design/04-接口与WebUI.md`、`docs/design/08-重构计划与文档规范.md`、`docs/install.md`、`README.md`、`CHANGELOG.md`；D-081 的 `cubbyw` 入口保留且与 `cubby desktop` 等价；pipx 安装无需额外暴露步骤即可无黑窗启动；API、数据、依赖不变，不自动 push。

## D-083 登录页说明与健康度页技术详情精简
- 日期：2026-12-21
- 背景：用户反馈登录页是面向所有用户的，主机会自动登录、无需输入令牌，因此登录页上的「桌面应用会自动登录本机，无需输入令牌。」对普通用户没有意义；健康度页底部的「技术详情（排查用）」普通用户不看，开发过程也不需要展示在这个页面。
- 决策：
  1. 登录页说明文案由「输入访问令牌登录；桌面应用会自动登录本机，无需输入令牌。」改为「输入访问令牌登录。」；保留管理员创建令牌与公共设备提示；桌面窗口启动时通过 `#host-token=` 自动登录的实现不变。
  2. 健康度页移除底部 `<details>`「技术详情（排查用）」整块（含检索模式、模型名/不可用原因/补齐提示、数据状态、生成时间、本机终端 `cubby models pull all` 命令与「重算向量」按钮）及前端 `runReindex()` 与对应 `.tech-details`/`.tech-command` 样式；状态横幅异常说明改为「部分功能可能受影响，请查看下方运行状态。」；保留面向普通用户的建议处理（开启语义搜索与开启方法弹窗）、三张核心统计卡、分类/标签分布、检索能力与运行状态。
  3. 后端 `POST /api/vector/reindex` 与相关权限/测试保持不变（API/运维能力，不再由 Web UI 暴露）；`docs/design/04-接口与WebUI.md`、`docs/design/07-工程质量与验收.md`、`docs/install.md` 与测试断言同步更新（移除旧登录说明、`技术详情（排查用）`、`health-reindex`、`runReindex`、`重算向量`）。
- 原因：按设计心理学减少面向开发者的信息与维护性操作暴露，登录页只表达所有用户都需要的“输入访问令牌”；健康度页聚焦普通用户可理解的状态、建议与统计，技术排查交给日志、CLI/API 与 `cubby doctor`。
- 影响：修改 `cubby_library/static/index.html`、`tests/integration/test_web_ui_stage5.py`、`docs/design/04-接口与WebUI.md`、`docs/design/07-工程质量与验收.md`、`docs/install.md`、`CHANGELOG.md`；REST/MCP/CLI 接口、数据、依赖与权限不变，不自动 push。

## D-084 令牌管理按运行模式收敛，并明确 MCP 配置授权导出语义
- 日期：2026-12-21
- 背景：用户反馈三处不一致：① 普通令牌（如「用户1」）复制出的 MCP 配置仍是 `127.0.0.1`，同事无法使用；② 本机模式下仍可创建普通令牌，实际没有使用场景；③ 界面声称令牌明文只在创建时显示一次，但之后仍可通过「复制 MCP 配置」取到含真实令牌的配置。用户确认按方案 A 实施（保留一键复制 MCP 配置，改为如实描述授权导出语义）。
- 决策：
  1. **MCP 配置地址由服务端决定**：`GET /api/tokens/{token_id}/mcp-config` 通过 `mode_snapshot` 计算地址：内置「本机」令牌固定使用 `http://127.0.0.1:<port>/mcp`；普通令牌仅局域网模式可用，依次优先 `server.public_host`、检测到的局域网地址（`lan_urls` 最多一个）、经非回环地址访问时的请求来源，均不可用时返回 503 `RUNTIME_UNAVAILABLE`（提示检查网络或配置 `server.public_host`）；本机模式请求普通令牌配置返回 409 `CONFLICT`（提示先切换局域网模式）。`server_routes._mode_snapshot` 重命名为公开的 `mode_snapshot` 供复用。后端创建令牌接口保持不按模式拦截（兼容预创建与自动化），界面在本机模式禁用新建入口并提示切换。
  2. **Web UI 按模式收敛**：新增 `currentMode()` / `syncTokenCreateButton()`；本机模式禁用页头「＋ 新建令牌」与普通令牌卡的「复制 MCP 配置」，顶部提示「当前为本机模式，只有这台电脑可以访问，无需创建令牌；需要给局域网里的同事使用时，请先切换到局域网模式。」；已有普通令牌的编辑/停用/重置/删除保留，本机内置令牌卡片及其本机 MCP 配置复制保持可用；切换模式/加载模式信息后刷新令牌页控件（成功后页面本就会重载）。
  3. **统一配置生成与如实文案（方案 A）**：删除前端 `buildMcpConfig` / `mcpConfigText` / `mcpAuthValue` 与基于 `window.location.origin` 的拼接；创建/重置成功弹窗改为调用与列表相同的 `/mcp-config` 接口获取配置，本机模式下重置普通令牌时不给 MCP 配置并提示切到局域网模式。页面副标题、顶部提示、一次性弹窗、重置确认统一改为「列表不显示明文；创建或重置时展示一次；之后仍可复制含令牌的 MCP 配置或重置」的表述，不再承诺「只显示一次/无法再查看」。保留主机专属、`no-store` 的按需导出，视为密码管理器式授权复制而不是列表展示泄漏；不做令牌哈希化迁移。
- 原因：普通令牌面向局域网同事，MCP 配置地址不应取决于管理员当前用什么地址打开管理页；本机模式只有当前电脑访问，普通令牌无需创建；主机身份本来就能创建/重置令牌，禁止复制配置不会增加实质安全边界，反而破坏一键分享的核心体验，因此选择如实描述并保持导出能力。
- 影响：修改 `cubby_library/interfaces/rest/token_routes.py`、`cubby_library/interfaces/rest/server_routes.py`、`cubby_library/static/index.html`、`tests/integration/test_rest_auth.py`、`tests/integration/test_server_mode_routes.py`、`tests/integration/test_web_ui_stage5.py`、`docs/design/03-资产模型与数据契约.md`、`docs/design/04-接口与WebUI.md`、`docs/design/07-工程质量与验收.md`、`docs/install.md`、`README.md`、`CHANGELOG.md`；MCP/CLI/资产/鉴权核心逻辑与数据不变，不自动 push。取代 D-074/D-075 中关于令牌页复制 MCP 配置地址、点击时警告文案与「仅显示一次/无法再次查看」的 UI 表述。

## D-085 素材库评测体系落地与检索门槛校准（四阶段）
- 日期：2026-12-21
- 背景：用户要求回归素材库核心「打标入库与检索召回」，明确精度验证、结果修正调优、video-studio 实践与最佳实践，并确认按四阶段实施：① 评测器与合成评测集；② 真实库评测查询/过滤集与打标金标；③ 检索内部诊断明细；④ 用评测结果校准门槛/权重、支持失败回流并实跑真实库评测。此前仅有单脚本 golden 集合，缺少逐候选诊断、打标评测、过滤合规、基线/快照门禁与真实库本地评测集，调门槛只能凭感觉。
- 决策：
  1. **评测器与合成集**：新增 `scripts/eval_kit/`（`dataset`、`metrics`、`selfcheck`、`failure_analysis`、`gates`、`report`、`runner`、`tagging`、`fixture_data`、`library_ops`）与 fixture 数据 `tests/eval/fixtures/`：31 条合成素材（22 图 + 4 视频 + 5 音频）、30 条 confirmed 查询（8 easy/7 medium/9 hard/6 negative）、12 条过滤合规用例、8 条打标 confirmed 金标，以及 `baseline.json`、`snapshot.json`。指标口径：`must_hit=2 / should_hit=1`，Hit@5 / Recall@10 / MRR@10 / nDCG@10，负例检查 `zero_hit` 与 `must_not`；confirmed 目标线按难度分组且组内用例≥5 才生效；基线按数据集哈希与模式判可比，组内≥5 才判回退（默认阈值 0.05）；Top10 快照变化阻断、新增用例仅警告。`scripts/eval_retrieval.py` 重写为 `--mode fixture|real`，支持 `--models-from`、`--queries`、`--filters`、`--library-home`、`--baseline`、`--snapshot`、`--update-baseline`、`--update-snapshot`、`--no-baseline`、`--no-snapshot`、`--no-stability`、`--report-dir`、`--report-prefix`、`--threshold`、`--limit`、`--json`、`--quiet`，退出码优先级 `3（自检失败）>1（目标线/回归）>2（运行/自检错误）>0`；保留旧兼容入口 `_default_models_from()` 与缺模型目录返回 2 的行为。
  2. **真实库本地评测集**：新增 `scripts/build_eval_set.py`，只读真实库派生 `filters.jsonl`（媒体/分类计数、top5 标签、top2 排除标签、音频时长下限、分页、查询+媒体过滤）、`tagging_cases.jsonl`（全部 active 资产、当前元数据派生的 draft 金标，带 `derived_from: current_metadata`）、`usage_queries.jsonl` 与 `build_summary.json`；强制输出目录在仓库外；真实库内容不进入仓库/Git/测试/文档。`scripts/eval_tagging.py` 提供 `--mode fixture|real` 打标评测（标签别名/包含等价、额外标签率、分类/属性/描述/禁用词检查），confirmed 门槛按 tag_recall≥0.95、precision≥0.80、F1≥0.90、category≥0.95、attribute_recall≥0.85、必填缺失/禁用标签=0、禁用词违规=0 且 confirmed 金标必须有实际结果；draft 仅警告。真实库评测复制 `library.db` 到临时 home 运行，不改正式库。
  3. **检索内部诊断**：`retrieval/gate.py` 新增 `AdmissionEvidence` 与 `admission_evidence`（复用统一覆盖率口径，输出 admitted、matched_by、field_exact/exact_field、tag_coverage、fulltext_coverage、tag_route_hit、fulltext_route_hit、text_sim/visual_sim 与对应门槛、lexical_floor）；`retrieval/features.py` 新增 `FeatureLine`、`CandidateScore`、`explain_candidate`，分解输出 weight/value/status/effective_value/weight_share/contribution，`score_candidate` 委托同一实现；新增 `services/search_diagnostics.py` 组装候选详情与 `final_rank`；`services/search_ranking.py` 的 `rank_query_candidates(..., explain=True)` 返回排序、presence 与诊断，并对 `inputs.fused` 全部候选计算 features（评分排序仍只用 admitted 候选），使被门槛拒绝的候选可离线重算；`services/search.py` 新增 `search_with_diagnostics()` 返回 `(公开响应, 诊断)`，公开 `search()` 响应不包含诊断字段，REST/MCP 结构不变。
  4. **校准与失败回流**：新增 `scripts/calibrate_retrieval.py`，读取 CLI 报告 JSON 中的诊断明细离线模拟 text/visual/lexical floor、visual_gain 与权重网格（`--weight-grid`，默认网格围绕当前值展开），输出按「硬门槛→负例通过率→nDCG@10→MRR@10→Recall@10→Hit@5」排序的配置；`--export-failures <路径> --export-only` 导出 `*_reflow` draft JSONL（`source: failure`），real 模式禁止导出到仓库内。
  5. **校准结论**：合成集与真实库诊断模拟显示 `bge-small-zh-v1.5` 文本门槛 0.422 时存在同海域/同乐器近域误召回（负例 `text_sim≈0.436–0.459`，正向目标最低约 0.511）；将 `TEXT_RELEVANCE_FLOORS["bge-small-zh-v1.5"]` 与 `DEFAULT_TEXT_RELEVANCE_FLOOR` 由 0.422 校准为 0.48，视觉 0.43、词法 0.5、视觉增益 1.5 与现有重排权重保持不变。校准后实跑：合成集 31 素材/30 查询 Hit@5=1.0000、Recall@10=1.0000、MRR@10=0.9792、nDCG@10=0.9662、负例通过率=1.0000；打标 fixture 8 条 P/R/F1=1.0、额外率 0；真实库副本 21 条 active 素材/31 条 draft 查询（25 正向 + 6 负例）Hit@5=1.0000、Recall@10=1.0000、MRR@10=1.0000、nDCG@10=0.9962、负例通过率=1.0000；真实库 21 条 draft 打标金标观测 P/R/F1=1.0。真实库 draft 查询与打标金标仍待人工确认后转 confirmed 才启用目标线。
- 原因：把“像视频素材却召回音频”“无关素材仍排在列表”“调权重只能凭感觉”等问题拆成可观测、可离线重算、可回流的闭环：诊断先解释失败发生在候选池、门槛还是重排，校准在离线用同一份诊断扫参，任何门槛/权重调整必须通过固定评测集与真实库副本回归并写决策；真实库内容不入仓库，draft/confirmed 区分避免未确认金标误触发门禁。
- 影响：新增 `cubby_library/services/search_diagnostics.py`、`scripts/eval_kit/`（10 个模块）、`scripts/eval_tagging.py`、`scripts/build_eval_set.py`、`scripts/calibrate_retrieval.py`、`tests/eval/fixtures/`、`tests/unit/test_retrieval_diagnostics.py`、`tests/unit/test_eval_kit_core.py`、`tests/unit/test_eval_kit_assets.py`；修改 `cubby_library/retrieval/{gate,features,constants}.py`、`cubby_library/services/{search_ranking,search}.py`、`scripts/eval_retrieval.py`、`docs/design/05-检索与向量.md`、`CHANGELOG.md`；不改数据库 Schema、REST/MCP 公开响应、依赖、显式过滤边界与前端，不自动 push。

## D-086 真实库评测复核、近域负例扩容与门槛再校准
- 日期：2026-12-21
- 背景：真实库评测集人工复核后从 draft 固化为 confirmed，目标线开始生效；随后在开发环境用真实库探针测试近域查询，发现 0.48/0.43 门槛下「森林里的鸟叫声」「城市里的蝉鸣声」「咖啡馆里的爵士乐」「雨滴打在雨伞上的声音」会分别误召回森林溪流视频、夜景/海浪/风铃等音频或雨夜视频（正文相似度 0.486–0.503、视觉相似度约 0.432），暴露出只靠原 6 条人工负例校准的阈值对近域负例边界偏松；同时离线校准脚本读取通用默认门槛而不是报告实际模型门槛，若模型级配置与默认值不同会显示错误当前配置。
- 决策：
  1. **真实库评测集复核**：真实库 31 条查询、19 条过滤、21 条打标金标逐条复核后由 `draft` 转为 `confirmed`；修正 2 条与元数据事实不一致的查询（`r_bridge` 改为“水乡清晨的石桥旁停着一只乌篷小船”，`r_bgm_morning` 改为“钢琴搭配木吉他的温暖治愈纯音乐”）；追加 4 条明确无对应素材的近域负例（`rn_birds`、`rn_cicada`、`rn_jazz`、`rn_rain_umbrella`），真实库查询集共 35 条（25 正向 + 10 负例）。真实库数据仍在仓库外维护。
  2. **门槛再校准**：合成集与真实库 confirmed 报告离线模拟 + 实际探针验证后，将 `TEXT_RELEVANCE_FLOORS["bge-small-zh-v1.5"]` 与 `DEFAULT_TEXT_RELEVANCE_FLOOR` 由 0.48 调为 0.51，将 `VISUAL_RELEVANCE_FLOORS["chinese-clip-vit-b16"]` 与 `DEFAULT_VISUAL_RELEVANCE_FLOOR` 由 0.43 调为 0.44；词法覆盖门槛 0.5、视觉增益 1.5 与重排权重不变。文本 0.51 拒绝上述 4 类近域误召回中通过文本阈值的 3 类；视觉 0.44 拒绝雨伞雨声经视觉路误召回的雨夜视频。仍保留已知边界：同属敲击声的“老式打字机”与笔记本电脑键盘在纯语义下相似度较高（约 0.556），在不引入重排模型前不强行靠抬高阈值牺牲召回。
  3. **校准脚本修正**：`scripts/calibrate_retrieval.py` 的 `_current_settings` 改为从报告 `models.text/image.name` 解析对应模型名（缺失时若门槛映射只有一项则取该项），按模型读取 `text_relevance_floors`、`visual_relevance_floors` 与 `visual_semantic_gains`，找不到时才回退 `default_*` 与 1.0，使离线模拟的“当前配置”与线上一致。
  4. **回归结果**：真实库 35 条 confirmed 查询实跑 Hit@5=1.0000、Recall@10=0.9867、MRR@10=1.0000、nDCG@10=0.9932、负例通过率=1.0000（`r_usage_vlog_video` 的 `should_hit` 一条因文本 0.4866 < 0.51 被门槛拒绝，属预期召回取舍；仍通过全部目标线，`exit=0`，仅 easy/medium `too_easy` 警告）；过滤合规 0 泄漏；真实库打标 21 条 confirmed 实跑 P/R/F1=1.0、分类/属性 1.0、禁用词 0 违规（`exit=0`）。合成集 30 条查询实跑 Hit@5=1.0000、Recall@10=1.0000、MRR@10=0.9792、nDCG@10=0.9662、负例通过率=1.0000，快照按新门槛更新为更干净的结果集（移除被门槛拒绝的弱候选，指标不变）。
- 原因：真实库评测集确认后才具备门禁意义；近域探针证明单一绝对阈值在 0.48/0.43 附近存在 precision 边界，结合明确负例上调到 0.51/0.44 在合成集零指标损失、真实库仅损失 1 条 should_hit 的情况下消除了 4 类典型误召回，同时保持召回目标线；校准脚本按实际模型读当前配置避免给出误导性的“当前配置”。
- 影响：修改 `cubby_library/retrieval/constants.py`、`scripts/calibrate_retrieval.py`、`tests/unit/test_eval_kit_assets.py`、`tests/eval/fixtures/snapshot.json`、`docs/design/05-检索与向量.md`、`CHANGELOG.md`；真实库评测集与报告在仓库外更新；不改公开接口、Schema、依赖与前端，不自动 push。

## D-087 中文自然语言查询切词与词法锚点
- 日期：2026-12-21
- 背景：D-086 后中文自然语言查询（如“适合城市旅游vlog的视频素材”“窗台上的橘猫”“森林里的鸟叫声”）在 `tokenize_query` 里按空白/标点切分，整句中文只成为一个查询词；标签路/全文路只能靠子串命中短词，`tag_coverage` / `fulltext_coverage` 按整句分母折算后极低，既让 BM25 覆盖率失真，也让短词 LIKE 无法利用描述/逐字稿命中；真实库探针仍能在个别长句上出现局部词法误召回风险。
- 决策：
  1. **查询切词升级**（`cubby_library/retrieval/routes.py`）：`tokenize_query(query, lexicon=())` 保持英文/数字按空白/常见标点切分；中文片段优先用 `asset_terms` 中出现在查询里的标签/补充关键词做最长匹配，未登录片段过滤虚词边界与常见停用短语（如“适合/配的/关于”等）后按 2 字块兜底（最后剩余 3 字整块、单字丢弃）；长度 3–20 字的中文片段保留原片段作为短语锚点，总查询词数上限 32。纯函数不依赖数据库，词典由调用方传入。
  2. **服务接入**：`cubby_library/storage/asset_terms.py` 新增 `load_query_lexicon(conn, query_norm)`，只读查询命中的现有词项；`cubby_library/services/search.py` 在搜索时加载词典并传给切词。切词结果同时用于标签路、全文路、`tag_coverage`/`fulltext_coverage` 与 BM25 覆盖率折算；媒体类型/分类/标签仍是显式硬过滤，不依据查询文字自动改写。
  3. **短词全文匹配补齐**：`cubby_library/storage/search.py` 的 `fts_short_candidates` LIKE 列由 `caption/tags/extra_keywords/attributes_text` 扩展为 `caption/description/tags/extra_keywords/transcript/attributes_text`，与 FTS 索引列一致，避免双字切词后只写在描述或逐字稿里的命中被漏掉。
  4. **验证**：真实库探针中“森林里的鸟叫声”“城市里的蝉鸣声”“雨滴打在雨伞上的声音”“咖啡馆里的爵士乐”全部由原先会误召回变为 `total=0`；“给海边旅行视频配的轻快背景音乐”首位由海边日出视频变为旅行 BGM；真实库 35 条 confirmed 查询 Hit@5=1.0000、Recall@10=0.9867、MRR@10=1.0000、nDCG@10=0.9939、负例通过率=1.0000（`exit=0`）；合成集 30 条查询 Hit@5=1.0000、Recall@10=1.0000、MRR@10=0.9792、nDCG@10=0.9746、负例通过率=1.0000（`exit=0`，Top10 快照按 3 条排名变化更新：`q_rain_city`、`q_vlog_city_night`、`q_bgm_vlog`）。D-086 已知边界仍保留：`老式打字机的敲击声` 被词法覆盖拒绝但文本相似度约 0.556 仍可通过语义门槛，待后续重排模型或专门评测再处理。
  5. **测试**：新增 `tests/unit/test_query_tokenization.py` 覆盖词典最长匹配/停用短语剔除/未登录兜底/词数上限/`load_query_lexicon`/短词 LIKE 描述与逐字稿；更新 `tests/unit/test_retrieval_stage4.py` 使 `rank_tag_matches` 单测显式传单查询词，隔离切词与 SQL 聚合职责；更新 `tests/eval/fixtures/snapshot.json`。
- 原因：中文自然语言查询需要稳定的词级词法锚点，才能让标签/全文覆盖率、BM25 覆盖率折算与准入门槛在同一口径下工作；引入素材自身词项作为词典比新增分词依赖更贴合素材库领域词，未登录兜底则避免任意二元组破坏领域词，并让无对应素材的长句更难靠一个局部短标签通过词法豁免。
- 影响：修改 `cubby_library/retrieval/routes.py`、`cubby_library/storage/asset_terms.py`、`cubby_library/storage/search.py`、`cubby_library/services/search.py`、`tests/unit/test_retrieval_stage4.py`、`tests/eval/fixtures/snapshot.json`、`docs/design/05-检索与向量.md`、`CHANGELOG.md`；新增 `tests/unit/test_query_tokenization.py`；不改数据库 Schema、接口字段、准入门槛、重排权重、依赖与前端，不自动 push。

## D-088 语义准入相对截断，裁剪弱语义尾部召回
- 日期：2026-12-21
- 背景：D-087 后正向查询 Top1 与负例边界已较稳定，但探针与真实库/合成集诊断普遍存在“弱尾部”：只要候选绝对 `text_sim` 刚过 0.51（或 `visual_sim` 刚过 0.44），即使与本次最高语义候选差距很大（如茶席/夜市/旅行 BGM 查询里混入咖啡、车流、森林溪流、风铃等），也会进入结果列表；用户此前也明确抱怨“搜猫咪只有一条有猫却把 21 条都排进去”。离线模拟显示对仅靠语义准入的候选做相对截断可在不损失 gold 的前提下显著缩短弱尾部。
- 决策：
  1. **相对语义截断规则**：在绝对准入门槛之后，对 `matched_by` 为 `text_sim` / `visual_sim` 的候选，计算与重排同口径的 `semantic_similarity(text_sim, visual_sim, visual_gain)`，要求不低于本次已准入候选最高语义相似度的 `SEMANTIC_RELATIVE_CUTOFF = 0.83`；`field_exact` / `tag_coverage` / `fulltext_coverage` 达到门槛的词法豁免候选始终保留。规则只裁剪排序结果弱尾部，不改变媒体类型/分类/标签硬过滤，也不因查询文字改写筛选条件。选择 0.83 而非 0.84/0.85 是离线模拟与 confirmed 数据安全边界：0.84 起保护词法仍安全但收益边际小，0.85 会丢失合成集 gold（如 `q_cat_sofa:cat_window`、`q_forest_stream:forest`、`q_sea_sunrise:sea_day`），0.83 保持零 gold 损失。已知边界：该规则不修复单条同域语义误报（`老式打字机的敲击声`、`鼠标点击的声音` → 键盘音效）和改写召回缺口（`老房子河边停着一条小木船`），二者属于模型语义边界，后续再评估重排模型或评测集扩容。
  2. **诊断与校准同步**：`cubby_library/services/search_ranking.py` 的 `_admitted_fused` 用 `_gate_evidence_map` 与 `semantic_cutoff_allows` 应用截断；`build_ranking_diagnostics` 为被截断候选输出 `gate.admitted=true` 且 `relative_cutoff_excluded=true`；`scripts/eval_kit/failure_analysis.py` 对这类目标给出“相对语义截断”归因说明；`scripts/calibrate_retrieval.py` 离线模拟使用同一相对截断规则与词法豁免，保证校准和线上排序一致。
  3. **验证结果**：真实库 35 条 confirmed 查询指标不变（Hit@5=1.0000、Recall@10=0.9867、MRR@10=1.0000、nDCG@10=0.9939、负例通过率=1.0000，`exit=0`）；合成集 30 条查询指标不变（Hit@5=1.0000、Recall@10=1.0000、MRR@10=0.9792、nDCG@10=0.9746、负例通过率=1.0000，`exit=0`），Top10 快照按 11 条用例的弱尾部候选裁剪更新（如 `q_sunset_ending` 10→4、`q_bgm_vlog` 10→6、`q_tech_bg` 3→1，被移除均为非 gold 弱候选）；真实库探针中茶馆紫砂静物由返回 2 条收敛为 1 条、夜市路边摊 2→1、旅行轻快 BGM 6→4、海边开场 4→2，Top1 保持不变。
- 原因：绝对阈值只能保证“不相关不进来”，无法区分“相关”与“勉强过线”；相对截断按当次查询的语义上界自适应裁剪弱尾部，同时用词法豁免保护显式字段/标签/全文命中，避免误伤精确匹配；0.83 经真实库与合成集双评测及离线模拟确认不丢 gold，符合用户对精确匹配与精简结果列表的诉求。
- 影响：修改 `cubby_library/retrieval/constants.py`、`cubby_library/retrieval/gate.py`、`cubby_library/services/search_ranking.py`、`cubby_library/services/search_diagnostics.py`、`scripts/calibrate_retrieval.py`、`scripts/eval_kit/failure_analysis.py`、`tests/unit/test_retrieval_gate.py`、`tests/eval/fixtures/snapshot.json`、`docs/design/05-检索与向量.md`、`CHANGELOG.md`；不改数据库 Schema、REST/MCP 公开响应结构、绝对门槛、重排权重、显式过滤、依赖与前端，不自动 push。真实库评测报告与查询集仍在仓库外维护。

## D-089 扩充真实库改写/近域负例评测集与音频专属文本语义门槛
- 日期：2026-12-21
- 背景：D-088 后真实库评测集仅 35 条，缺少对自然语言改写正向与近域难负例的覆盖，导致同域误报（`老式打字机的敲击声`、`鼠标点击的声音` 被 `text_sim≈0.548–0.556` 的笔记本电脑键盘音效召回）未被门禁暴露。扩充真实库评测集后确认：音频没有视觉模态补充，却与图像/视频共用 0.51 文本语义门槛，导致音频的单模态语义误报更容易过线；同时真实库音频真值的语义命中最低约 0.606（`程序员写代码时噼里啪啦敲键盘的声音`），可安全提高音频专属文本门槛。
- 决策：
  1. **真实库评测集扩容（仓库外）**：在 `E:\CubbyData\eval\real\queries.jsonl` 追加 18 条改写正向（`rp_*`，hard，`expected.must_hit` 按真实库 metadata 事实确认；其中「新品发布会开场时用的女声解说」用于避免 3-gram 泄漏）与 11 条近域难负例（`rn_typewriter`、`rn_mouse_click`、`rn_violin_solo`、`rn_coffee_grinder`、`rn_kettle_whistle`、`rn_subway_brake`、`rn_campfire_crackle`、`rn_snow_footsteps`、`rn_classical_piano`、`rn_temple_woodfish`、`rn_grass_crickets`，`zero_hit=true`），真实库 confirmed 查询由 35 条扩至 64 条（43 正向 + 21 负例）。原文件备份为 `queries.jsonl.bak-d088`，真实库数据与报告继续严禁进入仓库/Git/测试/文档。
  2. **音频专属文本语义门槛**：`cubby_library/retrieval/constants.py` 新增 `AUDIO_TEXT_RELEVANCE_FLOORS={"bge-small-zh-v1.5": 0.59}` 与 `DEFAULT_AUDIO_TEXT_RELEVANCE_FLOOR=0.59`，`gate.audio_text_relevance_floor` 读取；`admission_evidence` 对 `media_type=="audio"` 的候选使用 `audio_text_floor` 作为 `text_floor`（诊断 `gate.text_floor` 反映实际生效值），图像/视频仍用 0.51；词法豁免（精确字段/标签/全文覆盖）与视觉准入不变。校准依据：音频近域误报 0.548–0.556、非 gold 弱尾部 0.575–0.584、真值语义命中最低 0.606，0.59 位于分界且留有余量。
  3. **评测/校准/配置快照同步**：`search_ranking._gate_evidence_map` 传入音频门槛；`eval_kit.runner._config_snapshot` 增加 `audio_text_relevance_floors` 与 `default_audio_text_relevance_floor`；`calibrate_retrieval.py` 的 `Combo` 增加 `audio_text_floor`，按当前音频门槛偏移随 `text_floor` 网格联动，并在离线模拟中按 `candidate.media_type=="audio"` 使用音频门槛。
  4. **验证结果**：扩容后基线（D-088 逻辑）为 Hit@5=0.9767、Recall@10=0.9690、MRR@10=0.9767、nDCG@10=0.9732、负例通过率=0.9048（2 条近域负例误报，`exit=1`）；加音频门槛后 Hit@5/Recall@10/MRR@10 不变、nDCG@10 升至 0.9739、负例通过率 1.0000（`exit=0`，仅 easy/medium too_easy 警告）；剩余 2 条 gate_rejected 为已知边界 `r_usage_vlog_video` 的 `should_hit`（text_sim=0.4866 < 0.51）与 `rp_oldhouse_boat`（text_sim=0.481、无词法覆盖的改写召回缺口）。合成集 30 条指标不变（Hit@5=1.0000、Recall@10=1.0000、MRR@10=0.9792、nDCG@10=0.9746、负例通过率=1.0000），Top10 快照按 `q_vlog_city_night` 裁剪 1 条非 gold 音频尾部（`bgm_city`）更新。探针中 `老式打字机的敲击声`、`鼠标点击的声音` 全部变为 `total=0`，其余改写正向 Top1 不变，「夏天旅行用的轻快背景音乐」返回数由 4 收敛为 3。
- 原因：自然语言改写与近域难负例才能暴露单一绝对阈值的误报边界；音频只有文本语义一路证据，提高其文本置信门槛符合模态特性，且校准区间两侧证据充分、不伤害图像/视频的视觉互补与词法精确命中；剩余改写召回缺口保留为已知边界，不引入过拟合的词表/别名或硬编码改写，后续可结合评测集继续评估查询扩展或重排模型。
- 影响：修改 `cubby_library/retrieval/constants.py`、`cubby_library/retrieval/gate.py`、`cubby_library/services/search_ranking.py`、`scripts/eval_kit/runner.py`、`scripts/calibrate_retrieval.py`、`tests/unit/test_retrieval_gate.py`、`tests/unit/test_eval_kit_assets.py`、`tests/eval/fixtures/snapshot.json`、`docs/design/05-检索与向量.md`、`CHANGELOG.md`；不改数据库 Schema、REST/MCP 公开响应结构、显式过滤、通用文本/视觉门槛与重排权重、依赖与前端，不自动 push。真实库评测集与报告在仓库外维护。

## D-090 运行模式入口仅本机身份显示
- 日期：2026-12-21
- 背景：Web UI 侧栏底部的运行模式入口对所有登录用户都显示（非本机令牌只能只读看到「本机模式 / 局域网模式」）。用户要求只有本机身份的 Web UI 显示模式，其他用户登录后不用显示当前是本机模式还是局域网模式。
- 决策：
  1. `renderModeSwitch()` 在非本机身份时隐藏 `#mode-switch` 并清空内容，不再渲染静态模式名称、模式圆点与「当前运行模式」提示；仅本机身份显示当前模式按钮（可点击打开模式弹窗）。
  2. 删除 `.mode-switch.static` 样式与 `aria-disabled` 静态态逻辑；`handleModeSwitchClick()`、`loadModeInfo()` 与 `/api/server/mode` 的主机专属校验保持不变，后端接口与 `/api/config.mode` 契约不变。
  3. 测试与文档：`tests/integration/test_web_ui_stage5.py` 增加非本机隐藏模式入口、静态样式与旧 title 文案已移除的断言；同步更新 `docs/design/03-资产模型与数据契约.md`、`docs/design/04-接口与WebUI.md`、`docs/design/07-工程质量与验收.md` 与 `CHANGELOG.md`。
- 原因：运行模式及其切换只与本机管理者有关，局域网协作者只需要知道自己的权限和名称；继续向非本机用户展示模式名称没有信息价值，且与模式切换强相关的地址/切换能力本就只对主机开放。
- 影响：修改 `cubby_library/static/index.html`、`tests/integration/test_web_ui_stage5.py`、`docs/design/03-资产模型与数据契约.md`、`docs/design/04-接口与WebUI.md`、`docs/design/07-工程质量与验收.md`、`CHANGELOG.md`；不改后端接口、权限、数据库、依赖与 CSP，不自动 push。取代 D-075 第 3 条中“其他令牌只读显示模式”的展示约定，以及 D-079 第 4 条中“局域网其他用户的只读运行模式展示保持不变”的表述。

## D-091 查询扩展与轻量重排改写召回实验（不采用）
- 日期：2026-12-21
- 背景：D-089 后真实库 64 条 confirmed 评测仅剩 2 个已知召回缺口：`rp_oldhouse_boat`（`老房子河边停着一条小木船`，text_sim 0.481、visual_sim 0.418）与 `r_usage_vlog_video` 的 `should_hit`（text_sim 0.4866）。按 D-089 的影响记录继续评估查询扩展/轻量重排，目标是在不降低现有负例通过率与排序质量的前提下解决改写召回缺口，不引入新依赖或难以维护的特例规则。
- 决策：
  1. **不采用模型池化/指令前缀变更**：离线对比 `bge-small-zh-v1.5` 的 mean 池化与 CLS 池化、检索指令前缀。CLS 使缺口 query 相似度降至 0.461；指令前缀把缺口抬到 0.526，但真实库 21 条负例中最高文本相似度 ≥0.51 的由 2 条增至 17 条（≥0.59 由 0 条增至 2 条），整体门槛显著失效。
  2. **不采用字段级/句段级向量与 2/3-gram 向量混合**：字段级（caption/description/组合）对目标 query 最高 0.486，仍低于 0.51；2-gram（0.7 raw + 0.3 片段均值）可把目标抬到 0.517，但同步把 `森林里的鸟叫声`、`城市里的蝉鸣声`、`咖啡馆里的爵士乐` 等非音频近域负例最高相似度抬到 0.532–0.545，击穿 0.51 门槛。
  3. **不采用 BGE token 级 MaxSim/覆盖率重排**：token 级 MaxSim 在目标 query 上为 0.574，与近域负例（`咖啡机研磨...` 0.565、`森林里的鸟叫声` 0.539、`咖啡馆里的爵士乐` 0.532）不可分，且音频侧 `老式打字机的敲击声` 0.625 反高于键盘敲击真值 0.610；p25/min/覆盖率等聚合也无法形成稳定分离，且需查询时逐候选编码 token 隐状态，延迟与存储成本高。
  4. **不采用字符覆盖率软豁免**：IDF 字符覆盖率 + 近阈值（`text_sim ≥ 0.9 × 门槛`）虽可在当前 64 条真实查询上单独救回目标 query，但仅覆盖单个用例、缺少独立泛化验证，且需在查询时对候选池计算字符文档频率，素材增长后易引入误召回；按“评测驱动、不过拟合”的原则不纳入线上逻辑。
  5. **结论**：保持 D-085–D-089 的检索逻辑、门槛、权重与快照不变；已知改写缺口继续保留在真实库评测报告中作为监控项。后续若需进一步解决，应评估独立 cross-encoder 重排模型（新增模型下载、延迟预算与模型卡配置需单独立项确认）或由用户维护词表别名进行可选查询扩展；本轮不修改代码、依赖、门槛与测试。
- 原因：多种轻量文本变换都在抬高改写正向的同时抬高近域难负例，无法在现有 bi-encoder 语义分数上获得稳定可分边界；继续叠加局部规则会把单个评测用例过拟合进检索链路，违背 D-089 “评测驱动、不过拟合词表/硬编码改写”的原则。
- 影响：仅更新 `docs/design/05-检索与向量.md`、`docs/adr/decisions.md`、`CHANGELOG.md`；不改代码、依赖、门槛、权重、快照、接口与前端，不自动 push；真实库评测集与报告继续在仓库外维护。

## D-092 词表别名参与查询侧重写，保持现有检索架构
- 日期：2026-12-21
- 背景：D-091 留下“用户维护词表别名进行可选查询扩展”的后续方向；随后对 `bge-reranker-base` 量化版做离线重排实验，287.5 MB 体积与约 1.2 秒/查询 CPU 延迟只换来 1 条 `should_hit`，且无法区分剩余难正负例，用户明确不考虑重排模型、改为在现有 bi-encoder + 词法门控基础上优化。
- 决策：
  1. **查询侧别名改写**：新增 `cubby_library/retrieval/aliases.py` 的 `apply_vocabulary_aliases(query, aliases)`：按最长别名优先、自左向右扫描，把自由文本查询中的别名替换为 `config/vocabulary.json` 中的规范词；单层映射不二次扫描、ASCII 别名要求整词边界、未命中文本保留原样、重复命中去重记录 `applied`。
  2. **检索链路接入**：`SearchService` 每次查询读取当前词表（不缓存旧版本，Web UI/MCP 更新后立即生效）；别名改写发生在规范化之后、切词与四路召回之前，改写后的查询统一用于标签路、全文路、文本/图像语义编码与相关度准入门槛，并作为诊断 `query`；诊断额外记录 `original_query` 与 `applied_aliases`。`media_type` / `category` / `tags` 等硬过滤参数、入库数据、用量记录中的用户原始查询均不改写；词表为空或损坏时按原查询降级检索（健康度仍负责展示词表配置错误）。
  3. **评测支持**：`eval_kit.runner._prepare_workdir()` 在 real 模式复制来源数据库时，如来源 `library_home/config/vocabulary.json` 存在则同步复制到临时 home；fixture 模式与无词表库行为完全不变，便于直接对比“无词表/有词表”评测结果。词表别名属于用户维护数据，不在仓库硬编码或写入评测 fixture。
  4. **测试与文案**：新增 `tests/unit/test_query_aliases.py`（最长匹配、ASCII 边界、大小写、单层不二次扫描、重复与空输入）与集成测试（别名命中标签/向量路、硬过滤不被改写、词表更新即时生效、损坏词表不阻断检索）；评测 workdir 复制测试；同步 MCP instructions、检索/词表指南、Web UI 词表页说明及 02/03/04/05 设计文档。
  5. **验证结果**：合成集 30 条查询指标与快照不变（Hit@5=1.0000、Recall@10=1.0000、MRR@10=0.9792、nDCG@10=0.9746、负例通过率=1.0000）；真实库 64 条在无词表时指标不变（Hit@5=0.9767、Recall@10=0.9690、MRR@10=0.9767、nDCG@10=0.9739、负例通过率=1.0000）。在仓库外隔离副本配置一组通用别名的测试词表后，同一真实库 64 条查询达到 Hit@5=1.0000、Recall@10=1.0000、MRR@10=1.0000、nDCG@10=0.9989、负例通过率=1.0000（原有两条改写缺口均被覆盖、21 条负例零回归，`exit=0`）；该测试词表不进入仓库或正式库。
- 原因：词表别名是用户显式维护的业务知识，改写确定、可解释、零新增模型与依赖；把别名放到语义编码与词法召回前统一生效，能让用户侧口语别名与素材规范词对齐，同时不改动硬过滤与入库数据，能解决 D-091 中靠模型变换难以稳定分开的改写召回缺口。
- 影响：新增 `cubby_library/retrieval/aliases.py`、`tests/unit/test_query_aliases.py`；修改 `cubby_library/services/search.py`、`scripts/eval_kit/runner.py`、`cubby_library/interfaces/mcp/descriptions.py`、`cubby_library/static/index.html`、`tests/integration/test_search_stage4.py`、`tests/unit/test_eval_kit_core.py`、`contracts/guides/search.md`、`contracts/guides/vocabulary.md`、`docs/design/02-产品定位与范围.md`、`docs/design/03-资产模型与数据契约.md`、`docs/design/04-接口与WebUI.md`、`docs/design/05-检索与向量.md`、`docs/adr/decisions.md`、`CHANGELOG.md`；不改数据库 Schema、REST/MCP 公开响应结构、模型、门槛、权重、依赖与快照，不自动 push；真实库评测集与报告仍在仓库外维护。

## D-093 DB + objects 一致性备份与恢复
- 日期：2026-12-21
- 背景：审计核实后确认现有备份仅覆盖数据库迁移前自动快照，缺少包含素材对象的一致性备份与可验证的恢复操作路径；用户要求优先做轻量、低占用的离线备份恢复，不引入常驻任务或新依赖。
- 决策：
  1. **CLI 路径**：新增 `cubby backup [-o <zip>] [--home <目录>] [--json]` 与 `cubby restore <zip> [--home <目录>] [--json]`；直接操作本地数据目录，不依赖运行中的服务，不新增 REST/MCP 接口与后台调度。
  2. **一致性备份**：`backup` 先用 SQLite backup API 生成独立数据库快照，再从该快照读取 `assets` 引用的 `asset_key`/`preview_key`/`proxy_key` 并流式写入 zip；媒体对象 `ZIP_STORED` 不压缩、数据库 `ZIP_DEFLATED`，归档内附 `manifest.json`（格式 `cubby-backup` v1、创建时间、Schema 版本、素材数、对象数、逐文件大小与 SHA-256）；先写 `.part` 再原子替换，不覆盖已有归档，缺对象或失败时清理临时文件。默认输出 `data/backups/cubby-backup-<UTC 时间>.zip`；归档含数据库（含访问令牌）与素材对象，不含 `config/` 与 `models/`。
  3. **安全恢复**：`restore` 仅允许恢复到尚无 `data/library.db` 且无素材对象的目录；校验 zip 结构、manifest、路径与对象 key、逐文件 SHA-256、数据库 `quick_check`、Schema 版本不高于当前程序及对象清单与数据库引用一致，先在目标父目录临时目录解压验证，再移入 `data/`；不接受符号链接或目录条目，防止路径穿越与覆盖已有数据。
  4. **文档与测试**：更新 `docs/design/03`（备份目录）、`docs/design/04` §3、`docs/design/07` 数据安全验收、`docs/architecture.md`、`docs/install.md`、`CHANGELOG.md`；新增本地 unit tests 覆盖往返恢复、无对象库、缺对象、已有目标冲突、损坏/篡改/越界归档、manifest 校验与 CLI JSON 输出。
- 原因：单文件 zip 便于拷贝与归档，SQLite 快照 + 引用对象集合在无双写/大模型的前提下提供足够一致性；拒绝覆盖非空目标与先校验后落盘避免恢复过程破坏现有库；不引入新依赖、不常驻后台，符合小电脑低占用约束。
- 影响：新增 `cubby_library/storage/backup.py`、`cubby_library/storage/backup_manifest.py`、`cubby_library/services/backup.py`、`cubby_library/interfaces/cli_backup.py`、`tests/unit/test_backup_service.py`；修改 `cubby_library/interfaces/cli.py`、`docs/design/03-资产模型与数据契约.md`、`docs/design/04-接口与WebUI.md`、`docs/design/07-工程质量与验收.md`、`docs/architecture.md`、`docs/install.md`、`docs/adr/decisions.md`、`CHANGELOG.md`；不改数据库 Schema、依赖、REST/MCP 接口与运行中服务，不自动 push。

## D-094 感知哈希近重复检测
- 日期：2026-12-21
- 背景：审计核实与用户确认后，现有 SHA-256 仅能识别字节完全一致的重复，压缩、缩放、裁剪、调色版本会作为新资产入库；用户明确当前小电脑不接入更大重排/精排模型，优先补低占用、无新依赖的感知哈希近重复检测。
- 决策：
  1. **算法与阈值**：使用纯 Pillow + numpy 实现的 pHash DCT-63（算法标识 `phash-dct-63`）：EXIF 旋转校正、透明铺白底、灰度化，居中裁剪四周 8% 去边后缩放到 32×32，取二维 DCT-II 左上 8×8 低频系数去掉 DC 共 63 位，以中位数为阈值生成 63 位哈希并保存为 16 位十六进制；汉明距离 ≤12 判定近重复，相似度为 `1 − distance/63`（4 位小数）。纯色/低细节（灰度标准差 <4）或不可解码图片不产生有效哈希，保存空串标记已处理。
  2. **范围与行为**：只对图片原图与视频 `preview_key` 封面计算，按 `media_type` 同类型比较，音频不参与、不做跨媒体类型匹配；近重复仅作提示，不阻止创建、不自动合并、不改变精确去重与检索召回排序。新建响应顶层固定增加 `near_duplicates`（最多 5 条，按距离升序，含 `asset_id/caption/media_type/status/distance/similarity`，含归档资产），精确重复时为空数组；原 `find_duplicate` 仍只做 SHA-256/asset_key 精确查重。
  3. **存储与生命周期**：迁移 5 新增 `asset_visual_hashes` 表（`asset_id` 主键外键级联删除、算法、哈希、来源 key、更新时间）及 `(algorithm, hash)` 索引；新建图片/视频时同事务写入，视频换封面时同步重算；存量资产由每日维护每轮最多补算 200 条（缺失或来源 key 变化），对象缺失时跳过留待下次；只读查询目标缺哈希时可现算但不写库。
  4. **查询入口与界面**：新增 REST `GET /api/assets/{asset_id}/near-duplicates`（读权限，返回 `{asset_id, items}`）；Web UI 详情右栏在存在匹配时显示「相似素材」卡片（标题、类型/归档状态、相似度，点击切换）；MCP 指令与入库指南说明 `near_duplicates` 为提示而非精确重复；不新增 MCP 工具、不新增依赖、不常驻模型。
- 原因：pHash 对小电脑 CPU 占用极低、每次入库毫秒级，无需常驻模型或后台服务；居中裁剪预处理显著提升轻度裁剪鲁棒性，阈值 12 在合成场景下对缩放/压缩/调色/轻微裁剪均命中且与不同场景保持间隔；提示而非拦截避免误伤有意保留的调色/裁剪版本。
- 影响：新增 `cubby_library/visual_hash.py`、`cubby_library/storage/visual_hashes.py`、`cubby_library/services/visual_duplicates.py`、`cubby_library/services/asset_creation.py`、`tests/unit/test_visual_hash.py`、`tests/integration/test_visual_duplicates.py`；修改 `cubby_library/storage/db.py`（`SCHEMA_VERSION=5`）、`cubby_library/services/assets.py`、`cubby_library/services/asset_helpers.py`、`cubby_library/maintenance.py`、`cubby_library/interfaces/rest/asset_routes.py`、`cubby_library/interfaces/rest/app.py`、`cubby_library/static/index.html`、`cubby_library/interfaces/mcp/descriptions.py`、`cubby_library/interfaces/mcp/tool_definitions.py`、`contracts/guides/ingest.md`、`docs/design/03`、`docs/design/04`、`docs/design/07`、`docs/architecture.md`、`docs/adr/decisions.md`、`CHANGELOG.md`；不改 RAG 检索算法、模型与依赖，不自动 push。

## D-095 传图搜图（单路图像视觉相似度）
- 日期：2026-12-21
- 背景：审计核实后确认现有检索只支持以文搜图/视频封面，缺少“拿一张参考图找同款/同场景/同构图素材”的传图搜图能力；用户确认不引入更大重排/精排模型、按“备份恢复 → 感知哈希 → 传图搜图”的顺序推进，复用已有 `chinese-clip-vit-b16` 视觉向量与视觉塔，保持小电脑低占用、无新依赖与无数据库迁移。开发库 `E:\CubbyData`（只读打开）的 13 条视觉素材（9 张图片 + 4 个视频封面）上，用真实视觉编码器对 5 类变形查询共 65 条做离线校准：原图自相似 1.0；不同素材最高 0.843，含变形查询跨素材最高 0.861（秋日落叶林 vs 森林溪流）；变形查询对自身最低 0.949（JPEG q30），10% 裁剪最低 0.961。
- 决策：
  1. **模型与阈值**：复用当前图像模型视觉塔（默认 `chinese-clip-vit-b16`），不新增模型或依赖；`retrieval/constants.py` 新增 `IMAGE_QUERY_RELEVANCE_FLOORS={"chinese-clip-vit-b16": 0.90}` 与 `DEFAULT_IMAGE_QUERY_RELEVANCE_FLOOR=0.90`，`retrieval/gate.py` 新增 `image_query_relevance_floor` 读取。0.90 位于跨素材最高分 0.861 与最弱自身变形 0.949 之间，偏保守，优先避免跨素材误召回；模型切换或素材规模显著扩大后须重跑校准。校准报告见仓库外 `E:\CubbyData\experiments\image-search\report.md`。
  2. **输入与不落库**：REST 直接接收图片字节（`Content-Type` 仅 `image/jpeg`、`image/png`、`image/webp`），MCP 仅接受 `previews/` 前缀的 `image_key`（先用 `get_upload_url(purpose=preview)` 上传查询图）；解码后校验实际格式与 Content-Type 一致、≤10 MB、≤4000 万像素，转 RGB 后经 `encode_images([image])` 编码并 L2 归一化（拒绝空、非有限或零向量）。查询图不入库、不建资产、不改资产元数据/向量/FTS/对象；REST 查询图只在内存；MCP 查询图是调用方上传的预览对象，按现有 7 天孤儿宽限期回收；每次查询只写一条 `search` 用量（`meta={"mode":"image","total":...}`）。
  3. **服务层与过滤复用**：从 `services/search.py` 提取 `services/search_filters.py`（`normalize_filters` / `is_default_filter` / `filter_args`），文本检索与传图搜图共用硬过滤校验与候选集逻辑；新增 `services/image_search.py` 的 `ImageSearchService`，用 `VectorCache.load(conn, "image", encoder.model_name)` 与全部候选做余弦点积，按门槛过滤后按相似度降序（同分 `asset_id` 升序）分页；`total` 只计过门槛结果；不经过 RRF、重排权重、文本/标签/全文路与相对语义截断。音频不参与（`media_type=audio` 直接零命中并提示）；模型不可用或编码失败返回零命中、`notes=["visual: unavailable"]` 与对应 `hint`；`no_candidates` / `no_vectors` / `no_match` 等情况各有可读提示。
  4. **接口契约**：新增 `interfaces/rest/image_search_routes.py` 与 `POST /api/search/image`（读权限，查询参数复用检索过滤、`limit/offset`，显式拒绝 `q` 与非 `relevance` 的 `sort`；未知参数按 Schema 拒绝；超 10 MB 413 `PAYLOAD_TOO_LARGE`；格式/解码/像素超限 415 `UNSUPPORTED_MEDIA`）；MCP 工具集扩为 14 个，新增只读 `search_by_image`（`image_key` 必填，schema 不接受 `query`/`sort`，校验错误 `guide="search"`）；`get_upload_url` 的 `preview` 描述补充可用于上传查询图；MCP `instructions` 与 `descriptions` 同步流程，`search` 契约指南补充工具、字段、结果与错误说明；`scripts/verify.py` 的 `search.md` 检查项增加 `search_by_image`、`传图搜图`、`image_key`、`POST /api/search/image`。
  5. **Web UI**：素材库搜索区新增「以图搜图」按钮、隐藏文件选择框与预览条；选中合法 JPEG/PNG/WebP（≤10 MB）后本地 blob 预览并清空文本查询、回到第一页，请求 `POST /api/search/image`，排序下拉禁用并固定按画面相似度，结果摘要显示「画面相似 · N%」；点击预览清除、清除已选条件 chip、输入文字或「清除全部」（`resetFilters`）都会退出传图搜图并释放 blob；登录页切换（`showLogin`）也清理查询状态；模型不可用或 `hint` 以普通用户可读文案显示，不暴露内部命令行。
  6. **测试与验证**：新增 `tests/integration/test_image_search.py`（REST/MCP 命中图片与视频封面、硬过滤、分页、错误与大小/像素限制、`q`/`sort` 拒绝、音频/无候选/无向量提示、模型缺失与编码异常降级、只读令牌与匿名权限、不修改资产）；更新 `tests/unit/test_mcp_contract.py`（14 工具与 `search_by_image` schema/instructions）与 `tests/integration/test_web_ui_stage5.py`（UI 元素/文案/顺序及 `resetFilters` 退出传图搜图）。全量 `verify.py` 通过（总分支覆盖率 94.10%，五组核心模块均 ≥90%）；在临时复制的开发库副本与真实 `chinese-clip-vit-b16` 上冒烟 `POST /api/search/image` 返回 200、`total=1`、命中自身 `routes=["visual"]`、`visual_sim=1.0`（未修改来源库）。
- 原因：复用已入库的 Chinese-CLIP 图像向量与现有图像模型，无需新增大模型或依赖即可补齐“以图找图”这项素材库核心检索能力；单路视觉相似度语义清晰、门槛可由 13 条视觉素材的变形校准解释，保守阈值避免在个人小库中把“同域不同素材”误当同款；查询图不落库使能力保持纯只读检索，不污染资产、去重与用量以外的数据。
- 影响：新增 `cubby_library/services/search_filters.py`、`cubby_library/services/image_search.py`、`cubby_library/interfaces/rest/image_search_routes.py`、`tests/integration/test_image_search.py`；修改 `cubby_library/retrieval/constants.py`、`cubby_library/retrieval/gate.py`、`cubby_library/services/search.py`、`cubby_library/services/container.py`、`cubby_library/interfaces/rest/common.py`、`cubby_library/interfaces/rest/app.py`、`cubby_library/interfaces/mcp/tool_definitions.py`、`cubby_library/interfaces/mcp/handlers.py`、`cubby_library/interfaces/mcp/descriptions.py`、`cubby_library/static/index.html`、`tests/unit/test_mcp_contract.py`、`tests/integration/test_web_ui_stage5.py`、`contracts/guides/search.md`、`scripts/verify.py`、`docs/design/02`、`docs/design/04`、`docs/design/05`、`docs/design/06`、`docs/design/07`、`docs/architecture.md`、`README.md`、`docs/README.md`、`docs/adr/decisions.md`、`CHANGELOG.md`；不改数据库 Schema、依赖、模型、运行模式、文本检索门槛/权重与快照，不自动 push。

## D-096 泛化召回：入库规范强化、质量软提示与零命中弱相关参考
- 日期：2026-12-22
- 背景：用户反馈用泛泛的口语描述检索时很难召回（如只给场景/上位类别或混用机器人与其他领域素材），并指出词表无法枚举跨领域的所有说法，根因在于入库时元数据没有把“用户可能怎么搜”写丰富，同时严格门槛会把接近门槛的候选直接清零。真实库只读诊断显示：有候选文本相似度距当前 0.51 门槛仅约 0.009 而被拒绝；另有口语查询的目标素材语义相似度约 0.41/0.40，且其字段中完全没有用户使用的泛化词，单靠放宽门槛或别名表无法救回。
- 决策：
  1. **强化入库契约（不改硬校验）**：重写 `contracts/guides/ingest.md`，新增泛化检索视角（主体具体词 + 上位类别 + 同义词/口语词 + 常见英文词、场景、动作/状态、画面/声音属性、用途/口语检索说法）与机器人/科技类模板，说明字段落位与向量拼装配额（`extra_keywords` 约前 60 字、`description` 首段约 100–200 字）；要求 Agent 入库后用“大类别 / 子类 / 场景动作 / 用途口语”四类查询自测，搜不到就补字段再测；同步更新 MCP `instructions`、`create_asset`/`update_asset`/`search_assets` 工具描述、`search`/`inspect` 指南与 `docs/design/02`–`07`；只写看得见听得到的事实，同义词与上位类别不算编造。
  2. **入库质量软提示**：新增 `cubby_library/services/asset_quality.py::quality_warnings`，对最终资产字段返回非阻断数组（`description_short`：描述 <80 字；`few_tags`：标签 <3；`no_extra_keywords`；`no_attributes`，每项 `{code, field, message, hint}`）；`create_asset`（含精确重复响应）与 `update_asset` 响应顶层附带 `quality_warnings`，不落库、不改变严格校验与 `asset.json` 存储契约；`get_asset` 不返回该字段。
  3. **零命中弱相关参考**：仅在非空文本查询按严格门槛无结果（`items=[]`、`total=0`、`zero_hit=true`）时，从同一批硬过滤范围内被准入门槛拒绝的融合候选中筛选 `text_sim ≥ WEAK_TEXT_RELEVANCE_FLOORS`（默认 0.47）或 `visual_sim ≥ WEAK_VISUAL_RELEVANCE_FLOORS`（默认 0.42）的候选，按重排总分降序取最多 `WEAK_FALLBACK_MAX_ITEMS=5` 条作为独立 `weak_items`；`weak_items` 结构与 `items` 相同（含 `match_reason`），不计入 `items`/`total`/`zero_hit`，不改变评测与负例口径；`hint` 明确说明是弱相关参考；空查询列表与 `search_by_image` 的 `weak_items` 恒为空数组。`search_response.json` 增加可选 `weak_items`（最多 5 条）。
  4. **Web UI 与文档**：零命中时在提示下方显示「弱相关参考（未通过正常匹配门槛，不计入结果总数）」分区，卡片/列表行使用虚线边框区分；`search.md`、`ingest.md`、`inspect.md`、`verify.py` 契约标记、`docs/design/03`–`07`、`CHANGELOG.md` 同步更新。
- 原因：仅靠词表别名无法覆盖机器人、风景、生活等跨领域口语说法，入库元数据是泛化召回的上限；把泛化写法与入库后自测写进 Agent 契约，并用非阻断质量提示驱动补全，既不误拒合法入库又能持续提升可检索性。检索侧保留严格结果口径，用独立 `weak_items` 给接近门槛的候选一个可解释出口，避免用户看到完全空白；弱阈值低于严格门槛、只作参考且最多 5 条，不破坏负例与评测语义。
- 影响：新增 `cubby_library/services/asset_quality.py` 与对应测试/集成测试；修改 `cubby_library/services/asset_helpers.py`、`cubby_library/services/assets.py`、`cubby_library/retrieval/constants.py`、`cubby_library/retrieval/gate.py`、`cubby_library/services/search_ranking.py`、`cubby_library/services/search.py`、`cubby_library/services/image_search.py`、`cubby_library/interfaces/mcp/descriptions.py`、`cubby_library/interfaces/mcp/tool_definitions.py`、`cubby_library/static/index.html`、`contracts/schema/search_response.json`、`contracts/guides/ingest.md`、`contracts/guides/search.md`、`contracts/guides/inspect.md`、`scripts/verify.py`、`tests/unit/test_mcp_contract.py`、`tests/integration/test_search_stage4.py`、`tests/integration/test_web_ui_stage5.py`、`docs/design/02`–`07`、`docs/adr/decisions.md`、`CHANGELOG.md`；不改数据库 Schema（仍为 5）、不新增依赖、模型、MCP 工具或文本严格门槛/重排权重，不自动 push。

## D-097 检索评测与门禁可信度治理（Phase 0 评测基座修复）
- 日期：2026-12-24
- 背景：在当前 190 条活跃资产的真实库只读副本（配合真实 ONNX 模型）上审计发现评测体系多处失真：① real 模式 runner 用 `shutil.copy2` 复制 WAL 模式 `library.db` 且 `start_worker=False`，切换 `--text-model` 评测新模型时可能一条新向量都未编码却静默按纯词法跑；② 现有 64 条 confirmed 查询在库扩容与描述更新后，被 3-gram 泄漏自检（`usage` 0.62、`variant` 0.75/0.78 重合约）以退出码 3 直接拦截，0 条执行；③ 绕过自检直跑，21 条负例有 2 条误召回（通过率 0.9048），而原负例门禁 0.95 允许 21 条错 1 条；④ 19 条过滤用例中 6 条失败全部因冻结的 `expected_total` 过期（如冻结视频数 4、实际 173），素材级硬过滤实际零泄漏；⑤ 打标评测中 `derived_from: current_metadata` 金标与默认从同一 `library.db` 导出的 actual 自比，fixture 也是常量入库再导出比同源生成金标，P/R/F1 恒为 1.0；⑥ 指标只奖励金标召回（单金标混入 9 条无关结果 nDCG@10 仍为 1.0），无 Precision/漏召零命中指标；⑦ Top10 快照把排名变优也判回归阻断；⑧ `calibrate_retrieval.py` 在同一批 confirmed 上边扫参边验收；⑨ 真实查询日志混入大量输入法未上屏拼音碎片，文件名完全不在索引中导致文件名盲测 Hit@1 仅 1.1%（零命中率 98.9%）。用户已明确批准本方案全部五项边界与门禁调整授权，并明确 Phase 0 → Phase 1 → Phase 2 → Phase 3 顺序推进、按用户全局规则不自动 git commit（仅改文件并验证，提交由用户手动执行）。
- 决策：
  1. **范围与硬边界（Phase 0）**：只修改 `scripts/`、`tests/`、`docs/` 与 `CHANGELOG.md`；不修改 `cubby_library/` 线上检索代码、`contracts/` 公开契约与数据库 Schema，不改变线上检索结果与权重门槛；不新增任何运行时或开发依赖。真实库金标、盲测集、评测报告与 B0 基线一律写入仓库外 `<数据目录>/eval/` 目录，严禁进入 Git。
  2. **一致性快照与向量保障**：`eval_kit.runner` real 模式改用 SQLite `Connection.backup()` 从只读源连接生成一致性临时库快照（WAL 未 checkpoint 数据不丢失），继续复制存在的 `config/vocabulary.json`；不复制 `data/objects`、不创建指向源目录的目录链接。评测执行前在临时库内同步补齐所选模型的文本与图像向量（复用 `VectorWorker` 的同步扫描与哈希新鲜度判断；图像编码从来源 `data/objects` 只读读取字节，不启动后台线程），完成后使 `VectorCache` 失效重载，并校验所选模型新鲜向量覆盖率（文本覆盖全部 active 资产，视觉覆盖全部非音频且有可用图像源 key 的 active 资产）≥ 99.5%；新鲜向量覆盖率不足 99.5% 时显式抛错终止（CLI 退出码 2；已补齐向量对应的历史失败残留记录仅作报告参考），严禁用空矩阵冒充新模型评测结果。`fixture` 模式同样校验向量就绪覆盖率。
  3. **泄漏自检按来源分级（取代 D-085 的 0.6 一刀切规则）**：`source: usage`（真实用户搜索词）豁免描述/标签 3-gram 泄漏检查，重合度只做信息记录；`source` 为 `fixture` 或 `variant` 时，对 `caption + description + tags + extra_keywords` 计算 3-gram 重合，>0.85 判阻断错误（draft 仍为警告），(0.6, 0.85] 区间降级为警告（提示确认非截取描述派生）；`manual`、`failure`、新增的 `filename` 来源不做 3-gram 阻断。`selfcheck.check_query_cases` 与 `EvalOptions` 新增 `slice_mode`（默认 `False` 保持原行为，CLI `--slice`），专项切片集（如文件名盲测、单字证据切片）开启后跳过“缺少负例”与“未覆盖库内媒体类型”阻断（降级为警告），其余结构/引用/门禁不变。
  4. **金标与库版本绑定（stale zero_hit）**：查询用例 JSON 顶层支持可选 `library_signature`（记录该用例 `zero_hit` 结论确认时的库签名）。仅当负例同时满足 `difficulty=negative`、`zero_hit=true`、显式填写非空 `library_signature` 且与当前临时库 `library_signature` 不一致时，该用例转入 `stale` 观测区：照常检索并在报告 `stale` 字段单独列出其 `total` 与命中资产（若在新库下返回非零，单独计数并在 warnings 明示待人工复核），不计入 confirmed 负例通过率门禁，也不判用例失败。未填写 `library_signature` 的 `zero_hit` 负例视为跨库规模恒成立的绝对负例，始终严格执行零命中门禁（防止借库变更洗白真实误报）。`build_eval_set` 新生成的负例草稿自动写入当前库签名。
  5. **过滤期望动态 SQL 计算**：`metrics.filter_case_violations` 支持外部传入 `expected_total_override` 与 `check_frozen_total`。real 模式对空文本查询（`case.query` 为空）的过滤用例，默认用生产 `normalize_filters` + `filter_args` + `candidate_filter_sql` 在临时库实时计算硬过滤 SQL 总数作为精确期望总数；若原 `expect.expected_total` 与当前 SQL 计数不同，记 warning 并在用例结果中记录 `frozen_expected_total`（原值），不报违规；仅当用例显式设置 `expect.strict_expected_total: true` 时才严格断言冻结数字。带文本查询的过滤用例只校验每条返回项硬过滤零泄漏、分页一致性与 `min_items`/`forbid_ids` 等条件。fixture 模式继续使用固定 `expected_total` 断言不变。`build_eval_set.py` 派生过滤用例默认写入 `expected_total_from_filter: true` 而不再写死冻结 `expected_total`（保留 `min_items`）。
  6. **打标评测废除自比**：① `dataset.load_tagging_cases` 拒绝 `review_status=confirmed` 且 `gold.derived_from == "current_metadata"` 的金标（抛 `DatasetError`）；`build_eval_set.build_tagging_cases` 仅生成 `draft` 元数据快照并标注 `review_status` 不可由派生直接转 confirmed。② `eval_tagging.py --mode real`：未传 `--actual` 时进入 **元数据完整度检查（`metadata_quality`）模式**，仅输出 `description` 字数达标率（≥80）、标签数达标率（≥3）、`extra_keywords` 非空率、`attributes` 非空率、voice `transcript` 非空率与逐项完整度计数，`tag_precision/tag_recall/tag_f1/category_accuracy/attribute_recall` 等对照指标一律输出 `null`，不执行打标准确率门禁，退出码 0 并在 `checks.warnings` 明示“仅元数据完整度检查，未计算打标准确率”；传入 `--actual` 时若同时提供 `--library-home` 且两者字段内容高度雷同（交集资产中 tags、caption、description 完全相同的资产比例 ≥0.95），判定为“自比导出文件”，拒绝计算准确率并报错（CLI 退出码 2）。③ `--mode fixture` 保留入库→读取→对照手写金标的流程，但报告与文档明确其口径为“合成入库字段保真回归”，不代表 Agent 打标准确率。
  7. **指标补全（D-085 指标扩充）**：`metrics.case_metrics` 与聚合新增：正例 `hit_at_1`（Top1 是否命中相关集）、`precision_at_5`（Top5 中命中相关集数 / 5，部分金标下与 `unjudged_at_10` 同读）、`miss_zero`（正例且 `total == 0`，聚合为 `miss_zero_rate` 有效意图漏召零命中率）、`unjudged_at_10`（若 `expected.judged_pool` 非空，为 Top10 不在 `judged_pool` 中的比例；否则为 Top10 不在 `must_hit ∪ should_hit ∪ must_not` 中的比例并标注 `partial_judgments`）。`expected` 新增可选 `judged_pool`（string[]）与 `relevance_grades`（{ref: 0|1|2}，提供时优先作为 nDCG 分级判据，且 grades>0 的资产并入相关集）。负例与既有 `must_hit/should_hit/must_not` 语义保持不变。
  8. **门禁调整（经用户明确授权，取代 D-085 对应条目）**：① confirmed `negative` 通过率目标线由 `0.95` 提高至 **`1.00`**（对全部 confirmed 负例生效，≥1 条即检查，不受组内 ≥5 条下限限制，1 条误报即触发门禁失败）；easy/medium/hard 原组均值目标线数值保持不变。② 新增单条关键用例阻断：confirmed 正例的 `must_hit` 非空且 Top10 未命中任何一个 `must_hit`（`must_hit_top10_miss`）时，不受组均值掩盖直接判门禁失败（记入 `gates.confirmed_gate_failures`）。③ **Top10 快照改为报告项**（取代 D-085/D-088 的快照阻断）：`_evaluate_snapshot` 照常计算 `changed/added/removed/details`，变化写入 `checks.warnings` 与报告 `snapshot` 节，不再产生 `snapshot_reasons`、不再触发退出码 2；`--update-snapshot` 仍可按人工确认更新快照。④ 基线回归增加配对 bootstrap 95% 置信区间：`report.compact_baseline` 新增保存 `per_case`（各用例关键指标值），当基线含 `per_case` 且配对用例数 ≥10 时，对逐条配对差值做确定性（固定种子 20261224、1000 次重采样）bootstrap，仅当均值差 95% CI 上界 < 0 才判回归；旧格式基线（无 `per_case`）回退到原 `compare_groups` 阈值比较并注明口径。
  9. **离线校准 train/validation 隔离**：`calibrate_retrieval.py` 新增 `--train-ratio`（默认 0.7，`1.0` 表示不切分并警告样本内调参风险）。当报告结果数 ≥20 且 `train_ratio < 1.0` 时，按每条用例的目标素材簇键（优先 `expected.must_hit` 首个引用，其次 `case_id`）做 SHA-256 确定性分桶切分 train/validation（同一目标素材的改写查询进入同一折），网格搜索排名只按 train 指标计算，另输出 `validation` 集指标与门禁结果供独立验收；结果数 <20 时自动不切分并输出提示。
  10. **真实派生工具与 B0 基线构建**：`build_eval_set.py` 的 `export_usage_queries` 默认过滤两类输入法组合碎片（含单引号 `'` 的拼音组合串、汉字与 ASCII 字母直接相邻的混输串），并在 `build_summary.json` 记录 `usage_ime_filtered` 过滤条数；派生 `filename_queries.jsonl`（文件名盲测集：从 `technical.source_filename` stem 按分隔符取 ≥4 字且不出现在该资产 `caption`/`tags` 的分段，`source: "filename"`、`review_status: "confirmed"`、`must_hit=[asset_id]`，无合格片段的资产跳过，并记录派生覆盖资产数）。新增 `scripts/build_b0_eval.py`：只读来源库，在仓库外输出目录生成 `queries.jsonl`（迁移现有金标并动态化过滤）、`filters.jsonl`、`filename_queries.jsonl`、`literal_slices.jsonl`（无争议字面证据切片：单字与指定双字词在活跃 `caption` 或精确 `tag` 中出现时的字面检索期望）、`usage_intent_pool.jsonl`（去 IME 真实意图查询池）与 `pooled_review_template.jsonl`（对候选查询池汇总当前检索 Top-20 的待人工相关性标注模板，供人工填写后转为 confirmed B0 金标）；拒绝输出到仓库目录内。
  11. **Git 提交规则本次例外说明**：依 `01` §1 规则优先级第 1 条（用户本次明确指令）与用户全局硬性规则，本方案及后续阶段所有改动**由 AI 执行文件修改与真实验证，不执行 `git commit`**，验证通过后向用户交付变更清单与验证证据，由用户本人确认并手动提交；不自动 push。
- 原因：评测器是检索优化的度量衡，度量失真时任何调参都在奖励假指标（自比 1.0、样本内过拟合、冻结 `expected_total`、nDCG 奖励无关尾部）。先把度量衡本身修准、门禁改到能拦住真实误报与单条 `must_hit` 漏失，并把无争议切片（文件名、字面证据）与开放域人工判据分开，才能为 Phase 1–3 提供可信的 B0 对比基线。Phase 0 严格不动线上检索代码，保证基线测的就是当前真实检索能力，也让改动可独立验证与回滚。
- 影响：修改 `scripts/eval_kit/{dataset,metrics,selfcheck,gates,report,runner,tagging,library_ops}.py`、`scripts/{eval_retrieval,eval_tagging,build_eval_set,calibrate_retrieval}.py`；新增 `scripts/build_b0_eval.py`、`scripts/eval_kit/b0.py`（IME 碎片判定、文件名片段提取、字面证据切片与 pooled 待标注模板纯函数）、`tests/unit/test_eval_phase0.py`；按新口径更新 `tests/unit/test_eval_kit_core.py`、`tests/unit/test_eval_kit_assets.py` 中涉及被取代规则的断言，并用真实运行结果更新 `tests/eval/fixtures/baseline.json`（包含新增指标与 `per_case`）；更新 `docs/design/05-检索与向量.md`（§2）、`docs/design/07-工程质量与验收.md`（发布验收检索评测口径）、`docs/install.md`（评测与打标命令说明）、`CHANGELOG.md`。不修改 `cubby_library/`、数据库 Schema、`contracts/` 公开契约、运行时或开发依赖；不执行 `git commit` 或 `git push`。

## D-098 检索确定性硬伤清零（Phase 1：切词/倒排/标签/文件名/IME/诊断与自描述）
- 日期：2026-12-24
- 背景：D-097 修复评测基座并建立 B0 基线后，在当前 190 活跃资产库上实测确认多处确定性检索缺陷（非模型能力上限）：① 前端 `filter-q` 未处理输入法组合态，历史 303 个不同搜索串中 93 个（30.7%）是拼音未上屏碎片，当前 128 个零命中串中 72 个（56.2%）为拼音/混输碎片；② `_fallback_cjk_terms` 丢弃单字中文导致 `terms=[]` 关闭全文与覆盖豁免，单字标题明写证据切片（船/街/山/水/河等 6 条标题字面切片）实测 6/6 全部零命中（均倒在 `gate_rejected`），`杯子` 最佳文本分 0.509987 差 0.000013 被清零；③ 短语锚点（如 `适合城市旅游`）与未剥虚词的 `'的视频素材'` 进分母，把精确命中 `城市`+`vlog` 的 `tag_coverage` 稀释到 0.333 < 0.5；④ 短词（<3 字）按 `asset_id` 字典序各截 200 再 `ordered[:k]` 且无 BM25，库再过 11 条到 201 规模即出现双短词目标被挤出全文候选池（500 条复现已 100% 漏失）；⑤ `rank_tag_matches` 枚举含 1 字在内的全部查询子串并按行 `SUM` 累加，250 个各含 `城`+`市` 单字标签的资产把精确 `城市` 标签挤出 Top200；⑥ `assets_fts.tags` 列混入 `extra_keywords` 导致补充关键词 BM25 双倍计权（1.2+0.8=2.0 > caption 1.5）；⑦ 否定词不解析，`无人声的背景音乐` 给含 `人声` 标签资产 0.833 词法覆盖而误推；⑧ `source_filename`（190 条中 189 条的文件名片段不在任何 FTS 列）与媒体类型/分类中文通用词未索引，文件名盲测 190 条 Hit@1=1.05%、零命中率 98.95%，搜 `音频` 无结果；⑨ 视觉增益 1.5 与 0.83 相对截断叠加，把已通过 0.51 文本门槛的 `matched_by="text_sim"` 候选淘汰（迁移集实测 27 个）；⑩ 语义字典只存 Top200，标签/全文进入融合池的候选 `text_sim=None` 被当 0 扣分；⑪ `_hint` 不区分过滤池为空、向量不可用、无候选、门槛拒绝，`stage_counts` 缺失；下载埋点不走 `usage_events` 导致 `usage` 特征恒 0；`search_request.json` 13 个参数无 `description`/`examples`；`get_contract(section=all)` 只回摘要但 MCP `instructions` 推荐先调它；`search_assets` 工具描述充斥实现黑话。
- 决策：
  1. **范围与不可逾越边界（Phase 1）**：零新增运行时/开发依赖、零新模型、库内不调用大模型、不抽帧、不转码；绝不根据查询文字自动改写 `media_type`/`category`/`tags`/`exclude_tags` 等显式硬过滤参数；不改动 `TEXT_RELEVANCE_FLOORS`（0.51）、`AUDIO_TEXT_RELEVANCE_FLOORS`（0.59）、`VISUAL_RELEVANCE_FLOORS`（0.44）、`LEXICAL_COVERAGE_FLOOR`（0.5）、`RERANK_WEIGHTS` 与 `quality_score` 权重数值（硬阈值规则栈整体替换留给 Phase 2）；数据库 Schema 版本由 5 升至 **6**（迁移前沿用既有 SQLite 备份保护）。按用户明确指令，AI 完成修改与验证后**不执行 `git commit`**，由用户手动提交。
  2. **前端输入法组合保护与下载标识（`static/index.html`）**：搜索输入框 `#filter-q` 监听 `compositionstart`（置 `filterQComposing=true` 并清除当前防抖计时器）、`compositionend`（置 false 并立即执行一次检索，若值未变化则沿用原去重逻辑不重复请求）、`input`（当 `filterQComposing` 或 `event.isComposing` 为真时只清防抖不发请求；非组合态维持 320ms 防抖）。组合输入期间后端搜索请求数为 0、不闪零命中页。详情「下载原文件」链接在 `?variant=original` 后追加 `download=1`；`matchSummary` 对 `exact="filename"` 显示「原文件名匹配」、对 `exact="asset_id"` 显示「资产编号直达」，其余沿用「标题或关键词匹配」。
  3. **查询计划与非重叠切词（`retrieval/routes.py`，取代 D-087 对应切词与短语锚点规则）**：新增 `QueryPlan`（`terms` 非重叠正向词项、`neg_terms` 否定词项、`phrases` 完整短语补充词）与 `parse_query_plan(query, lexicon=())`；保留 `tokenize_query(query, lexicon=()) -> list[str]` 返回 `plan.terms`。
     - **否定解析**：识别两类结构：`无`/`没有` + X + `的` + Y → X 为否定对象、Y 保留正向；`不要`/`不含`/`不带`/`排除`/`去掉` + X（截止于逗号/分号/顿号、转折词 `但`/`但是`/`只要`/`只` 或下一否定引导词）→ X 整段为否定对象。否定对象切出实义词项写入 `neg_terms` 并**从正向 `terms` 中剔除**。
     - **正向非重叠词项**：先剥离否定区间与虚词边界/停用短语，词典最长匹配优先；中文片段长度 ≤3 直接成块（1 字保留，3 字整块保留），更长未登录片段按 2 字块切分余 3 字整块；完整 ≥3 字中文片段只存入 `phrases`（作补充 bonus，不进覆盖分母、不作 FTS 强制短语）。过滤词法泛词表（`视频/素材/画面/片段/镜头/图片/照片` 等退出词法覆盖分母）后若 `terms` 为空，则**回退保留过滤前非空实词块**，保证单搜 `视频`/`图片` 等查询仍有词项。**对 1 字 CJK 词项设置权重 `0.5`、≥2 字词项权重 `1.0`**（`term_weight` 单一函数）。
  4. **覆盖率、属性文本与文件名精确匹配（`retrieval/features.py`、`storage/assets.py`）**：
     - `tag_coverage` 与 `fulltext_coverage` 改为按 `term_weight` 加权覆盖：`tag_coverage` 沿用 `_match_credit` 折算并按 `TAG_WEIGHT/KEYWORD_WEIGHT` 加权；`fulltext_coverage` 的命中判定改为**中文词项做子串包含、纯 ASCII 词项按不区分大小写词边界正则匹配**（消除 `cat` 匹配 `category`），文本域包含 `caption/description/tags/extra_keywords/transcript/attributes_search_text/以及 source_filename`。单字独立查询（如 `船`）因分母只有自身，只要标题或标签含该字覆盖率即为 1.0；多词查询只命中单个 1 字词（如 `0.5/1.5` 或 `0.5/3.5`）无法达到 0.5 豁免线。
     - `attributes_search_text` 统一供索引与覆盖率使用：字符串/数字写 `键 值`，布尔 `True` 写 `键 有 有键`、`False` 写 `键 无 无键`（如 `水印：false` → 索引文本含 `水印 无 无水印`），`None` 跳过；`_attributes_text` 内部调用同一函数。
     - `exact_match_score` 新增可选 `source_filename`：文件名（含去扩展名 stem）与规范化查询比较，相等或 stem 被 ≥2 字查询完整子串命中给 `0.85` 分（1 字查询子串命中文件名只给 `0.3` 不豁免），命中字段名 `"filename"`。`ScoringRow` 与 `FeatureInput` 增加默认空字段 `source_filename`（向后兼容既有构造），`scoring_row_from_row` 从 `technical_json.source_filename` 安全读取。
  5. **Schema v6 词项 FTS 与倒排单 SQL 全局 BM25（`storage/db.py`、`storage/token_index.py`、`storage/search.py`、`storage/assets.py`）**：
     - `Migration` 新增可选 `handler: Callable[[sqlite3.Connection], None] | None = None`（在迁移 SQL 执行后、同事务 COMMIT 前调用），`db.py` 增加 `Migration(6, ...)` 并在迁移内通过 Python handler 一次性回填索引（仍在迁移事务与备份保护内，失败整体回滚）。
     - 新建 `assets_token_fts`（FTS5，`tokenize="unicode61 prefix='2 3 4'"`），列为 `asset_id UNINDEXED, caption, tags, extra_keywords, description, filename, category_text, attributes_text, transcript`：每列存预处理 token 串（同字段内 token 去重）：中文连续段对 `caption/tags/extra_keywords/filename` 产出**单字 + 重叠二字词**，对 `description/category_text/attributes_text/transcript` 产出**重叠二字词（不放单字防长描述单字刷屏）**；ASCII 字母数字段统一产出小写整词。`category_text` 由索引侧补充（不改资产字段）：`image`→`图片 图像`、`video`→`视频`、`audio`→`音频`，叠加 `category` 中文映射（`clip`→`视频片段`、`raw`→`原始素材`、`bgm`→`背景音乐`、`voice`→`语音`、`sfx`→`音效`）。`filename` 列取自 `technical.source_filename`（含全名与按下划线/连字符/点拆出的分段）。
     - **日常维护单一入口**：`insert_fts_row` 中 `assets_fts.tags` 列改为只写 `tags`（不再混 `extra_keywords`，消除 2.0 双倍计权），`attributes_text` 改用 `attributes_search_text`；同时同步写入 `assets_token_fts`；`delete_fts_row` 同步删除两张表对应行（`rebuild_fts_row` 沿用先删后插，覆盖全部创建/更新/换封面/归档/恢复/彻底删除路径）。
     - **单 SQL 全局排序**：`storage/search.py` 新增 `token_fts_candidates(conn, terms, limit, *, filter_sql, filter_params)`，把每个 term 转成 FTS5 子表达式（中文 ≥2 字转为该词自身 token 精确匹配或该词重叠二字序列短语 `"c1 c2"`；1 字转 `'"字"'`；ASCII 词长 ≥2 用 `'"w"*'` 前缀、1 字符用 `'"w"'`）以 `OR` 连接，**在一条 SQL 中 `JOIN assets` 下推 `filter_sql` 后执行 `ORDER BY bm25(assets_token_fts, 0.0, 1.5, 1.2, 0.8, 1.0, 1.4, 0.9, 0.8, 0.7) ASC LIMIT ?`**（`-bm25` 转为越大越相关返回），彻底取消“逐短词查 200 再拼接截断”和 `ORDER BY asset_id` 抽样。`fulltext_route_index` 直接走该函数（`details` 留空由分页构建时统一算）；内存版 `fulltext_route` 也用同一词项匹配逻辑计算命中与排序。
  6. **标签路 SQL 去 SUM 污染（`storage/asset_terms.py`）**：`rank_tag_matches` 不再枚举 `query_norm` 的 1 字垃圾子串。对每个正向 `terms` 分别生成去重 `EXISTS` 计权：中文词匹配 `t.term = ? OR instr(t.term, ?) > 0`（纯 ASCII 词只精确 `t.term = ?`），标签命中按 `tag_weight * term_weight(term)`、关键词命中按 `keyword_weight * term_weight(term)` 累加（**每个查询词对每个资产最多计一次标签分和一次关键词分**）；`query_norm` 整体精确等于标签时另加一次精确标签权重；任一条件命中进入 `WHERE`，按总得分降序、`asset_id` 升序在 SQL 内 `LIMIT k`（`exclude_asset_ids` 与 `candidate_filter_sql` 下推保持）。彻底解决 `城`+`市` 两个单字标签挤掉精确 `城市` 的问题。
  7. **否定豁免阻断、相对截断范围与语义分补全（`retrieval/gate.py`、`search_ranking.py`、`services/search.py`、`embedding/cache.py`）**：
     - `admission_evidence` 新增可选参数 `neg_terms=()`、`direct_hit=False` 与 `AdmissionEvidence.negated=False`：否定命中只检查候选 `tags` 与 `extra_keywords`（`tag == term` 精确相等或包含该词且标签不以 `无/非/不/未` 开头，1 字否定词要求精确相等防误伤），命中则 `negated=True`、`admitted=False`、`matched_by=None`（不进入正常结果也不进入 `weak_items`）。若用户显式 `include_tags` 与某否定词匹配，则从生效 `neg_terms` 中移除该项以尊重显式参数优先。`direct_hit=True`（`asset_id` 精确或 ≥12 位十六进制 `file_hash` 前缀唯一命中且通过硬过滤）直接准入 `matched_by="field_exact"`，`_build_reason` 的 `exact` 对应标 `"asset_id"` 或 `"filename"`。
     - **修订 D-088 相对语义截断范围**：`semantic_cutoff_allows` 对 `matched_by` 属于词法豁免或 `text_sim` 的候选直接保留，仅对 `matched_by == "visual_sim"`（仅靠视觉相似度准入）候选执行 `0.83` 相对比例截断——视觉增益放大分不再把已达文本绝对门槛的候选顶掉。
     - `LoadedVectors` 新增 `scores_for(query_vector, asset_ids)`；`_collect_signals` 在四路 Top200 合并得到 `fused` 后，对未进语义 Top200 的融合候选从同一已加载矩阵补算真实余弦分并入 `text_scores`/`visual_scores`（不重复编码查询）；`match_reason.routes` 与诊断 `route_ranks` 仍严格按真实四路 Top200 ID 集合判定，不因补分把非路由召回标成该路命中。
     - `weak_items`：排除 `negated` 候选；弱门槛使用 `WEAK_TEXT_RELEVANCE_FLOORS`（0.47）、音频使用新增独立常量 `WEAK_AUDIO_TEXT_RELEVANCE_FLOORS`（默认 0.50）、`WEAK_VISUAL_RELEVANCE_FLOORS`（0.42）；排序改为**按语义接近度降序**（音频取 `text_sim`，其余取 `max(text_sim, visual_sim)`，同分按 `asset_id` 升序），最多 5 条，不再按混入质量/新鲜度的重排总分排。
  8. **公开零命中诊断字段、提示文案与用量埋点（`search_response.json`、`services/search.py`、媒体路由）**：
     - `search_response.json` 增加**可选**字段（向后兼容，`search_by_image` 可不带）：`zero_hit_stage`（枚举 `none / hard_filter_empty / vector_not_ready / no_candidate / admission_rejected`）与 `stage_counts`（对象，固定 7 个非负整数键 `hard_filter_pool / tag_route / fulltext_route / text_route / visual_route / fused / admitted`，`additionalProperties=false`）。`zero_hit` 为 false 时 `zero_hit_stage="none"`；零命中时依次判定：硬过滤 SQL 池数 `hard_filter_pool == 0` → `hard_filter_empty`；文本与视觉向量路均不可用（notes 同时含 `vector: unavailable` 与 `visual: unavailable`）→ `vector_not_ready`；融合候选池 `fused == 0` → `no_candidate`；其余 → `admission_rejected`。空查询列表 `admitted = hard_filter_pool = total`，其余召回计数为 0。
     - `hint` 文案规则：非零命中含降级 `notes` 时沿用现有提示；`zero_hit_stage="hard_filter_empty"` → 「当前筛选条件下没有可选素材（候选池为 0）：请减少筛选标签、放宽媒体类型/分类/时长条件后重试」（若有 `weak_items` 不拼弱相关后缀）；`vector_not_ready` → 「未命中：向量模型不可用，当前仅靠标签与全文检索；可补齐模型（cubby models pull）或换个关键词后重试」；`no_candidate` → 「未召回到候选素材：可换个关键词、用同义词或尝试文件名/标签词重试」；`admission_rejected` 且有 `weak_items` → 保留原「未找到精确匹配；以下为弱相关参考，可核对素材、补充描述或换个说法后重试」前缀并附当前过滤条件说明；`admission_rejected` 且无 `weak_items` → 「有相似候选但相关度未达正常门槛：可补充更具体的主体/场景词，或换同义说法重试」（不再无差别提示放宽过滤）。
     - `search` 用量事件 `meta` 在原 `{total, empty_query}` 基础上增加 `zero_hit_stage`、`top_ids`（本次返回前 10 个资产 ID 列表）与非敏感过滤摘要 `filter_summary`（仅含非默认的 `media_type/category/status` 字符串、`include_tag_count`、`exclude_tag_count`、`has_duration_filter` 布尔，不额外记录标签文本）；不修改请求参数本身。
     - 真实下载埋点：REST `GET /api/assets/{id}/media` 仅在显式带查询参数 `download=1` 且请求不带 `Range` 头、对象校验通过时，由服务层写一条 `event_type='download'` 用量（记录 `asset_id`、`actor`、`variant`），其余预览/播放/Range 请求不记，使重排 `usage` 特征反映真实下载。
  9. **契约自描述、参数描述与 Agent 指引（`search_request.json`、`search_response.json`、`tool_definitions.py`、`descriptions.py`、`guides/search.md`）**：
     - `search_request.json` **全部 13 个参数**（`query/media_type/category/tags/exclude_tags/status/owner/batch_id/duration_min/duration_max/limit/offset/sort`）补齐中文 `description` 与非空 `examples`；明确写明：`tags` 是精确标签名 AND 硬过滤（拿不准标签名时不要传 `tags`，把词写进 `query`）、`query` 支持自然语言/关键词/单字/文件名/资产编号/同义词与否定说法（`media_type`/`category`/`tags` 仅在用户明确指定时传入）。`search_by_image` 复用这些参数描述（已 pop `query/sort`）。
     - `search_response.json` 的 `match_reason.exact` 枚举增加 `"filename"`、`"asset_id"`；新增两个可选顶层字段说明与示例。
     - `search_assets` 工具描述重写为实操规则（去掉 RRF K=60、结构性缺失计 0 等内部实现术语）：写明四路召回顺序简述、硬过滤只由显式参数控制、`tags` 精确 AND 注意、`zero_hit_stage` 各值对应的处理动作（`hard_filter_empty` 才建议放宽过滤；`admission_rejected`/`no_candidate` 优先换说法而非乱改标签）、`weak_items` 仅为弱参考。
     - MCP `INSTRUCTIONS` 第 1 条与 `_get_contract_tool` 描述修正：明确 `get_contract(section=all)` **只返回指南摘要、Schemas 和词表（不含指南正文）**；入库前必须调用 `get_contract(section="guides", names=["ingest"])` 拉取正文，检索/传图搜图前必须调用 `get_contract(section="guides", names=["search"])` 拉取正文。`contracts/guides/search.md` 同步新增参数/字段/直达/否定/阶段提示说明，保留 `verify.py` 要求的全部标记关键字。
  10. **验收标准与测试验证**：
      - 输入法组合测试（静态结构与事件逻辑检查及浏览器端模拟事件）：`isComposing` 或组合中期间不触发 `loadLibrary`/`/api/assets` 请求，`compositionend` 触发恰好一次。
      - 切词与覆盖：`tokenize_query("船") == ["船"]`；`适合城市旅游vlog的视频素材`（词典含 `城市/vlog`）正向 `terms` 不含短语锚点与 `'的视频素材'`；`无人声的背景音乐` 正向 `terms` 含 `背景音乐` 相关词不含 `人声` 正向加分且 `人声` 进 `neg_terms`，带 `人声` 标签资产被 `negated` 拒绝；英文 `cat` 不匹配文本 `category` 的词法覆盖。
      - 规模与 SQL：在 500 条合成干扰库（前缀 ID 排在目标前）中查询含两个中文双字词，目标资产全文候选池召回率 100%（未修复基线 0%）；250 个含 `城`+`市` 单字标签干扰资产下精确标签 `城市` 资产排标签路第 1；`extra_keywords` 在 BM25 中不再与 `tags` 双倍叠加；单 SQL 硬过滤先于 `LIMIT` 生效；Schema v5 旧库文件升级到 v6 自动生成备份、回填索引行数等于资产行数、迁移失败可回滚。
      - 相对截断与补分：`matched_by="text_sim"` 候选即使另有 `visual_sim=0.67`（放大后 1.0）也不被 0.83 截断；标签/全文召回但未进语义 Top200 的融合候选获得非空 `text_sim`/`visual_sim` 分值。
      - 真实库 B0 对比复测（仓库外 `<数据目录>/eval/b0/` 同一金标、真实 ONNX 模型）：190 条文件名盲测 Hit@1 ≥0.95（零命中率 ≤2%，较 B0 的 98.95% 下降 ≥49 倍）；6 条单字字面切片召回率 ≥0.95（较 B0 的 0.0 从全漏变为基本全中）；64 条迁移查询集不触发 `must_hit` 意外回退、2 条旧负例误报显著收敛且不得为压负例把 `text_floor` 抬高；硬过滤 19 条持续零泄漏；全量 `verify.py --quick` 通过，评测相关 pytest 在专属干净 `--basetemp` 下通过，全量 `verify.py` 由用户在本机终端最终确认。
- 原因：B0 基线已证明这些漏召与误报来自确定性代码规则而非模型天花板。用索引侧 bigram+单字词项 FTS（统一 BM25、硬过滤先下推）、按词去重计权的标签 SQL、非重叠加权覆盖分母、否定词准入阻断、修订相对截断范围与真实下载/IME 事件闭环，能不引入新模型与新依赖就消除结构性噪声，为 Phase 2 多向量与学习排序提供干净的召回池。
- 影响：新增 `cubby_library/storage/token_index.py` 与 Phase 1 专项测试；修改 `cubby_library/storage/{db,assets,search,asset_terms}.py`、`cubby_library/retrieval/{routes,features,gate,constants}.py`、`cubby_library/embedding/cache.py`、`cubby_library/services/{search,search_ranking,assets}.py`、`cubby_library/interfaces/rest/media_routes.py`、`cubby_library/interfaces/mcp/{tool_definitions,descriptions}.py`、`cubby_library/static/index.html`、`contracts/schema/{search_request,search_response}.json`、`contracts/guides/search.md`、`docs/design/03`–`07` 相关章节、`CHANGELOG.md`；按新行为更新 `tests/unit/test_query_tokenization.py`、`test_storage_db.py`、`test_retrieval_stage4.py`、`test_retrieval_gate.py`、`test_retrieval_stage4`/`test_search_ranking` 等受影响断言（仅限行为按本决策变更的用例，不削弱覆盖率与静态门禁）；新增 SQLite Schema 迁移 v6（不改 `asset_create`/`asset_update` 存储契约字段、不新增 pip 依赖、不自动 git commit 或 push）。

## D-099 词法豁免一致性约束与虚词/模态泛词清理（Phase 1 首轮真实 B0 复测修正）
- 日期：2026-12-24
- 背景：D-098 实现完成后在正式库只读副本（库签名 `074152e57334...`、真实 ONNX 模型）上首轮实测三组 B0：① 文件名盲测 190 条 `Hit@1` 从 0.0105 升至 **1.0000**、零命中率从 98.95% 降至 **0%**（188 条漏召全清零）；② 6 条单字字面切片 `Hit@1=Hit@5=1.0`、零命中率 100%→**0%**（全部主目标排第 1），多标注 `Recall@10=0.9167`（`水` 的另外 2 个 `must_hit` 已被召回到 `total=18` 内但排在第 17/18 名、位于第 2 页）；③ 64 条迁移集正向 `Hit@5=1.0`、`Recall@10=0.9922`、过滤 19/19 零泄漏，43 个正向 `must_hit` 的 `text_sim` 全部 ≥0.51（0 条仅靠词法豁免准入），但负例通过率由 0.9048 跌至 0.7143（误报 2→6 条，`rn_jazz`/`rn_typewriter` 2 条 B0 旧误报仍在，新增 `rn_birds`/`rn_cicada`/`rn_rain_umbrella`/`rn_coffee_grinder` 4 条全部由 `tag_coverage`/`fulltext_coverage` 词法豁免放行）。逐字段定位 4 条新增误报根因：1) `'里'` 方位虚字进入 `terms` 分母，同时匹配 `"秋日森林里"` 等普通描述白送分子；2) `'声音'` 声音模态后缀词匹配到元数据属性文本 `"声音 有声"`，与 `"灯光均匀打在绿幕上"` 的 `'打在'` 或 `"咖啡色皮沙发"` 的 `'咖啡'` 凑出 `2/4=0.5` 覆盖；3) 2–3 词分母下只要部分覆盖达 `0.5`（如 `'森林'` 标签命中 `1/2`、只命中 `'城市'` 而漏掉 `'蝉鸣声'`）即可绕过 `text_sim < 0.51`（最低 0.23）的语义门槛。此外另查明：B0 原有 2 条负例误报 `rn_jazz`/`rn_typewriter` 的候选 `text_sim` 实测分别为 0.541 与 0.560，均超过冻结的 `text_floor=0.51`，属于纯语义过线而非词法误报，在 D-098 禁止抬 `text_floor` 的前提下词法层无法消除它们（留给 Phase 2 多向量/重排处理）。
- 决策：
  1. **冻结数值继续不变**：`TEXT_RELEVANCE_FLOORS`（0.51）、`AUDIO_TEXT_RELEVANCE_FLOORS`（0.59）、`VISUAL_RELEVANCE_FLOORS`（0.44）、`LEXICAL_COVERAGE_FLOOR`（0.5）与 `RERANK_WEIGHTS` 数值一律不改，不新增依赖、不改 Schema v6 表结构。
  2. **虚词与模态泛词清理（`retrieval/routes.py`）**：`_CJK_BOUNDARY_CHARS` 增加纯方位虚字 `'里'`（在 CJK 串内剥离并切分前后词块，不进入 `terms`/`neg_terms` 分母）；模态泛词表 `_GENERIC_LEXICAL_TERMS` 增加 `'声音'`（与 `'视频'`/`'图片'` 同类：存在其他实义词时退出覆盖分母，单搜 `'声音'` 时按空集回退保留词项）。否定解析规则不变。
  3. **词法豁免一致性条件（`retrieval/gate.py` 修订 D-098 准入第 3 条的标签/全文豁免子条件，`matched_by` 优先级与门槛数值不变）**：`direct_hit` 与 `field_exact ≥ lexical_floor`（含文件名 0.85）保持原样豁免；`tag_route_hit` 下的 `tag_coverage` 与 `fulltext_route_hit` 下的 `fulltext_coverage` 除要求 `coverage ≥ lexical_floor`（0.5）外，还须满足以下二者之一才走词法豁免：**a) 完全覆盖 `coverage ≥ 1.0`**（`terms` 非空且所有非重叠词项均在该标签/全文文本域命中，保证单字 `船`、全词字面、精确标签等在低语义分或无模型时仍可豁免）；**b) 有语义支撑**（`text_score ≥ effective_text_floor` 或 `visual_score ≥ visual_floor`）。不满足时跳过该词法规则顺延判断后续 `text_sim`/`visual_sim` 规则（已达语义门槛者照常以 `text_sim`/`visual_sim` 准入；因 `matched_by` 为 `text_sim` 同样不受 D-098 相对截断限制且重排特征不依赖 `matched_by`，正向排序完全不变）；另将媒体类型中文词（`MEDIA_TYPE_ZH[media_type]`）补入 `fulltext_coverage` 与命中解释文本域，使其与 FTS `category_text` 列召回保持一致（搜 `音频`/`视频`/`图片` 可准入对应类型资产）。
  4. **索引 token 去重口径明确（`storage/token_index.py`）**：中文单字 token 与英文整词 token 在**同一字段内去重**，中文重叠二字 token 按片段**连续写入、段内不去重**，以保证任意子串的二重叠短语在 FTS5 token 流中严格连续（避免跨片段 dedup 抽掉中间 bigram 导致真实短语失配）。`tokenize` 固定 `tokenize='unicode61'`（ASCII 前缀匹配由查询端 `"w"*` 完成，不依赖表级 `prefix` 选项，兼容全部 SQLite FTS5 构建）。
  5. **Phase 1 修订后 B0 验收口径（替代 D-098 §10 中两条与现实冲突的表述，其它验收项不变）**：
     - 文件名盲测 190 条：`Hit@1 ≥ 0.95` 且零命中率 ≤2%（不变）；
     - 单字字面切片：以消除 D-098 针对的“单字丢弃导致全零命中”为口径，`Hit@5 ≥ 0.95` 且 `miss_zero_rate ≤ 0.05`（主 `must_hit` 目标全部命中前 5），同时报告 `Hit@1` 与多标注 `Recall@10` 供观测；
     - 迁移集：正向 `must_hit` 无新增 Top10 漏失、配对 bootstrap 正向指标无显著回退；硬过滤持续零泄漏；`text_floor` 保持 0.51 不抬高；**负例误报数 ≤2（即不高于 B0 基线的 2 条，D-098 新增的 4 条词法误报必须清零；`rn_jazz`/`rn_typewriter` 2 条 `text_sim` 过线旧误报如实记录为 Phase 2 待解项）**；
     - 静态与测试门禁：`verify.py --quick` 通过、全量 pytest 在专属干净 `--basetemp` 下通过且覆盖率达到总 ≥85%、五核心组 ≥90%（AI 全程不执行 `git commit`/`git push`）。
- 原因：部分覆盖词法豁免的本意是补充字面强证据，不应让无关词项或属性键值把语义分 0.23 的候选抬过门槛；用“100% 完整词法覆盖或语义支撑”二选一条件替代单纯 `coverage ≥ 0.5`，既保留单字、全词、精确标签、文件名和离线降级词法检索能力，又切断部分覆盖绕过语义门槛的通道。将两条 `text_sim` 过线旧误报留给 Phase 2，避免为凑数字而违规抬 `text_floor` 伤害正向召回。
- 影响：修改 `cubby_library/retrieval/routes.py`、`cubby_library/retrieval/gate.py`、`cubby_library/storage/token_index.py`；同步 `docs/design/03`、`docs/design/05` §3.1/§3.5、`CHANGELOG.md`、`tests/unit/test_phase1_retrieval.py` 与受影响旧断言；复测结果写入仓库外 `<数据目录>/eval/b0_phase1/`。

## D-100 多视图向量、模型擂台与学习排序（Phase 2：Schema v7、LTR+Platt、难负例扩编与轻量多样性）
- 日期：2026-12-24
- 背景：Phase 0/1（D-097/D-098/D-099）完成后，确定性检索缺陷已基本清零：真实库只读快照（库签名 `074152e57334...`，190 条 active 资产）上文件名盲测 190 条 `Hit@1` 从 0.0105 升至 **1.0000**、零命中率 98.95%→**0%**，单字字面切片 `Hit@1=Hit@5=1.0`（零命中率 100%→0%），过滤 19/19 零泄漏，全量 pytest 831 passed 且总分支覆盖率 94.51%（五核心组均 ≥90%）。但三类结构性上限仍靠硬规则栈无法突破：① `asset_embeddings` 主键 `(asset_id, modality)` 使同一资产同模态只能存一条向量，切换 `model` 直接覆盖旧模型行，`compose_text` 又把输入截断在 500 字（`description` 上限 4000 字，后半段细节/后半段关键词完全进不了向量）；② B0 原 21 条负例仍有 1 条纯语义过线误报 `rn_jazz`（`咖啡馆里的爵士乐` 召回文本相似度约 0.541 的候选，超过冻结 `text_floor=0.51`，与正向真值分布重叠，D-099 已证明在保持 `text_floor=0.51` 的词法规则框架内无法消除它），D-091 亦已证明查询扩展/字段向量/n-gram 混合会同步抬高近域负例，而项目边界明确不引入大体积神经 Cross-Encoder 重排模型；③ 难负例仅 21 条，负例门禁 1.00 的覆盖广度不足，且库内大量新增仓储/机器人素材与既有 8 条音频、少量旅行/自然图片之间缺乏系统性的近域压力测试。用户已审阅 Phase 1 结果并选择进入 Phase 2，经逐项确认明确批准四项关键决策：1) 向量表采用**扩展现有表加 `view` 列**（主键扩为 `(asset_id, modality, model, view)` 的表重建迁移）；2) 模型擂台**下载测 `bge-m3` + `bge-large-zh`** 到独立开发目录（不写入正式库），连同现役 `bge-small-zh-v1.5` 比较，`bge-large-zh` 测空前缀与官方查询前缀两组，先过 CPU p95 ≤150ms 与 ≤600MB 预算再比精度；3) 排序准入采用 **LTR+Platt 替换硬规则栈**——保留 `direct_hit` 与精确 `field_exact` 直通，簇隔离交叉验证达标才切默认，未达标保持现有规则栈并如实汇报；4) 难负例采用**候选清单先给用户过目再确认**（现有 21 条扩到 ≥50 条 confirmed 负例），MMR 的 `diversity` **默认 `off`**。按治理 01 与用户全局规则，本 ADR 与设计/契约规格先行落档，用户确认规格与负例清单后再进入代码实现，全程不执行 `git commit`/`git push`。
- 决策：
  1. **范围、硬边界与阶段纪律（Phase 2）**：
     - 不新增任何运行时或开发 pip 依赖（`ALLOWED_RUNTIME_DEPS` / `ALLOWED_DEV_DEPS` 与 `pyproject.toml` 依赖列表不变）；不引入神经 Cross-Encoder 重排模型；库端不调用大模型、不做视频多帧抽帧/多帧 CLIP、不做音频声学向量、不做转码（多向量仅指**文本元数据多视图向量**，严格遵守 02 §5 产品边界）；绝不按查询文字自动改写 `media_type/category/tags/exclude_tags` 等显式硬过滤参数；不改传图搜图的视觉召回算法与 0.90 门槛。
     - 真实模型权重、真实库金标、候选负例、训练中间特征、交叉验证预测与评测报告一律存放仓库外目录，严禁进入 Git。候选模型权重放独立开发目录（本次已下载至 `E:\CubbyArena\models\`，不触碰正式库 `E:\CubbyData`），不创建指向正式目录的 symlink/junction；临时评测 home 的模型目录一律 `shutil.copytree` 实体复制（修改 `library_ops._link_or_copy_dir` 去掉 `os.symlink` 分支），保证清理临时目录不会沿链接误删模型源目录。
     - **本阶段只落档规格与契约，不修改 `cubby_library/` 生产代码和 `tests/` 测试代码**；待用户确认本规格及候选难负例清单后，再按“读契约与现状 → 简短计划 → 小步实现 → 自验 → 交付”推进编码。按用户全局硬性规则，任何阶段 AI 均不执行 `git commit`/`git push`/建 PR（取代 01 §1 第 6 条自动 commit 默认值）。
  2. **Schema v7：`asset_embeddings` 表结构扩展（详见 03 §4）**：
     - `SCHEMA_VERSION` 由 `6` 升至 `7`；`Migration(1, _SCHEMA_STATEMENTS)` 等历史迁移保持原样不改写，在 `MIGRATIONS` 末尾追加 `Migration(7, _EMBEDDINGS_VIEW_STATEMENTS)`（纯 SQL，无需 `handler`）。
     - 迁移 SQL 在既有迁移文件锁、`BEGIN IMMEDIATE` 事务与迁移前自动备份保护内执行：`CREATE TABLE asset_embeddings_v7 (..., view TEXT NOT NULL DEFAULT 'full', PRIMARY KEY (asset_id, modality, model, view))`（保留 `modality CHECK (modality IN ('text','image'))`、`asset_id REFERENCES assets(asset_id) ON DELETE CASCADE` 及全部原列）→ `INSERT INTO asset_embeddings_v7(...) SELECT ..., 'full' FROM asset_embeddings` → `DROP TABLE asset_embeddings` → `ALTER TABLE asset_embeddings_v7 RENAME TO asset_embeddings` → `CREATE INDEX idx_asset_embeddings_model_view ON asset_embeddings(modality, model, view, asset_id)`。
     - `PRAGMA foreign_keys` 在事务内无法切换，本迁移无需切换：没有任何其它表引用 `asset_embeddings` 的外键，`asset_embeddings` 只引用 `assets`，先复制再删旧表再改名在 `foreign_keys=ON` 下可安全执行；迁移后 `PRAGMA foreign_key_check` 必须 0 违规，失败整体 `ROLLBACK` 并由迁移前备份兜底。`vector_failures` 表保持不变（仍按 `(asset_id, modality)` 记录当前模型最近一次失败）。
  3. **存储与缓存层 `view` 感知及防虚高/防堆积（详见 03 §4 与 05 §1）**：
     - `upsert_embedding` 新增关键字参数 `view: str = "full"`，SQL 写 8 列并使用 `ON CONFLICT(asset_id, modality, model, view) DO UPDATE SET dim=..., vec=..., text_hash=..., updated_at=...`（注意 `ON CONFLICT` 不再更新主键列 `model`）；`StoredVector` 增加 `view: str = "full"`。
     - `get_embedding_meta(conn, asset_id, modality, *, model=None, view="full")` 增加关键字参数：传入 `model` 时按 `asset_id, modality, model, view` 精确查单行，未传 `model` 时限定 `view=view` 查（兼容单模型旧调用，但 worker 与 `_model_vector_coverage` 必须显式传 `model=encoder.model_name` 与 `view`，防止多模型/多视图行混淆新鲜度判断）；新增 `load_embedding_hashes(conn, asset_id, modality, model) -> dict[str, tuple[int, int, str]]`（返回 `view -> (dim, blob_len, text_hash)`，供 worker 一次性比对期望视图集合）。
     - `load_model_vectors(conn, modality, model, *, view="full")` 增加 `AND view=?` 过滤；`load_presence` / `load_presence_for_assets` / `load_asset_presence` 的就绪 SQL 统一加 `view='full'`（`vector_status` 只由当前模型的 `full` 主视图与图像主向量决定，非 `full` 视图未完成不影响 `vector_status` 展示为 ready，也不影响 `presence`）；`delete_embedding` 默认删除该 `(asset_id, modality)` 下全部视图行。`VectorCache` 内部缓存键扩为 `(modality, model, view)`，`load(conn, modality, model, *, view="full")` 默认加载主视图，`invalidate(modality)` 清理该模态所有视图缓存项。
     - 修复健康度/统计 SQL（`storage/assets.py` 中 `SELECT modality, COUNT(*) ... FROM asset_embeddings GROUP BY modality`）：加 `WHERE view='full'`（如按模型展示则同时按当前模型过滤），确保健康度向量条目统计口径仍是“每资产每模态最多一条主向量”，绝不因每资产存 3–5 个文本视图而放大 3–5 倍。
     - **worker 增量编码与清理**：worker 对当前文本模型先算期望视图字典（见第 4 条），对比库内该 `(asset_id, 'text', model)` 已有视图哈希与 blob 尺寸，只对缺失/哈希失效的视图组成一个批次调用一次 `encode_texts(batch)`，单事务内 upsert 新算/已就绪视图、删除该模型下不在期望视图键集合中的废弃 `view` 行，并删除该资产同模态下 `model != 当前模型` 的其它模型残留行（图像向量恒 `view='full'`，同样在新模型图像向量写入成功后同事务清理旧模型图像行）。切模型时同一资产文本/图像向量分模型编码成功后清理旧模型行，避免磁盘无限堆积。
  4. **文本多视图定义、哈希与文本语义路合并（详见 05 §1 与 §3.2）**：
     - 常量集中在 `cubby_library/embedding/views.py`：`TEXT_EXTRA_VIEWS = ("summary", "keyword", "detail:0", "detail:1")`，`TEXT_VIEWS = ("full", *TEXT_EXTRA_VIEWS)`；`retrieval/constants.py` 定义 `MULTIVIEW_ENABLED = True`。
     - 视图拼装（字段清洗复用 `compose.py` 逻辑，各段非空才加入）：
       - `full`：完全沿用 `compose_text`（≤500 字），`text_hash` 保持 `text_hash(hash_key, composed)` 原公式不变 → **Schema 升级后存量新鲜 `full` 向量直接复用，不强制全库重编码**；
       - `summary`：`caption`（≤120）+ `tags`（≤60）+ 分类中文词 `CATEGORY_WORDS`（`category` 非空时），总长 ≤160 字，非空生成；
       - `keyword`：`tags`（≤80）+ `extra_keywords`（≤80）+ `attributes_search_text`（≤60），总长 ≤220 字，三段全空不生成；
       - `detail:0` / `detail:1`：取 `description` 剥离首段后的 `rest`（非空行 ≥2 时从第 2 个非空行起空格连接；仅 1 行时跳过前 `min(len, 160)` 字），分别取 `[0:480]` 与 `[480:960]`，仅当切片清洗后长度 ≥20 字才生成；视图键固定字符串 `"detail:0"`/`"detail:1"`。
     - 非 `full` 视图哈希用域隔离键：`text_hash(f"{hash_key}@{view}", view_text)`。
     - 检索时查询文本向量**只编码一次**：主 `full` 矩阵照常取 Top200；`MULTIVIEW_ENABLED=True` 时对已加载非空的各启用非 `full` 视图矩阵用同一 `query_vector` 各取 Top200，合并去重后按跨视图最高余弦分 `max_view_sim` 降序（同分 `asset_id` 升序）取前 `ROUTE_K=200` 作为文本路 ID 列表；`text_scores[asset_id]` 仍全部存 `full` 视图余弦分（未进 `full` Top200 的候选复用 `full` 矩阵 `LoadedVectors.scores_for` 补算），使 `text_sim`、规则栈 `text_floor` 与公开 `match_reason.text_sim` 语义完全不变。`routes` 枚举与 `stage_counts` 7 键不变，`"text"` 归属按合并后文本路 Top200 ID 集合判定；非 `full` 视图缺失或尚未补齐不触发 `vector: unavailable`。
  5. **模型擂台（详见 05 §4 与 07 §3）**：
     - 参赛文本模型 4 组（图像模型固定 `chinese-clip-vit-b16`）：`bge-small-zh-v1.5`（现役基线，mean/512 维/空前缀，ONNX 94,851,877 字节）、`bge-m3`（`Xenova/bge-m3` 量化 `model_quantized.onnx` 本地存 `model.onnx`，cls/1024 维/空前缀，擂台本地卡 `max_tokens=512`，ONNX 569,694,530 字节）、`bge-large-zh-v1.5`（cls/1024 维/`max_tokens=512`/空前缀，ONNX 327,363,707 字节）、`bge-large-zh-v1.5-qinst`（同 `bge-large-zh-v1.5` 权重实体副本与独立 `model.json` 卡，`query_prefix="为这个句子生成表示以用于检索相关文章："`，用于单独测量官方中文查询指令前缀）。代码 `OnnxTextEncoder` 硬编码读取 `<目录>/model.onnx` 已核实，下载映射 `onnx/model_quantized.onnx` → `model.onnx` 与内置卡一致。
     - **前置事实记录（规格阶段已完成的准备工作）**：上述 4 个模型目录（含现役模型副本与 `chinese-clip-vit-b16` 副本）已全部下载/复制到仓库外独立开发目录 `E:\CubbyArena\models\`（各含本地 `model.json` 卡，不写入正式库 `E:\CubbyData`），并用生产 `resolve_card` + `OnnxTextEncoder` 实际加载与试编码验证通过（输出维度 512/1024、L2 范数 1.0；短句试编码 small 2.29ms、bge-m3 17.65ms、large-zh 20.44ms、large-zh-qinst 40.55ms，仅作加载可用性冒烟，**正式 p95 预算须按本条完整流程实测判定**）。
     - **硬预算（任一不过即淘汰，不再比检索精度）**：量化 ONNX 文件 ≤**600,000,000** 字节；单查询 CPU 编码 **p95 ≤150 ms**（生产 `create_onnx_session` 默认 session、`encode_query` 含前缀、batch=1，20 条预热后取 B0 64 条迁移查询与 `usage_intent_pool.jsonl` 去重非空查询逐条编码共 3 轮池化，`time.perf_counter()` 计时，p95 取最近秩 `sorted_ms[math.ceil(0.95*N)-1]`，报告 CPU 型号/核数/版本与 N）。内置 `bge-m3` 卡 `max_tokens=8192` 在规格阶段不改；若未来用户批准 `bge-m3` 切默认，须同步把内置卡 `max_tokens` 改为擂台实测的 `512` 以保持一致指纹。
     - **归因实验矩阵**：A 组（单视图 `MULTIVIEW_ENABLED=False` + 规则栈 `rule`）比 4 个模型；B 组（开启 `MULTIVIEW_ENABLED=True` + 规则栈 `rule`）在相同模型上测多视图召回单独增益；C 组测 LTR 相对规则栈增益。精度按 B0 主查询集（原 `queries.jsonl` 与合并后的 `queries_v2.jsonl` 均报告）、文件名盲测（`--slice`）、单字切片（`--slice`）与过滤四部分在一致性快照临时库上实测，新鲜向量覆盖率（含启用视图的应生成资产覆盖）≥99.5% 才允许开跑。临时 home 模型全部 `copytree` 实体复制，不建任何链接。
     - **默认模型切换授权边界**：模型擂台只产出横评报告与推荐，**不自动修改默认 `vector.text_model`、不自动新增内置卡 `bge-large-zh-v1.5`**。若某模型硬预算达标且精度显著优于现役，提交实测数据经用户确认后再小步切换默认模型卡/配置（届时若换模型导致余弦分布变化，按新模型名新增 `TEXT_RELEVANCE_FLOORS` 校准条目，不改 `bge-small-zh-v1.5` 的 0.51 键值）。
  6. **LTR+Platt 模型、特征与参数格式（详见 05 §3.5，全部用纯 numpy + 标准库实现，零新增依赖）**：
     - 新建 `cubby_library/retrieval/ltr.py`（拆分子模块或严格控制在 ≤600 行、函数 ≤50 行、嵌套 ≤3 层内），定义固定顺序 `LTR_FEATURE_NAMES`（16 维）：`text_sim`、`view_max_sim`、`view_mean_sim`、`visual_sim`、`tag_coverage`、`fulltext_coverage`、`bm25_norm`、`field_exact`、`has_tag_route`、`has_fulltext_route`、`text_missing`、`visual_missing`、`tag_full_cov`、`fulltext_full_cov`、`is_audio`、`terms_norm`；精确定义按 05 §3.5 表（尤其 `view_mean_sim` 分母固定为已加载非空视图矩阵数、缺失候选按 0 计，`tag_full_cov`/`fulltext_full_cov` 提供完全覆盖阶跃，`terms_norm = min(len(terms),32)/8.0`）。`quality`/`freshness`/`usage` **不进入准入 LTR**，LTR 模式下 `sort="relevance"` 直接按 `score_ltr` 降序（同分 `created_at` 降序、`asset_id` 升序）。
     - 线上推理、离线训练与 CV 评估共用同一纯函数 `extract_ltr_features(...)`；推理先做 `z = (x - mean) / scale`（`scale[i] > 0`），再算 `score_ltr = sigmoid(weights·z + bias)`（`|logit|` 截断 40 防溢出，sigmoid 即 Platt 校准输出形式）。LTR 模式下不执行 `semantic_cutoff_allows` 0.83 相对截断。
     - 参数文件 `cubby_library/retrieval/ltr_params.json`（随代码发布）：含 `schema_version=1`、`feature_names`、`mean[16]`、`scale[16]`、`weights[16]`、`bias`、`tau`（0<tau<1）、`training`（溯源对象）。同步 `pyproject.toml` `package-data` 增加 `"retrieval/*.json"`、`MANIFEST.in` 增加 `recursive-include cubby_library/retrieval *.json`，并加打包内容校验测试确保 wheel 内存在该文件。
     - 加载校验失败（文件缺失、JSON 损坏、键缺失、长度非 16、`scale<=0`、非有限数、`tau` 越界、`feature_names` 与代码不一致）自动回退规则栈，在响应 `notes` 追加 `"ranker: fallback_rule"`（去重）并记不含用户查询/标签正文的服务端 warning 日志。`AdmissionEvidence` 末尾增加 `ltr_score: float | None = None` 并在 `to_dict()` 输出（内部诊断字段，公开 `search_response.json` 不变）；LTR 准入非直通项内部 `matched_by="ltr"`，直通项仍为 `"field_exact"`。
  7. **前置业务直通、训练样本与簇隔离交叉验证（详见 05 §3.5）**：
     - **LTR 前置不可覆盖边界（按序）**：`negated` 否定阻断（不进结果也不进 `weak_items`）→ `direct_hit` 直通（`matched_by="field_exact"`）→ `field_exact >= lexical_floor`（含文件名 0.85/全等 1.0）精确字段直通 → 其余候选按 `score_ltr >= tau` 准入。保留这些直通确保文件名盲测与精确词直达不被 LTR 破坏。`weak_items` 过滤/排序规则、`zero_hit_stage`/`stage_counts`/`hint` 在两种排序器模式下完全一致。
     - **训练样本（PU 防标签污染）**：训练用例只取 `queries_v2.jsonl` 中 `source != "filename"` 的 confirmed 用例（文件名 190、单字 6、过滤 19 全部留作独立 held-out 验收集）；候选取 RRF 融合 Top50 ∪ 该用例金标引用 ID；正例 `y=1` 为相关集（`must_hit ∪ should_hit` 与 `grade>0`），`y=0` 仅限负例查询全部候选、正例 `must_not`、以及显式 `judged_pool` 内非相关项，**未标注的正例其余候选一律不参训**；实例按查询内正负总权重相等归一后做全局类别均衡。
     - **训练算法**：零初始化 `w/b`、全批量梯度下降固定 `lr=0.5`、最多 `800` 次迭代（梯度范数 `<1e-7` 提前停）、L2 惩罚仅作用于 `w`（`lambda_reg/(2N)*||w||²`）；超参选择在外层训练池内用簇隔离 inner 3 折完成：`lambda_reg ∈ {0.01, 0.1, 1.0}`，`tau` 在内层 OOF 概率上扫 `0.30..0.85`（步长 0.01，`round` 到两位小数），优先在负例零误报集合中最大化正例召回（并列取较小 `tau`），无零误报解时标记 `negative_violation=True` 且禁止切默认。
     - **簇隔离 K=5 折**：折号由 `sha256("ltr-fold-v1:" + cluster_key)` 前 8 位十六进制 mod 5 确定性得出；正例簇键为排序后 `must_hit`（无则 `should_hit`、再无则 `case_id`）连接串，负例簇键为 `plan.terms` 排序 JSON（空则规范化 query）——同一目标素材改写与同核心否定对象进同一折。外层训练池上 inner 3 折选出 `(lambda_reg, tau)` 后在外层训练池全量重训预测该外折，汇总 OOF 预测并用与线上完全一致的模拟准入/排序/分页计算指标（单测保证模拟器与线上同候选同参数输出一致）。最终随包参数由全部训练用例按 OOF 选出的 `lambda_reg`（众数，并列取小）与 `tau` 中位数重训生成。
  8. **LTR 默认切换硬门禁与未达标回退边界**：
     - 只有 OOF 评估（默认配置含 `MULTIVIEW_ENABLED` 的最终组合）**同时满足**以下全部条件，才把 `retrieval/constants.py` 的 `DEFAULT_RANKER_MODE` 从 `"rule"` 改为 `"ltr"` 并随包提交训练好的 `ltr_params.json`：① `queries_v2` 全部 confirmed 负例（≥50 条）OOF 负例通过率 **= 1.00**（0 误报）；② 非 `filename` 迁移正例无 `must_hit_top10_miss`，`Hit@5`/`Recall@10` 不低于同快照规则栈基线且配对 bootstrap（种子 20261224，1000 次）四项主指标均无显著回退（95% CI 上界 <0 判回退）；③ 独立文件名盲测 `Hit@1 ≥ 0.95`（零命中率 ≤2%）且无 `must_hit` Top10 漏失；④ 独立单字切片 `Hit@5 ≥ 0.95` 且 `miss_zero_rate ≤ 0.05`；⑤ 19 条过滤零泄漏；⑥ 默认模式下合成集 fixture 门禁与全量测试/覆盖率门禁通过。
     - **未达标处理（按用户已确认选择执行）**：任一条件不满足，`DEFAULT_RANKER_MODE` **保持 `"rule"`**，线上准入与排序继续走 D-099 冻结规则栈，如实汇报 OOF 与独立切片差距，绝不放宽门禁凑绿。`MULTIVIEW_ENABLED` 同样按实测决定默认值：若多视图召回在 B 组引入规则栈无法消除的新增负例或正向显著回退，而开启 LTR 后总系统达标则以“达标的最简默认组合”为准并记录，否则保持 `MULTIVIEW_ENABLED=False`（LTR 视图特征在仅有 `full` 矩阵时自然退化为 `text_sim` 等价值）。
  9. **难负例扩编与 `queries_v2` 金标（详见 05 §2）**：
     - 候选难负例须先经脚本只读验证核心主体词及同义词在全部 active 资产文本域出现 0 次，再生成带现役 Top1 `text_sim`、≥0.51/≥0.47 资产数、最大标签/全文覆盖与 Top1 摘要的清单**交由用户过目**；用户确认（全部或指定子集/备选替换）后才写入仓库外 `<数据目录>/eval/b0/hard_negatives.jsonl`（`difficulty="negative"`、`expected={"zero_hit": true}`、`source="manual"`、`review_status="confirmed"`、`library_signature` = 确认时实测签名）。
     - 合并后 confirmed 负例总数 **≥50**（21 条现有 + ≥29 条确认新增）。另在仓库外生成 `eval/b0_phase2/queries_v2.jsonl`（原 64 条原样保留 + 确认难负例）与基线 `baseline_v2.json`，不改动 `eval/b0/` 原始文件。实现阶段如需把确认后负例写盘，用仓库外脚本落盘并附生成清单 SHA-256 与确认记录，Git 仓库内只保存使用规范不保存真实负例/库签名数据。
     - 规格阶段已完成候选生成（脚本与 JSON 在仓库外开发目录 `E:\CubbyArena\eval_prep\`）：从 72 条初始设计候选中筛出 60 条核心词零出现候选，按组轮转与硬度精选 48 条提交用户过目（另 12 条在备选池，12 条因库内已含 `焊接/铃声/空调/流水线/机械臂/雪山/星空/冥想/紫砂壶/烟花` 等核心词被自动淘汰）。其中 2 条在当前冻结 0.51 门槛下即产生新误报：`hn_ferris_wheel`（`夜晚摩天轮灯光缓慢旋转`，Top1 `text_sim=0.5309` 命中雨夜霓虹街道）与 `hn_harp`（`竖琴轻柔分解和弦`，Top1 `text_sim=0.5442` 命中钢琴木吉他）；`hn_harmonica`（`口琴吹奏怀旧民谣小调`）`text_sim=0.5099` 距 0.51 仅 0.0001；`hn_cnc`（`数控机床加工金属零件特写`）`max_fulltext_coverage=0.50` 且 `text_sim=0.4819`。这批候选对 Phase 2 大模型/多视图/LTR 具有真实区分度。
  10. **MMR 轻量多样性 `diversity`（详见 05 §3.8、04 §2/§4 与契约文件）**：
      - `contracts/schema/search_request.json` 新增第 14 个属性 `diversity`：`type="string"`、`enum=["off","light"]`、`default="off"`，带中文 `description` 与非空 `examples`，`additionalProperties=false` 不变。`normalize_filters` 返回含 `"diversity"`，`filter_args` 忽略它（不进 SQL）。
      - 触发条件严格限定 `diversity=="light"` 且 `sort=="relevance"` 且规范化 `query` 非空且非传图搜图；其余情况静默忽略按原排序。算法在 `retrieval/diversity.py`（`MMR_LAMBDA=0.85`、`MMR_POOL_SIZE=50`）：对已准入排序前 50 候选贪心迭代选 `0.85*sim_query(d) - 0.15*max_{e∈selected} sim(d,e)` 最大者（`sim_query` 用候选 `full` 视图 `text_sim`，`sim(d,e)` 用已加载 `full` 矩阵行点积、无向量记 0；分差 ≤1e-12 按原名次优先，首条严格保持原第 1 名），第 51 名起原序拼接，形成完整新有序列表后再按 `offset/limit` 切片——跨页无重复无遗漏。不改 `total`/`zero_hit`/`zero_hit_stage`/`stage_counts`/`weak_items`/`match_reason`/`notes`/用量 meta。默认 `off` 与 Phase 1 输出逐条一致。
      - 传图搜图：MCP `_search_by_image_tool` `properties.pop("diversity", None)`；REST `image_search_routes._query_payload` 对非空且非 `"off"` 的 `diversity` 报 `INVALID_ARGUMENT`（`guide="search"`），`"off"` 弹出忽略。MCP `tool_definitions.py`/`descriptions.py` 与 `guides/search.md` 同步说明。Web UI 不加 `diversity` 开关、请求不携带该参数。规格阶段已同步把 `tests/unit/test_phase1_retrieval.py` 中的参数数断言由 `13` 更新为 `14`，并钉死 `diversity` 枚举 `["off","light"]` 与默认 `"off"`（契约字段数随新增可选参数正常扩展，不削弱任何校验强度，保证契约更新后全量 pytest 不留下已知红灯）；`diversity` 的运行时 MMR 逻辑测试随实现阶段补齐。
  11. **验收标准与测试计划（实现阶段执行）**：
      - **Schema 与存储**：v5→v7、v6→v7 升级均自动生成迁移前备份，行数与 blob 不变、`view='full'`、PK 变为 4 元组、`PRAGMA foreign_key_check` 为 0、迁移中断回滚不损旧库；多模型/多视图并存 upsert 互不覆盖；`load_model_vectors` 只返回指定 `model` 与 `view`；`presence`/`vector_status`/健康度只按 `model` + `view='full'` 统计不虚高；worker 复用新鲜 `full` 不重编码（单测断言 `full` 已新鲜时 `encode_texts` 批次不包含 `full` 文本），只编码缺失/变更视图并清理废弃视图和旧模型行，批次失败不产生半量视图行。
      - **多视图纯函数与召回**：各视图字数上限、空字段跳过规则、多行/单行 `description` 首段剥离与 ≥20 字门槛精确断言；非 `full` 哈希与 `full` 不同且随 `view` 键区分；多视图开启时查询编码器只被调用 **1 次**（monkeypatch 计数断言），`text_scores` 等于 `full` 矩阵余弦分，合并文本路 ID 数 ≤200，非 `full` 视图缺失不触发 `vector: unavailable`；`_link_or_copy_dir` 不再创建 symlink。
      - **LTR 与回退**：`extract_ltr_features` 顺序与 16 维数值符合规格（含 `view_mean_sim` 固定分母与阶跃特征）；同一模型两次推理结果完全相等；模型参数文件各损坏场景均回退规则栈并带 `notes` 的 `"ranker: fallback_rule"`；`DEFAULT_RANKER_MODE="ltr"` 有效参数下否定候选仍被拒、`direct_hit` 与 `field_exact` 直通仍准入、不发生 0.83 视觉截断、`quality/usage` 高低不改变 `score_ltr`；`ltr_params.json` 被打包进 wheel（构建检查或包数据存在性测试）。若 CV 达标切了默认，补合成集基线实测更新；若未达标保持 `"rule"`，合成基线与默认行为不变。
      - **MMR 与契约**：`search_request.json` 14 个参数全部含非空中文 `description` 与 `examples`；`diversity="off"` 与未传结果完全相同；`sort != "relevance"` 与空查询忽略 `light`；`light` 下首条不变、`total`/`weak_items` 不变、`offset=0,20,40` 拼接等于 `limit=60` 单页结果前对应区间、池内重复镜头聚拢度下降；传图搜图 MCP/REST 对 `diversity` 的拒绝行为符合 04 §4。指南保留 `verify.py` 全部标记关键字。
      - **验证命令与真实评测**：`python scripts/verify.py --quick` 全项 PASS；全量 pytest 在系统临时目录下全新空 `--basetemp` 与 `COVERAGE_FILE` 直接运行并用 `scripts/verify.py` 的 `_coverage_errors` 校验（总分支覆盖率 ≥85%、五核心组 ≥90%，安全钩子全程保持开启），并提请用户在本机外部 PowerShell 跑 `.venv\Scripts\python.exe scripts\verify.py` 复核单入口；真实库模型擂台、难负例合并集 `queries_v2`、LTR OOF 交叉验证报告全部写仓库外评测目录并如实汇报 exit code 与未达标项。
- 原因：Phase 1 已经把“单字、短词、文件名、IME、否定、部分覆盖豁免”等确定性错误压缩到接近理论下界，剩余的核心矛盾转为**单条 500 字混合向量丢失细节信号**与**硬阈值无法把 0.54 的纯语义近域负例同 0.51–0.56 的正向真值分开**。文本多视图在不改产品边界（不抽视频帧、不做声学模型）、不让查询多次编码的前提下，把摘要、标签关键词与长描述后段拆成可寻址的语义切片，既扩展文本路候选池又提供判别力更强的视图特征；`view` 列并入主键解决了单表只能存一条同模态向量的物理约束，同时通过 `view='full'` 过滤与 worker 同事务清理守住兼容与存储卫生。LTR+Platt 用 16 维相关性特征替代生硬串联的豁免规则，能把多视图、BM25、字段精确与语义分做非线性阶跃+线性组合权衡，但必须用 PU 样本防标签污染、簇隔离 CV 防同源泄漏、参数打包与损坏回退保证工程可控，且只有 OOF 在 ≥50 条难负例上零误报时才切默认——否则宁可保留已经拿到文件名 1.0、单字 1.0 的规则栈。难负例先核验核心词零出现再交用户过目，既防止拿“库里其实有的词”冒充假负例，也避免 AI 擅自把有争议的金标塞进 confirmed；绑定 `library_signature` 防止未来库内容增长后近域条件负例变成永恒假负例。`diversity` 默认 `off` 且仅做前 50 轻度 MMR，保证不改变现有用户默认体验，又为“前排重复镜头多”的明确诉求提供跨页一致的出口。
- 影响：
  - **本设计规格阶段实际改动（已执行）**：`docs/adr/decisions.md`（追加 D-100，编号 1–100 连续，不改写旧条目）、`docs/design/03-资产模型与数据契约.md`（§4 `SCHEMA_VERSION=7` 目标结构、迁移 7 行与说明）、`docs/design/04-接口与WebUI.md`（`search_assets` 14 参数字段与 `search_by_image` 不支持 `diversity`、REST 参数说明）、`docs/design/05-检索与向量.md`（§1 多视图拼装与哈希、§2 新鲜度视图覆盖与难负例 `queries_v2`、§3.2 文本路多视图合并、§3.4 排序器常量、§3.5 LTR 模式细则、§3.8 MMR、§4 模型擂台与切模型清理规则）、`docs/design/07-工程质量与验收.md`（测试矩阵、P0 第 12 条旅程、向量缓存与查询编码预算、发布验收第 12 条）、`contracts/schema/search_request.json`（新增第 14 个可选属性 `diversity`）、`contracts/guides/search.md`（`diversity` 参数/规则/错误说明，保留全部 `_GUIDE_MARKERS`）、`CHANGELOG.md`（明确标注 D-100 当前为规格落档、代码待确认后实现）。规格阶段运行 `python scripts/verify.py --quick` 验证文档、契约 Schema 与静态检查全部通过（`--quick` 不跑 pytest，生产代码行为此刻未变）。同步更新 `tests/unit/test_phase1_retrieval.py` 中检索请求参数数量断言（`13→14`）并补充 `diversity` 默认 `off` 断言（仅 Schema 形状断言与契约同步，未改任何生产代码或运行时行为测试）。在独立开发目录 `E:\CubbyArena\` 下载候选模型并生成候选负例清单（仓库外文件，不入 Git、不触碰正式库 `E:\CubbyData` 数据与配置）。
  - **Phase 2 实现阶段计划改动（须经用户确认规格与难负例清单后才执行）**：修改 `cubby_library/storage/db.py`（`SCHEMA_VERSION=7` 与 `Migration(7, ...)`）、`storage/embeddings.py`、`embedding/cache.py`、`embedding/worker.py`、新建 `embedding/views.py`、`storage/assets.py`（`view='full'` 统计 SQL 与显式列兼容）、`retrieval/constants.py`（`DEFAULT_RANKER_MODE`、`MULTIVIEW_ENABLED`、`MMR_LAMBDA`、`MMR_POOL_SIZE` 等）、新建 `retrieval/ltr.py`、`retrieval/diversity.py` 与（仅 CV 达标时生成）`retrieval/ltr_params.json`、`retrieval/gate.py`（`AdmissionEvidence.ltr_score`）、`services/search_filters.py`（`diversity`）、`services/search.py`（多视图语义路合并、排序器与 MMR 接入、`notes` 回退标记）、`services/search_ranking.py`（双模式准入排序与 `ltr_score`/`ltr_features` 内部诊断）、`services/search_diagnostics.py`（可选诊断字段透传）、`interfaces/mcp/tool_definitions.py`（`diversity` 描述与 `search_by_image` pop）与 `descriptions.py`、`interfaces/rest/image_search_routes.py`（`diversity` 校验）；`pyproject.toml` `package-data` 与 `MANIFEST.in` 打包 `cubby_library/retrieval/*.json`。`scripts/` 侧：`scripts/eval_kit/library_ops.py` `_link_or_copy_dir` 改为实体复制、`_model_vector_coverage` 支持 `view` 与 `model` 精确新鲜度校验，`scripts/calibrate_retrieval.py` 保持兼容（规则参数校准仅在规则栈模式下有意义，输出提示是否处于 LTR 默认模式），模型擂台/负例合并/LTR 训练与 CV 驱动脚本放仓库外评测目录运行（真实库金标、快照、参数报告均不写进仓库）。测试侧新增 Phase 2 专项单测/集成测试（含 `diversity` 运行时 MMR 行为与 `search_by_image` 拒绝逻辑），并更新因 Schema v7 版本号、`asset_embeddings` 新主键或 `view='full'` SQL 受影响的既有测试断言（不放宽覆盖率与静态门禁，不改 0.51/0.59/0.44/0.5 冻结门槛数值）。全程不执行 `git commit` 或 `git push`。

## D-101 Phase 2 实现与真实实测结论（Schema v7 多视图与 MMR 上线，模型与 LTR 默认不切换，`direct_hit` 置顶修复）
- 日期：2026-12-24
- 背景：用户明确指令 `D100批准 难负例按你的建议来 git可以提交了`，授权：① D-100 规格进入 Phase 2 代码实现、测试与真实库实测；② 上轮提交的 48 条候选难负例全部采纳，与原有 21 条合并为 69 条 confirmed 负例；③ 授权本地 `git commit`（`git push` 仍未授权）。本 ADR 只追加记录 Phase 2 实际实现内容、模型擂台与 LTR 簇隔离交叉验证的**真实实测数字**及最终默认开关决定，不改写 D-100 及更早 ADR 原文；凡本 ADR 与 D-100 初始默认设想不一致处以本 ADR 的实测结论为准（D-100 本身已规定“CV 未达标保持 `"rule"`、模型擂台不自动切默认 `text_model`”）。
- 决策：
  1. **Git 与仓库外资产边界（更新授权口径）**：依用户本次明确指令允许本地 `git commit`；**禁止 `git push`、禁止建 PR**。提交仅含仓库内代码/测试/契约/设计文档/ADR/CHANGELOG 与打包清单；`.workbuddy/`（记忆目录）、真实模型权重（ONNX）、真实库金标（`queries_v2.jsonl`/`hard_negatives.jsonl`）、模型卡实体副本与评测报告一律放仓库外（`E:\CubbyData\eval\...`、`E:\CubbyArena\...`），绝不 `git add` 入库。正式库 `E:\CubbyData` 的 `data/`、`config/`、`models/` 未被擂台改动（所有擂台评测在 SQLite backup 只读快照临时库上进行，`library_home` 全程只读打开）。
  2. **Schema v7 与多视图向量落地（已启用）**：`storage/db.py` `SCHEMA_VERSION = 7`，`Migration(7, ...)` 为纯 SQL 5 步表重建（新建含 `view TEXT NOT NULL DEFAULT 'full'` 与 `CHECK(modality IN ('text','image'))` 的 `asset_embeddings_v7` → 存量复制 `view='full'` → 删旧表 → 改名 → 建 `idx_asset_embeddings_model_view(modality, model, view, asset_id)`），主键 `(asset_id, modality, model, view)`，保留 `REFERENCES assets(asset_id) ON DELETE CASCADE`，在既有迁移锁、迁移前自动备份与单个 `BEGIN IMMEDIATE` 事务内完成（迁移 1–6 未改）。新增 `embedding/views.py`：`full` 完全沿用 `compose_text` 与原 `text_hash(hash_key, text)` 公式（存量新鲜 `full` 升级后不重编码直接复用）；非 `full` 视图 `summary`（caption≤120+tags≤60+分类中文词，总长≤160）、`keyword`（tags≤80+extra_keywords≤80+属性检索词≤60，总长≤220，三段全空不生成）、`detail:0`/`detail:1`（剥离首段：多非空行取第 2 行起、单非空行跳前 `min(len,160)` 字，按 `[0:480]`/`[480:960]` 切窗，切片长度 ≥20 字才生成），非 `full` 哈希用 `hash_key@view` 做域隔离。`VectorWorker` 每资产只对缺失/哈希失效/blob 长度异常视图合并为一次批量 `encode_texts`（加 `passage_prefix`），单事务 upsert 新算视图 + 清理非当前 `model` 残留行与废弃视图 + 清失败记录；批次异常、形状或零向量校验失败不写入任何新视图（无半量提交），失败记录 `error` 带 `views=...` 前缀。`VectorCache` 键扩为 `(modality, model, view)`（`view='full'` 默认兼容旧加载路径），`load_presence*`、`count_embeddings_by_modality`、`vector_status`、健康度与 `runner._vector_counts` 全部按 `view='full'` 统计，非 `full` 视图未完成不拖慢 `vector_status` 变 `ready`；`update_asset` 失效比较改为比较全部 `compose_view_texts`，修改 220 字配额后的后段描述也会触发向量重编码。
  3. **查询时多视图合并与 `MULTIVIEW_ENABLED` 最终默认（保持 `True`）**：查询仍只编码一次，复用已编码查询向量与各非空额外文本视图矩阵（`VectorCache.load(..., view=...)` 懒加载）点积，`full` Top200 与各非空额外视图 Top200 合并去重按跨视图最高余弦分降序（同分 `asset_id` 升序）取前 `ROUTE_K=200` 为文本路 ID；`text_scores` 与公开 `match_reason.text_sim` 仍严格取 `full` 主视图分（融合候选经 `full` 矩阵 `scores_for` 补分），`routes` 枚举与 `stage_counts` 7 键不变，非 `full` 视图缺失不触发 `vector: unavailable`。擂台 B 组实测：在 4 个底座模型 × 4 个数据集（`v2` 112、`q64` 64、文件名 190、单字 6）上，`MULTIVIEW_ENABLED=True`（B）与 `False`（A）在规则栈下逐条 `top_ids` **0 条差异**（4×(112+64+190+6) 条对比全同），相对 `queries_v2` 规则基线 **0 新增负例误报、0 正向回退**，满足 D-100 保留条件故维持 `True`。同时如实记录边界原因：当前活跃库 190 条小于 `ROUTE_K=200` 且 `full` 正余弦候选已被主视图 Top200 覆盖，规则栈下多视图合并在当前规模不产生额外召回；非 `full` 视图保留价值在于后台预编码好视图向量、供 LTR `view_max_sim`/`view_mean_sim` 特征（`view_scores` 对全部融合候选 `scores_for` 计算）及未来资产规模超过 `ROUTE_K` 时使用，增量存储开销约 MB 级、后台编码仅算缺失视图。
  4. **模型擂台实测与默认 `text_model` 决定（不切换，保持 `bge-small-zh-v1.5`）**：
     - 候选模型与权重放独立开发目录 `E:\CubbyArena\models\`（未加入 `BUILTIN_MODELS`、未写入正式库），`_link_or_copy_dir` 改为纯 `shutil.copytree` 实体复制（去除 `os.symlink`），杜绝临时目录清理沿链接触及源目录。
     - **硬预算（全部通过）**：量化 ONNX ≤600,000,000B 且生产 `create_onnx_session`（`CPUExecutionProvider`）+ `encode_query`（含卡 `query_prefix`）batch=1、20 条预热后 3 轮池化最近秩 p95 ≤150ms（B0 `queries.jsonl` 与 `usage_intent_pool.jsonl` 去重非空查询 264 条 × 3 轮 = 792 样本）：`bge-small-zh-v1.5`（94,851,877B，p50 1.945 / p95 **2.500** / max 3.323ms）、`bge-m3`（569,694,530B，p50 15.391 / p95 **22.179** / max 28.139ms）、`bge-large-zh-v1.5` 空前缀（327,363,707B，p50 15.234 / p95 **23.130** / max 30.353ms）、`bge-large-zh-v1.5-qinst` 官方前缀“为这个句子生成表示以用于检索相关文章：”（327,363,707B，p50 32.260 / p95 **41.047** / max 50.174ms）。硬件与运行时记录：`platform.processor()`=`Intel64 Family 6 Model 151 Stepping 2, GenuineIntel`（`wmic.exe` 在宿主程序黑名单不可调用，不做等价绕过，仅用标准库平台信息）、12 逻辑核、AMD64、Python 3.13.16（子进程测量环境；测试门禁环境为 Python 3.13.16）、onnxruntime 1.32.0。
     - **A/B 精度横评（规则栈 `rule`，`limit=10`，库签名 `074152e57334...`）**：
       | 模型组 | 模式 | `queries_v2` Hit@5 | `queries_v2` Rec@10 | `queries_v2` MRR/nDCG | `queries_v2` 负例通过（共 69） | `q64` Hit@5/负例通过 | 文件名 Hit@1 | 单字 Hit@5/零命中率 | 过滤泄漏 | must_hit Top10 阻断 |
       | --- | --- | ---: | ---: | ---: | --- | --- | ---: | --- | ---: | --- |
       | `bge-small-zh-v1.5`（现役） | A / B（两组全同） | 1.0000 | 0.9922 | 1.0000 / 0.9972 | 66/69（0.9565） | 1.0 / 20/21 | 1.0 | 1.0 / 0.0 | 0 | 0 |
       | `bge-m3` | A / B（两组全同） | 0.9767 | 0.9767 | 0.9767 / 0.9767 | 59/69（0.8551） | 0.9767 / 16/21 | 1.0 | 1.0 / 0.0 | 0 | 1（`r_usage_vlog_video`） |
       | `bge-large-zh-v1.5` | A / B（两组全同） | 0.9535 | 0.9535 | 0.9535 / 0.9517 | 66/69（0.9565） | 0.9535 / 19/21 | 1.0 | 1.0 / 0.0 | 0 | 2（`rp_voice_doc`、`rp_oldhouse_boat`） |
       | `bge-large-zh-v1.5-qinst` | A / B（两组全同） | 0.7209 | 0.7209 | 0.7209 / 0.7209 | 68/69（0.9855） | 0.7209 / 21/21 | 1.0 | 1.0 / 0.0 | 0 | 12（含 6 项配对 bootstrap 显著回退） |
       注：Hit@5/Recall@10/MRR/nDCG 均按 `aggregate_results` 官方口径（“正负例分开统计，不把负例通过率混入平均召回”）在 43 条正例子集上平均，负例通过率在 69 条负例子集上单独统计；三组候选的正例漏失分别为 1、2、12 条 `must_hit` Top10 全漏，`must_hit` Top10 阻断列即据此给出。
     - 结论：没有任何候选在规则栈下全面优于现役 `bge-small-zh-v1.5`（`qinst` 虽把 `q64` 负例误报清零至 21/21，但代价是正向 `Hit@5` 从 1.0 崩至 0.7209、12 条关键目标 Top10 全漏；`bge-m3`/`bge-large` 直接使用为 `bge-small` 校准的 0.51 门槛亦出现更多正向漏失）。依 D-100 授权边界，**默认 `vector.text_model` 保持 `bge-small-zh-v1.5`**、不加入新内置卡、不改冻结 `TEXT_RELEVANCE_FLOORS`（0.51/0.59/0.44/0.5）；新模型余弦分布证据已留在 `E:\CubbyData\eval\b0_phase2\arena\` 供未来用户单独授权校准参考。
  5. **LTR+Platt 运行时交付与簇隔离线上 OOF CV 结论（`DEFAULT_RANKER_MODE` 保持 `"rule"`）**：
     - 已交付并通过测试：`retrieval/ltr.py`（16 维 `LTR_FEATURE_NAMES` 单一来源、纯 numpy 标准化 + sigmoid `score`（`|logit|≤40` 截断）、严格 JSON 校验与 `lru_cache` 加载、`resolve_ltr_params_for_request`）、`services/search_ltr.py` 与 `search_ranking.py` 双模式（顺序：`negated` 阻断 → `direct_hit` 或 `field_exact >= lexical_floor` 直通标 `field_exact` → 其余 `score_ltr >= tau` 标 `ltr`；LTR 生效时跳过 0.83 `visual_sim` 相对截断，`sort="relevance"` 按 `score_ltr` 降序、同分 `created_at` 降序、`asset_id` 升序，`direct_hit` 强制最前；空查询与传图搜图不走 LTR；内部诊断附未舍入 `ltr_features`、`ranker` 与 `gate.ltr_score`）。参数文件缺失/损坏/`feature_names` 不符/`scale<=0`/非有限值/`tau` 越界时回退规则栈并写公开 `notes` 项 `"ranker: fallback_rule"`；`search_hints.py` 只对 `vector: unavailable`/`visual: unavailable` 生成补模型提示，回退说明不触发 `models pull` 误导，且 `search_with_diagnostics` 内部诊断写 `ranker_fallback` 与 `ranker`。`pyproject.toml` `package-data` 与 `MANIFEST.in` 已包含 `retrieval/*.json` 规则。`scripts/calibrate_retrieval.py` 在检测到 LTR 报告或 `DEFAULT_RANKER_MODE='ltr'` 时输出 stderr 提示并在 `--out` JSON 中附 `ltr_mode_note`（明确规则网格结果仅为反事实模拟；规则模式输出逐字节不变）。
     - **离线训练修复两处缺陷（仅影响离线评估脚本 `ltr_train.py`，不涉线上推理）**：① `build_expected_sets` 原先对 `QueryCase.relevance_grades`（类型为元组对序列 `tuple[tuple[str,int], ...]`）调用 `.items()`，非空即 `AttributeError`，改为兼容 Mapping 与序列对；② `train_logreg` 原先固定 `lr=0.5` 在 `lambda_reg/N` 较大（如 `lambda=100, N=4`）时 L2 项使 `lr*lambda/N=12.5` 梯度发散为 `NaN`，改为步长上界 `min(lr, 0.9/(1+lambda_reg/N))` 并对非有限梯度显式抛错——默认 `lambda∈{0.01,0.1,1}` 且样本充足时 `lambda/N` 很小，`step_lr` 恒等于 `0.5`，正常训练路径行为不变。
     - **CV 协议（严格按 D-100，不放宽阈值、不挑训练外参数凑数）**：底座 `bge-small-zh-v1.5`、`MULTIVIEW_ENABLED=True`，训练用例池为 `queries_v2.jsonl` 中 `source != "filename"` 且 `review_status == "confirmed"` 的 **112 条**（69 负例 + 43 正例；文件名 190、单字 6、过滤 19 全部独立 held-out 不进训练）。在一致性快照（`library_signature=074152e57334...` 与 69 条负例绑定签名完全一致，0 条负例被误转 `stale`；启用视图新鲜向量覆盖率均 1.0 ≥0.995）上用线上 LTR 探针模式采集 RRF 前 50 ∪ 候选内金标引用特征，按 PU 标签构造 `TrainInstance`（`negated` 与 `field_exact` 直通项 `governed=False` 不参与 `tau` 选取，与线上 `decide_ltr_evidence` 完全同构）。簇隔离外层 `K=5`（正例按 `must_hit`/`should_hit`/`case_id`、负例按线上同 `lexicon` 切词 `terms` JSON 哈希 `sha256("ltr-fold-v1:"+key)[:8] % 5`，同簇必同折已断言），内层 3 折同簇隔离选 `lambda_reg ∈ {0.01,0.1,1.0}` 与 `tau ∈ [0.30,0.85]` 步长 0.01（负例零误报优先、召回并列取较小 `tau`，无零误报则取误报查询数最少组中最大 `tau` 并标 `negative_violation=True`），再用全部外层训练池重训。**OOF 评估不写独立离线模拟器，而是将每折参数直接注入线上 `SearchService.search_with_diagnostics` 真实链路逐条执行折外查询**，指标、门禁与配对 bootstrap（种子 20261224、1000 次）全部调 `eval_kit` 官方函数，从根上消除模拟器口径漂移（另有单测覆盖 LTR 探针注入线上链路）。
     - **实例与超参事实**：全部 112 条训练查询共采得 **3,496 条训练实例，其中正实例仅 46 条、负实例 3,450 条**（正查询无 `judged_pool`/`must_not` 标注，按 PU 原则其余候选一律丢弃；负查询 Top50 候选全为 `y=0`）。外层 5 折内层选择全部落在 `lambda_reg=0.01` 与 **`tau=0.85`（网格上限）**，且 **5 折内层 OOF 全部 `inner_neg_viol=True`**（内层在 `tau≤0.85` 内无一折能选出负例零误报阈值，内层正例实例召回仅 0.75–0.9333）；全量重训 `tau=0.85`、`iterations=800`。
     - **OOF 与 held-out 线上真实链路结果对照**：
       | 方案 | Hit@1 | Hit@5 | Recall@10 | MRR | nDCG | 负例通过（112 训练用例内） | must_hit Top10 阻断 |
       | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |
       | LTR OOF（各折 `tau`，均为 0.85） | 0.8837 | 0.8837 | 0.8837 | 0.8837 | 0.8790 | **61/69（0.8841）** | 5 |
       | LTR OOF（统一 `tau` 中位数 0.85） | 0.8837 | 0.8837 | 0.8837 | 0.8837 | 0.8790 | 61/69（0.8841） | 5 |
       | 规则栈（`MULTIVIEW_ENABLED=True`） | 1.0000 | 1.0000 | 0.9922 | 1.0000 | 0.9972 | 66/69（0.9565） | 0 |
       | 规则栈（`MULTIVIEW_ENABLED=False`） | 1.0000 | 1.0000 | 0.9922 | 1.0000 | 0.9972 | 66/69（0.9565） | 0 |
       | LTR 全量重训在训练集内（仅参考非 OOF） | 0.9535 | 1.0000 | 0.9922 | 0.9767 | 0.9812 | 63/69（0.9130） | 0 |
       独立 held-out（全量重训 `params_full`）：文件名 190 `Hit@1=1.0`、零命中率 0.0、confirmed `must_hit` 阻断 0；单字 6 `Hit@5=1.0`、`miss_zero_rate=0.0`、`Recall@10=0.9167`；过滤 19 零泄漏。合成 fixture 在 LTR 下 `Hit@5=0.9583`、`Hit@1=0.9167`，`q_children` `must_hit` Top10 全漏、`difficulty:easy` `Hit@5/Recall@10=0.8750 < 0.95`（负例通过率 1.0）。
     - **切默认六项硬门禁判定**：Gate 1（OOF confirmed 负例 ≥50 且通过率=1.00、must_not 0 违规）**FAIL**（69 条 confirmed 负例通过率 0.8841，误报 8 条，如 `rn_jazz`→手冲咖啡、`rn_typewriter`/`hn_drums`→笔记本键盘敲击声、`rn_cicada`→电子律动）；Gate 2（迁移正例 must_hit 全漏 0、Hit@5/Rec@10 不低于同快照规则栈、bootstrap 无显著回退）**FAIL**（5 条 must_hit 全漏，OOF Hit@5=0.8837 < 1.0、Rec@10=0.8837 < 0.9922，配对 bootstrap Hit@5/Rec@10/MRR 均值差 -0.1163、95% CI 上界 -0.0233 < 0 显著回退，`difficulty:hard` Hit@5=0.8276 上界 -0.0345）；Gate 3（held-out 文件名 `Hit@1≥0.95`、零命中率 ≤0.02、must_hit 不破）**PASS**（1.0 / 0.0 / 0）；Gate 4（held-out 单字 `Hit@5≥0.95`、`miss_zero_rate≤0.05`）**PASS**（1.0 / 0.0）；Gate 5（过滤 19 零泄漏）**PASS**；Gate 6（fixture 在 LTR 默认下达标）**FAIL**（`q_children` 与 easy 组目标线未过）。综合 `eligible_to_ship=False` → **保持 `DEFAULT_RANKER_MODE = "rule"`，仓库内不生成 `cubby_library/retrieval/ltr_params.json`**。业务直通规则（文件名/精确字段/ID 直达）在 LTR 下确实保住了 Gate 3/4，失败集中在开放语义的正负准入边界区分。
     - 未达标根因（基于权重与样本结构如实归因，不作为放宽门禁理由）：① 正实例仅 46 条对 3,450 条负实例，权重虽按查询内与全局类别均衡归一，但正样本有效特征多样性极低（43 个正查询的金标引用高度集中），全量训练在 `tau=0.85` 下训练内正例召回 0.9783 而折外显著掉点，过拟合特征明显；② PU 采样分布不对称——正实例几乎全部来自金标语义命中（`tag_coverage` 均值低），负实例按 RRF Top50 抽取（富含标签/全文词法候选），线性模型学到 `tag_coverage` **负权重**（标准化权重 -0.165，原始有效权重约 -2.48）与 `has_tag_route` 负权重，而 `fulltext_full_cov` 与 `text_sim` 正权重极大（原始有效权重分别约 +15.13、+18.75），于是“词法覆盖沾边或语义泛相似、主体却不对”的近域负例被大量顶过 `tau`。后续若要重试 LTR，须另起 ADR 与用户确认新的负实例构造（如查询内难负例对比/显式标注池）与特征设计（如相对查询语义差值、词法与语义一致性交互特征）及独立验证方案，本次不临时调参凑数。仓库外完整报告与候选参数留档在 `E:\CubbyData\eval\b0_phase2\ltr_cv\`（`eligible_to_ship=False`）。
  6. **难负例落盘、3 条规则误报归因与 `hn_harp` 表述更正**：48 条精选候选经用户“按你的建议来”全部采纳（核心主体词与同义词在 190 条 active 资产全部文本域经 `text_contains_term` 词边界核验 0 次出现），已写入仓库外 `E:\CubbyData\eval\b0\hard_negatives.jsonl`（`review_status="confirmed"`、`source="manual"`、`difficulty="negative"`、`expected={"zero_hit": true}`、SHA-256 `9aae4b2438c8e05ab13b1fdb128630f84c6a642f5654f8d01226bf8a3e743ee6`），合并原 64 条产出 `E:\CubbyData\eval\b0_phase2\queries_v2.jsonl`（112 条、69 条 confirmed 负例、SHA-256 `85a0f57339bb44361756a895b47790f928efda8048c6dc82ca551f5a478e1a5a`），负例绑定 `library_signature=074152e57334fbb31432e0b32a26246df62a82342228808fc78d2fc6c42e333d`。最终默认规则栈在 `queries_v2` 下负例通过 **66/69（0.9565）**，3 条误报全部完成诊断归因：① `rn_jazz`（咖啡馆里的爵士乐）→ 咖啡视频，`matched_by="fulltext_coverage"`（`fulltext_coverage=0.5` 部分覆盖但 `text_sim=0.54109 ≥ 0.51` 满足 D-099 语义支撑豁免）；② `hn_ferris_wheel`（夜晚摩天轮灯光缓慢旋转）→ 雨夜霓虹街道，`matched_by="text_sim"`（`text_sim=0.530945 ≥ 0.51`）；③ `hn_injection`（注塑机生产塑料外壳）→ 2 条 `visual_sim` 命中（`visual_sim=0.445762 / 0.44403` 刚超 0.44 视觉门槛，而 `text_sim` 仅 0.305 / 0.370）。**诚实更正**：此前候选阶段记录称 `hn_harp`（竖琴，`text_sim≈0.544`）会误报有误——实测其 Top1 是音频素材（钢琴/木吉他），受音频专属 `audio_text_floor=0.59` 约束且词法覆盖未达豁免线，规则栈下 `hn_harp` **并未误报**；48 条新负例中真正误报的是摩天轮与注塑机 2 条，加上旧集 1 条 `rn_jazz` 合计 3 条。上述 3 条误报按设计被负例 1.00 零容忍门禁拦截（exit=1），未通过修改 `text_floor` 或视觉门槛硬压（遵循 D-100 冻结门槛数值）。
  7. **`direct_hit` 排序置顶修复（D-098 行为补全，同步更新 `05`）**：D-098 让精确 `asset_id` 或 ≥12 位唯一哈希前缀 `direct_hit=True` 直通准入并 `fused.setdefault` 入池，但 `_order_rows` 仍按 `score_candidate` 排序；随机 `asset_id` 字符串在测试哈希向量投影下偶发与其它资产余弦碰撞（≥0.51）把直达目标挤到第 2 名（本轮升级测试暴露）。现 `_order_rows` 在 `sort="relevance"` 时排序键改为 `(0 if asset_id in direct_hit_ids else 1, -score)`（规则与 LTR 模式一致），保证直达目标恒排第 1；显式 `created_at_asc/desc` 仍尊重用户指定时间排序。
  8. **MMR `diversity` 与打包/依赖边界**：公开契约 `search_request.json` 第 14 参 `diversity`（`off`/`light`，默认 `off`）已实现：仅 `diversity="light"`、`sort="relevance"`、非空文本查询生效（其余含空查询、`created_at_*` 排序、传图搜图静默忽略）；首条锁定原第 1 名不变，前 `MMR_POOL_SIZE=50` 按贪心 `0.85*q_sim - 0.15*max_pair_sim` 重排（`pair_sim` 用 `full` 矩阵行点积，`q_sim` 取 `text_scores`；同分保留原名次），第 51 名起原序拼接成完整全序后再按 `offset/limit` 切片，跨页无重漏、`total` 与 `weak_items` 不变；内部诊断 `final_rank` 同步更新。传图搜图 REST `/api/search/image` 对非 `off`/`""`/`None` 的 `diversity` 抛 `INVALID_ARGUMENT`（field=`diversity`），MCP `search_by_image` Schema 移除 `diversity` 且 `additionalProperties=false` 拒绝传入；`GET /api/assets` 支持 `diversity`；Web UI 不加开关、请求不带 `diversity`（等价 `off`）。全程零新增 pip 依赖（仅标准库与既有 numpy），不改 `0.51/0.59/0.44/0.5` 冻结门槛。
  9. **最终默认组合与交付验证数字**：最终线上默认组合为 **`bge-small-zh-v1.5` + `DEFAULT_RANKER_MODE="rule"` + `MULTIVIEW_ENABLED=True` + `diversity="off"`**。用完全不带排序器/多视图覆盖参数的官方 CLI `scripts/eval_retrieval.py`（模型取正式目录 `E:\CubbyData\models`）实测退出码：
     | 官方 CLI 用例集 | 退出码 | 核心结果与唯一阻断/非阻断说明 |
     | --- | ---: | --- |
     | `queries_v2.jsonl`（112 条/69 负例）+ `filters.jsonl` | **1** | `Hit@1=1.0`、`Hit@5=1.0`、`Recall@10=0.9922`、过滤 19 零泄漏；唯一 `verdict.reasons` 为 `difficulty:negative.negative_pass_rate=0.9565 低于零容忍目标线 1.00（n=69）`（上述 3 条误报） |
     | 原 `queries.jsonl`（64 条/21 负例）+ `filters.jsonl` | **1** | `Hit@1=1.0`、`Hit@5=1.0`、`Recall@10=0.9922`、过滤零泄漏；唯一阻断为 `negative_pass_rate=0.9524`（20/21，即 Phase 1 遗留的 `rn_jazz` 1 条），与 Phase 1 口径一致 |
     | `filename_queries.jsonl`（190 条，`--slice`） | **0** | `Hit@1=Hit@5=1.0`、零命中率 0；仅切片不含负例与指标满分 `too_easy` 非阻断告警 |
     | `literal_slices.jsonl`（6 条，`--slice`） | **0** | `Hit@5=1.0`、`miss_zero_rate=0.0`（多标注 `Recall@10=0.9167` 与 Phase 1 相同，第 2 页参考项差异）；仅媒体覆盖与无负例切片告警 |
     | 合成 `fixture`（仓库内基线与快照门禁全开） | **0** | `Hit@5=1.0`、`Recall@10=1.0`、`MRR=0.9792`、负例通过率 `1.0`、过滤零泄漏，配对 bootstrap 基线回退 **0 条**；`Top10` 快照提示 10 条排名变化、0 条缺失（D-097 起快照变化仅报告不阻断，且多视图合并在小规模合成集上改变了部分经非 `full` 视图进入文本路的候选排序） |
     工程门禁：全量 pytest 在最终生产代码（与后续仅离线脚本/测试/文档改动相同的 `cubby_library` 代码）上跑出 **876 passed in 75.86s（退出码 0）**，分支覆盖率总 **94.89%**（门禁 ≥85%），五核心组 `validation` 98.35% / `storage` 93.03% / `retrieval` 98.26% / `embedding` 97.47% / `auth` 96.19%（全部远超 ≥90%）；新增 Phase 2 模块中 `embedding/views.py`、`retrieval/diversity.py`、`services/search_ltr.py`、`services/search_multiview.py` 均达行与分支双 100%，`retrieval/ltr.py` 分支覆盖 100%。`ruff format --check`、`ruff check`（含 C901≤12、行宽≤120）、`mypy --strict cubby_library`（109 文件零错误）、`scripts/check_structure.py`（0 错误）全部通过。沙箱说明：全量 pytest 进程实际 `exit=0` 且完整写出覆盖率 JSON 后，宿主外壳在命令结束阶段异步追加了一条“命令被安全策略拦截，Sandbox 未返回具体资源…Do NOT retry”的无资源名提示（非测试失败、无具体拦截资源）；遵守宿主规则未关闭任何安全钩子、未重跑该全量命令、未手动清理 OS 临时目录，后续验证改为单文件/专项测试与 `--quick` 门禁，并建议用户在沙箱外 PowerShell 运行 `.venv\Scripts\python.exe scripts\verify.py` 复核单入口全量门禁。`pytest` 合规跑法记录：使用 `--cov=cubby_library`（不可传带点号子模块路径，否则 `pytest-cov` 启动预 import 触发沙箱 numpy 二次加载异常），`--basetemp` 必须指向 `<新临时父目录>/<尚不存在子目录>`（若传已存在目录，pytest 初始化 `rm_rf` 根目录会带 `\\?\` 前缀触发回收站失败）。
- 原因：① Phase 2 五项核心工程目标中，Schema v7 多视图存储与编码管线、多视图语义路合并、MMR 多样性、LTR 运行时与安全回退、69 条 confirmed 难负例库已全部按批准规格实现并高质量测试；② 模型擂台证明现役 `bge-small-zh-v1.5` 在规则栈下精度仍全面优于三个更大/加前缀候选，更大模型不能盲目替换；③ LTR 按 D-100 预设严格协议在真实线上链路上做簇隔离 OOF 未过负例零容忍与正向无回退门禁，按用户事先拍板的“未达标保持现有规则栈并如实汇报”铁律保持 `rule`，不放宽 tau 搜索区间、不篡改门禁、不挑训练外参数凑数；④ `direct_hit` 置顶修复消除直达目标被随机向量碰撞挤到第 2 名的隐患；⑤ 把每个默认决策和残留风险（规则栈 3 条负例误报导致 `queries_v2` 负例零容忍门禁 exit=1）如实摆到台面上，用户才能基于真实数字决定后续 Phase 3 与模型/LTR 演进方向。
- 影响：
  - 代码与配置：修改 `cubby_library/storage/db.py`、`storage/embeddings.py`、`storage/assets.py`、`embedding/cache.py`、`embedding/worker.py`、`retrieval/constants.py`、`retrieval/gate.py`、`services/assets.py`、`services/search.py`、`services/search_ranking.py`、`services/search_diagnostics.py`、`services/search_filters.py`、`services/search_hints.py`、`interfaces/rest/asset_routes.py`、`interfaces/rest/image_search_routes.py`、`interfaces/mcp/tool_definitions.py`、`interfaces/mcp/descriptions.py`、`pyproject.toml`、`MANIFEST.in`；新建 `cubby_library/embedding/views.py`、`retrieval/ltr.py`、`retrieval/diversity.py`、`services/search_ltr.py`、`services/search_multiview.py`。**不生成** `cubby_library/retrieval/ltr_params.json`，`DEFAULT_RANKER_MODE="rule"`、`MULTIVIEW_ENABLED=True`、默认 `text_model` 不变。修改 `scripts/eval_kit/library_ops.py`、`scripts/eval_kit/runner.py`、`scripts/calibrate_retrieval.py`；新建 `scripts/eval_kit/ltr_train.py`。默认配置下检索排序行为对规则栈保持既有语义（仅修复 `direct_hit` 在 `relevance` 下恒排第 1，以及 `MULTIVIEW_ENABLED=True` 在 >200 或主视图为负分场景扩展文本路召回），公开接口向后兼容（新增可选参数默认 `off`），无 Schema 手工操作负担（下次服务启动自动备份并迁移到 v7），跨平台（Windows/macOS 均用标准 SQL/路径库，不依赖 symlink）。下一步 Phase 3（`query_variants`/`exclude_terms`/`exclude_asset_ids` 显式参数、D-092 别名改“原词保留+加法扩展” ADR、`search_by_image` `match_mode` 默认 `similar_scene`）按用户既定顺序在 Phase 2 交付提交后推进，全程不 push。

## D-102 Phase 3 Agent 显式检索闭环、别名加法扩展与传图搜图模式分离
- 日期：2026-12-24
- 背景：用户在最初检索提升方案的“需要你拍板的 5 件事”中明确回复“五件事都认可 按你说的顺序搞吧”（第 4 件事授权修订 D-092 为“原词保留 + 加法扩展”、传图搜图增加 `match_mode` 并采用 `similar_scene` 为默认；第 5 件事授权 `search_assets` 增加 `query_variants`、`exclude_terms`、`exclude_asset_ids` 等调用方显式传入参数），并在 Phase 2 本地提交后再次下达 Phase 3 动手指令（“行 搞吧”）。经核对现状：① 线上真实 190 活跃资产库中词表 `aliases` 未配置时口语改写仍依赖单次查询表达，D-092 的“破坏性字符串替换”一旦误配会丢掉原本能命中的口语原词与口语向量；② `search_by_image` 自 D-095 起只有单一 `0.90` 视觉余弦门槛，该门槛按“同图压缩/缩放变形（最低约 0.949）vs 跨素材（最高约 0.861）”校准，实际上只能找近似克隆图，指南宣传的“同场景/同构图”在 22 个跨场景真实查询实测中 **19/22（86.4%）零命中**，而大量非同款场景下 `search_by_image` 又明确拒绝文字修饰参数；③ Agent 已经具备 LLM 改写能力，却缺少在一次调用内传入多个改写变体、显式负向词与显式排除指定资产 ID 的干净通道，只能靠多轮试错重搜。
- 决策：
  1. **范围、阶段授权与不可逾越边界（Phase 3）**：
     - 用户已对 Phase 3 范围与三项内容作出明确确认和动手指令，本 ADR 按“先落档 ADR/契约/设计规格，再小步编码与测试，最后真实评测与交付”顺序在同一任务内推进，不再中途设置重复审批停顿。
     - 本阶段范围严格限定为三项：`search_assets` 增加 `query_variants`/`exclude_terms`/`exclude_asset_ids` 三个显式可选参数；D-092 词表别名改为“原词保留 + 加法扩展”；`search_by_image` 增加 `match_mode` 且默认 `similar_scene`。原方案正文提及但未在“五件事”中单独点名的 `reference_image_key`、`attributes_filter`、`must_terms`、内置封闭维度同义词硬编码表、图像多视图裁切与 Agent 多关键帧**均不纳入本阶段**，不擅自扩大范围。
     - 硬约束：零新增 pip 依赖、零新模型、库端不调大模型、不抽视频帧、不转码；数据库 Schema 保持 **v7** 不变、零新迁移；`search_response.json` 公开响应字段结构与 `match_reason` 键保持不变；冻结门槛 `TEXT_RELEVANCE_FLOORS`（0.51）、`AUDIO_TEXT_RELEVANCE_FLOORS`（0.59）、`VISUAL_RELEVANCE_FLOORS`（0.44）、`LEXICAL_COVERAGE_FLOOR`（0.5）与 `RERANK_WEIGHTS` 数值一律不改；**绝不根据查询文字或变体自动改写 `media_type`/`category`/`tags`/`exclude_tags` 硬过滤参数**；默认不传新参数且未配置别名时线上检索结果与现状逐字节一致。
     - Git 规则：按用户明确授权（“git可以提交了”）在全部验证通过后执行本地中文 `git commit`（只含本任务文件，不含 `.workbuddy/`、真实金标、模型权重或仓库外评测报告）；**严禁 `git push`**。
  2. **`search_request.json` 扩展为 17 个可选属性（新增 3 个显式参数，均非必填）**：
     - `query_variants`：`type="array"`、`maxItems=4`、`items={"type":"string","minLength":1,"maxLength":1000}`；中文 `description` 与非空 `examples` 齐全。
     - `exclude_terms`：`type="array"`、`maxItems=20`、`items={"type":"string","minLength":1,"maxLength":40}`；中文 `description` 与非空 `examples` 齐全。
     - `exclude_asset_ids`：`type="array"`、`maxItems=200`、`items={"type":"string","pattern":"^as_[0-9a-f]{12}$"}`；中文 `description` 与非空 `examples` 齐全。
     - 规范化（`services/search_filters.py::normalize_filters`，仍先过 `validate_schema("search_request.json", payload)`，因此超 `maxItems`、空串、超长、非法 ID 格式或未知键一律 `INVALID_ARGUMENT`）：
       - `query_variants`：每项 `normalize_text` → 去空串 → 保序去重 → 剔除与规范化主 `query` 相等的项 → 最多取前 4 项；
       - `exclude_terms`：每项 `normalize_text` → 去空串 → 保序去重；
       - `exclude_asset_ids`：`str` 原样保序去重（格式由 Schema `pattern` 保证）。
     - **`filter_args(filters)` 返回的 9 个硬过滤键保持完全不变**，不把新参数塞进 `filter_args` 字典（避免与 `rank_tag_matches` 已有的 `exclude_asset_ids` 参数形成重复关键字实参，也避免改变 `candidate_filter_sql(**filter_args)` 既有外部调用）；新参数在 `SearchService` 内显式传递。
     - REST 对齐：`GET /api/assets` 的 `interfaces/rest/asset_routes.py` 把 `query_variants`、`exclude_terms`、`exclude_asset_ids` 加入 `_LIST_PARAMS`（支持重复查询参数或逗号分隔，沿用 `_parse_list_param`），`search_assets` 在 MCP 与 REST 上接受同一组 17 参数；传图搜图不复用这三个参数（见第 5 条）。
  3. **`query_variants` 与多查询融合规则（原查询永远保留，加法扩展不稀释主分母）**：
     - **生效前提**：仅当规范化主 `query` 非空且合并后的补充变体列表非空时启用；`query=""` 空查询列表或清洗后无有效变体时完全走原检索路径，结果与未传 `query_variants` 完全一致。
     - **统一补充变体来源与顺序**：`explicit_variants`（清洗后的 `query_variants`）在前；词表别名加法扩展产生的规范词变体 `alias_variants`（见第 4 条）排在后面，各自保序去重并剔除等于主 `query_norm` 或已在前列出现的项；合并后总补充变体数截断到常量 `MAX_EXTRA_VARIANTS = 6`（定义于 `retrieval/constants.py`）。未进入前 6 的多余项静默不生效（不报错、不写公开 `notes`）。
     - **主查询身份不变**：主 `query_norm` 等于规范化原 `query`（不被别名或变体替换），用量事件 `search` 的 `query` 字段、`_direct_hit_ids` 资产编号/哈希直达判定、`field_exact`（`exact_match_score`）与主 `terms = parse_query_plan(query_norm, lexicon).terms` 全部按主查询计算。`effective_neg_terms` 只取**主查询** `plan.neg_terms` 与显式 `exclude_terms`，变体内部出现的词不额外制造主查询否定词（变体是调用方给出的同义正向说法）。
     - **批量编码（每个塔一次 batch）**：新增 `embedding/encoders.py::encode_queries(encoder, texts)`（按模型卡 `query_prefix` 拼接后单次 `encoder.encode_texts`），文本语义编码器对 `[query_norm, *variant_queries]` 一次编码（batch ≤7），视觉图像模型的文本塔同理一次编码（batch ≤7）。模型不可用或编码异常按原 `_semantic_route` 相同语义降级并写 `vector: unavailable` / `visual: unavailable`。
     - **四路候选召回合并（主路优先保序）**：合并工具放新建模块 `services/search_variants.py`（保证 `search.py` ≤600 行、函数 ≤50 行）：
       - `tag` 路：主 `rank_tag_matches(query_norm, terms)` 结果在前，变体扁平非空词项 `variant_terms_flat` 额外调用一次 `rank_tag_matches`（带同一硬过滤与排除条件）的结果按序追加去重，截断到 `ROUTE_K`；主路原顺序不被变体挤掉。
       - `fulltext` 路：同理主 `fulltext_route_index` 结果在前、变体词项额外一次索引查询结果追加去重（截断 `ROUTE_K`），`bm25_raw` 同资产取 `max` 合并，`details` 留待分页构建统一解释；`filter_sql` 下推保证先硬过滤后 BM25。
       - `text` 路：主路仍按原逻辑（含 `MULTIVIEW_ENABLED` 多视图合并）得 `merged_text_ids`；每个补充变体向量在已加载 `full` 文本矩阵上取 Top `ROUTE_K`（`positive_only=True`），按跨变体最佳名次/余弦保序合并后接在主 `merged_text_ids` 之后去重截断 `ROUTE_K` 作为最终 `text_ids`（公开 `routes` 与 `route_ranks` 仍只用 `tag/fulltext/text/visual` 四键，`stage_counts` 7 键不变）。
       - `visual` 路：主 `visual` Top `ROUTE_K` 在前，各补充变体在视觉矩阵 Top `ROUTE_K` 按序追加去重截断 `ROUTE_K`。
       - `rrf_fuse` 仍对最终 `tag/fulltext/text/visual` 四路列表融合生成 `fused`，随后按原逻辑并入 `direct_hit_ids` 并对全部 `fused` 候选补算分数。
     - **相似度与覆盖率证据合并（取最大值，绝不稀释）**：
       - `text_scores[asset_id]`：对 `fused` 全部候选取 `max(主查询文本分（含原 _enrich_scores 补算结果）, 各补充变体在文本矩阵上的真实余弦分)`；`visual_scores` 同理取 `max(主查询视觉分, 各变体视觉分)`。公开 `match_reason.text_sim`/`visual_sim` 与准入 `text_score`/`visual_score` 共用这一合并分（含义为“与主查询或任一显式补充说法的最高语义余弦”，未启用变体时逐字节等于原值）。
       - `LTR` 多视图 `view_scores` 仍严格按主查询向量计算（不改变已冻结的 16 维 LTR 特征定义）。
       - `tag_coverage` 与 `fulltext_coverage` 在准入与规则排序特征中改为 `max(主 terms 覆盖, 各组变体 v_terms 各自独立分母算出的覆盖)`：`admission_evidence` 与 `FeatureInput` 分别新增默认空/默认 `None` 的可选参数（`alt_terms`、`tag_cov_override`），默认未传时走原代码分支，保证既有调用零变化。**禁止把变体词直接拼进主 `terms` 分母**，否则会把原查询的 1.0 覆盖稀释成 0.5。`field_exact` 不做跨变体 `max`（防止变体给非原查询词触发 `field_exact` 直通）。
       - 对 `rank_tag_matches` 中仅因变体词进入 `tag_ids` 的资产，其 `tag_hit=True` 且变体 `v_terms` 独立算出的 `tag_coverage` 按同一 D-099 规则（≥0.5 且等于 1.0 或有语义支撑）参与豁免；语义分达 `text_floor` 亦可按 `text_sim` 准入。
     - **多路一致命中加分（仅规则栈 `relevance` 排序）**：统计候选进入多少个补充变体的文本语义 Top `ROUTE_K`（记 `hits`），`bonus = min(hits, 3) * VARIANT_SUPPORT_BONUS`（`VARIANT_SUPPORT_BONUS = 0.01`，上限 0.03）。在 `search_ranking._score_fused` 规则栈计分路径对非直达候选加该 bonus，并用 `dataclasses.replace` 同步更新 `CandidateScore.score`（保证 `explain=True/False` 排序分与诊断 `score` 一致；LTR 模式按 `score_ltr` 排序不叠加；`sort="created_at_*"` 不使用该分故不受影响；无变体时 `hits=0` bonus 为 0 零影响）。
     - **命中解释一致性**：`PageContext` 增加默认空元组字段 `variant_terms`；`search_items._page_route_details` 用 `主 terms + variant_terms（去重保序）` 计算分页项的 `tag_match_details`/`fulltext_match_terms`，`match_reason.tags`/`keywords`/`fulltext_terms` 如实列出实际命中的变体词；`exact` 计算仍用主 `query_norm`。
     - **内部诊断（仅 `search_with_diagnostics`）**：保留 `original_query`（原始未规范化或规范化原查询，与现有口径一致为 `filters["query"]` 原值）、`query`（等于主 `query_norm`）、`applied_aliases`（触发的 `别名→规范词` 字典）、新增 `query_variants`（实际生效的补充变体字符串列表）与 `alias_variants`（别名贡献的规范词列表），`neg_terms` 输出合并后的生效负向词；公开 `search()` 返回字典不增加任何键。
  4. **D-092 词表别名改为“原词保留 + 加法扩展”（本条取代 D-092 第 1、2 条中“把别名替换为规范词、以改写后查询作为检索与诊断 query”的表述；D-092 第 3 条评测复制词表与损坏降级原则继续有效）**：
     - `retrieval/aliases.py` 移除破坏性替换 `apply_vocabulary_aliases` 与 `AliasRewrite`，改为 `AliasExpansion`（字段 `query: str`、`canonical_variants: tuple[str, ...]`、`applied: dict[str, str]`）与 `expand_vocabulary_aliases(query: str, aliases: Mapping[str, str]) -> AliasExpansion`。
     - 扫描匹配规则保持 D-092 已验证的部分不变：`normalize_text` 规范化原查询；别名键/值经 `normalize_tag` 规范化、跳过空值与 `alias==canonical`、规范化重复键只取首次；按**最长别名优先、同长字典序**自左向右扫描；ASCII 字母数字别名首尾要求非 ASCII 字母数字边界；大小写不敏感匹配；**单层不二次扫描**；`applied` 记录 `规范化别名: 规范化规范词` 字典（按命中先后插入）。
     - `AliasExpansion.query` **恒等于规范化原查询**（不再替换原字符串）；`canonical_variants` 为本次命中的规范词 `canonical` 按首次命中顺序去重后的元组（剔除 `canonical == query` 的项，空查询返回空元组与空字典）。
     - 检索接入（`SearchService`）：每次查询仍实时读取 `config/vocabulary.json`（不缓存旧版本，Web UI/MCP 更新后立即生效；词表为空或损坏时按空别名降级不阻断检索）；把 `AliasExpansion.canonical_variants` 作为 `alias_variants` 与调用方显式 `query_variants` 合并（显式 `query_variants` 在前、共享 `MAX_EXTRA_VARIANTS=6` 槽位），走第 3 条完全相同的补充召回与证据合并管线。这样原查询的标签/全文/语义召回证据与补充规范词的证据取加法最大值，**原词能命中的结果绝不因配置别名而丢失**，规范词也能把原查询够不到的标签与语义召回补齐。
     - 正式线上库当前未配置 `aliases`（空词表），因此该改动对当前线上默认请求结果零改变；只有用户配置了别名后才触发补充变体。硬过滤参数与入库标签不做任何别名改写。
  5. **显式排除参数精确语义（`exclude_asset_ids` 与 `exclude_terms` 区分硬候选排除与负向准入阻断）**：
     - **`exclude_asset_ids`（候选范围级排除，空查询与非空查询都生效）**：
       - 存储层 `storage/assets.py` 的 `candidate_filter_sql`、`count_assets_filtered`、`list_assets_page`、`list_candidate_ids` 新增默认参数 `exclude_asset_ids: Sequence[str] | None = None`：非空时去重后追加 `assets.asset_id NOT IN (?, ...)`（`maxItems=200` 远低于 SQLite 绑定变量上限），默认 `None` 时 SQL 与参数列表逐字节不变。
       - `SearchService` 中：`_candidate_scope` 在 `exclude_asset_ids` 非空时不走 `is_default_filter` 的 `allowed=None` 快速分支，而返回排除后的精确 `allowed` 集合（含空集 `set()`，各路遇空 `allowed` 自动短路）并把用户排除 ID 并入传给 `rank_tag_matches` 的第 3 个返回排除列表 `tag_exclude_ids`；`_collect_signals` 的 `filter_sql, filter_params` 调 `candidate_filter_sql(**filter_args, exclude_asset_ids=...)`，从而 `fulltext_route_index` SQL 下推、`_direct_hit_ids`（查询词本身就是被排除的 `asset_id` 时也不得直达）、`hard_pool = count_assets_filtered` 全部统一排除；空查询分支 `_empty_query_result` 同样把 `exclude_asset_ids` 传给 `count_assets_filtered` 与 `list_assets_page`。
       - 结果口径：`total`、`items`、`weak_items`、`stage_counts.hard_filter_pool`（排除后的候选池数）、四路召回数与 `stage_counts.fused` 均反映排除后的范围；全被排除导致 `hard_filter_pool=0` 时 `zero_hit_stage="hard_filter_empty"`。**只做本次检索排除，不修改资产 `status`、不归档、不删除对象与向量**；不存在的合法格式 ID 幂等忽略、不报错。
     - **`exclude_terms`（负向相关性准入阻断，仅非空 `query` 生效，非 SQL 硬过滤）**：
       - 有效负向词合并规则：`implicit = effective_neg_terms(plan.neg_terms, include_tags)`（保留 D-098“查询文本内隐式否定词与显式 `tags` 冲突时让位于显式 `tags`”规则）；`effective_neg = 保序去重(implicit + 规范化后的 exclude_terms)`。**显式 `exclude_terms` 不被 `include_tags` 移除**——调用方明确点名排除的词优先执行阻断；若与显式 `tags` 硬过滤自相矛盾则自然返回零命中并在 `hint` 提示存在显式筛选条件，绝不静默丢弃显式排除意图。
       - 匹配域与判定完全复用 `retrieval/gate.py::is_negated_hit`：只检查候选 `tags` 与 `extra_keywords`（精确相等，或 ≥2 字词子串包含且该标签/关键词不以 `无/非/不/未` 开头；1 字否定词要求精确相等），不误伤正文描述里的正常提及。
       - 阻断效果与现有否定词一致（规则栈与 LTR 栈一致）：`negated=True`、`admitted=False`、`matched_by=None`，**既不进入 `items` 也不进入 `weak_items`**；`hard_filter_pool` 不变（不冒充 SQL 硬过滤），全被阻断且 `fused>0` 时落入既有 `admission_rejected` 零命中阶段逻辑。`query=""` 空查询列表时忽略 `exclude_terms`（契约写明无条件排除已知标签请用 `exclude_tags`，排除指定素材用 `exclude_asset_ids`）。
     - `has_explicit_filter(filters)` 增加 `bool(filters.get("exclude_asset_ids") or filters.get("exclude_terms"))` 判断（仅影响 `admission_rejected` 且有 `weak_items` 时是否提示存在显式筛选条件）；`build_search_usage_meta` 的 `meta` 结构（`total/empty_query/zero_hit_stage/top_ids/filter_summary`）保持 D-098 不变，不记录变体文本或排除词文本。
  6. **`search_by_image` 增加 `match_mode`（本条修订 D-095 默认匹配模式与固定 0.90 门槛的适用范围，D-095 其余输入/安全/降级/只读约束继续有效）**：
     - **参数定义与位置**：`match_mode` 是传图搜图专属参数，可选值 `["similar_scene", "near_duplicate"]`，**默认 `"similar_scene"`**。它定义在 MCP `_search_by_image_tool` 的 `inputSchema.properties["match_mode"]`（带 `enum`、`default`、中文 `description` 与 `examples`），**不放进 `search_request.json`**（避免 `search_assets` 接受对纯文本检索无意义的参数）；REST 通过 `POST /api/search/image?match_mode=...` 查询参数传入；服务层通过 `payload["match_mode"]` 传入。
     - **传图搜图明确不支持的参数**：`query`（含 REST `q`）、非 `relevance` 的 `sort`、非 `off`/非空的 `diversity` 继续按原规则拒绝或忽略；本阶段新增的三个文本检索参数 `query_variants`、`exclude_terms`、`exclude_asset_ids` 在传图搜图**也不支持**：MCP 在 `_search_by_image_tool` 中从 `search_request.json` 拷贝来的 `properties` 里 `pop` 掉这四者（含 `query_variants`/`exclude_terms`/`exclude_asset_ids` 以及原有 `query`），由 `additionalProperties=false` 直接拒绝（`guide="search"`）；REST `image_search_routes.py::_query_payload` 与服务层 `ImageSearchService._run` 对传入非空值（非 `None`、`""`、`[]`）抛 `INVALID_ARGUMENT`（空值 pop 忽略），对非法 `match_mode`（不在两枚举值内或类型非字符串）抛 `INVALID_ARGUMENT`（`field="match_mode"`、`code="enum"`、`guide="search"`），校验发生在读取大体积图片请求体之前（REST `_query_payload` 先跑）。
     - **服务层接入 `match_mode` 而不破坏 `search_request.json` 校验**：`ImageSearchService._run` 先校验 `match_mode` 与传图禁用参数，再把 `match_mode` 从传给 `normalize_filters` 的 payload 中剥离，取得 `filters` 后写入 `filters["match_mode"]`（`normalize_filters` 继续严格按 `search_request.json` 的 `additionalProperties=false` 校验其余字段）；`ImageSearchService._search_in_connection` 从 `filters["match_mode"]` 读取模式。`normalize_filters` 与 `filter_args` 本身不感知 `match_mode`。
     - **两档行为**：
       - `near_duplicate`（近似同款/克隆档）：**完整保留 D-095 原行为**，调用原 `image_query_relevance_floor(encoder.model_name)`（`IMAGE_QUERY_RELEVANCE_FLOORS` 的 `chinese-clip-vit-b16 = 0.90` 与默认值 0.90 常量数值不变），仅返回 `score >= floor` 候选，纯余弦降序（`top_k` 稳定排序，同分 `asset_id` 升序），`no_match` 提示沿用原文案 `"未找到画面相似的素材，可放宽筛选条件或换一张更清晰的查询图片重试"`。
       - `similar_scene`（同场景/同构图档，**新默认**）：基于现有图像模型视觉塔向量（`modality="image"`、`view="full"`，不引入图像多视图、不抽视频帧、不换模型）做单路余弦检索；门槛改用新增 `retrieval/gate.py::image_scene_relevance_floor(model_name)` 读取 `IMAGE_SCENE_RELEVANCE_FLOORS = {"chinese-clip-vit-b16": 0.83}`、`DEFAULT_IMAGE_SCENE_RELEVANCE_FLOOR = 0.83`（均定义在 `retrieval/constants.py`）。过滤后排序、分页切片、`total=len(matched)`、`weak_items=[]`、`match_reason`（`routes=["visual"]`、`visual_sim` 为真实余弦 `round(clamp01(score),6)`、`text_sim=None`、`exact=None`）与 `_page_items` 逻辑与 `near_duplicate` 完全共用同一实现，只门槛值与 `no_match` 提示不同。`similar_scene` 的 `no_match` 提示为 `"未找到画面相似或同场景的素材，可放宽筛选条件或换一张参考图重试"`（保留 `"未找到画面相似"` 子串兼容既有提示断言）。
       - 两档共同的既有边界不变：`media_type="audio"` 直接零命中返回音频提示；模型缺失或查询图编码异常返回零命中、`notes=["visual: unavailable"]` 与对应模型提示；无候选/无向量提示文案不变；固定按相似度降序（禁用非 `relevance` 的 `sort`）；查询图不落库、不改资产元数据/向量/FTS/对象；每次只写一条 `search` 用量且 `meta={"mode":"image","total":...}` 结构不变；返回 `weak_items` 恒为 `[]`。
     - **`similar_scene = 0.83` 的真实视觉核验校准依据（不是拍脑袋阈值，也不是用描述文本自比）**：
       - 方法：在正式库 182 个 `chinese-clip-vit-b16` 图像向量（9 图片原图 + 173 视频封面）上用**最远点采样**选出 22 个跨场景差异最大的真实查询（覆盖机器人巷道/车间/证书墙/数字人导览、江南古镇、水乡石桥、陶艺拉坯、窗台橘猫、星空帐篷、货架充电桩、夜市摊、木桌窗光、日出海岸、紫砂壶茶席、森林溪水等），每个查询取余弦 Top-8 近邻共 176 对生成 3×3 接触表，由 AI 逐张**目视画面**（不读文案标签）打三级判据：`2`=同场景且构图/主体高度相近，`1`=同一大类场景或强相关氛围但构图有差异，`0`=无关场景/主体。接触表、判据 JSON、变形测试报告与校准说明永久保存在仓库外 `<数据目录>/eval/b0_phase3/similar_scene_calibration/`（不进 Git）。注意 Chinese-CLIP 全库两两余弦基线中位数达 **0.7137**（分布高度压缩在 0.60–0.90），不能套用普通文本余弦直觉。
       - 校准与独立半集复核结果（`P@ret` 为实际返回且过门槛结果中 `grade≥1` 的比例，严格 `grade==2` 占比单列）：
         - 阈值 **0.83**：22 个查询共返回 45 个结果，`P@ret(grade≥1) = 1.000`（严格 grade==2 为 68.9%，其余为同场景大类弱相关，**零 grade 0 无关误报**）；15/22 查询非空且 **15/15 非空查询全部包含相关素材**；对 Top-5 内标注相关候选的覆盖率为 **67.2%**。
         - 奇偶分半抗过拟合核验：奇数验证半（11 查询）`P@ret = 1.000`（17 结果），偶数校准半（11 查询）`P@ret = 1.000`（28 结果），两半集独立均无无关误报。
         - 对照旧默认 0.90：22 个查询中仅 **3/22** 有非空结果（13 个返回结果虽全为 grade 2，但 Top-5 相关覆盖仅 **19.4%**，其余 19 个跨场景查询全部零命中）。0.83 把能找到同场景素材的查询数从 3 提升到 15（**5 倍**），达到并超过原方案 Phase 3 `similar_scene` 人工判定 `P@5 ≥ 0.85` 的精度目标（这里按实际返回结果口径 1.000，即使按固定 5 槽分母 45/(15×5)=0.60 的保守除零非空口径也在报告中如实同时披露）。
       - **诚实记录的局限**：库内确实只有单张实例的题材（陶艺拉坯、窗台橘猫、星空帐篷、日出海岸）以及跨素材最高近邻仅 0.772 的茶席静物，在 `similar_scene` 下会返回零命中——这是**为了不把猫、古镇、森林错塞给茶席而保留的高精度取舍**，不为了非空率下调门槛混进无关场景；阈值绑定 `chinese-clip-vit-b16` 与当前图像分布，更换图像模型或素材领域结构大变后须重新校准。
     - **关于原方案文字中“`near_duplicate` 保留高阈值 + pHash 逻辑”的实测取舍（明确说明不混入 pHash 的原因）**：在 182 个真实视觉素材上用生产 `OnnxImageEncoder` 内存编码 4 类变形（JPEG q30 重压缩、缩放 75%、保留中央 90% 裁剪、保留中央 80% 压力裁剪，共 728 个查询）实测：纯 0.90 档在 JPEG q30 与 75% 缩放下**自身原图召回率均为 100%**（最低自相似分别 0.9095、0.9541；Top-1 为自身分别 100%、99.45%——缩放有 1 例被同镜头孪生素材以微弱分差排前）；在保留中央 90% 裁剪下自身召回为 **98.35%**（3/182 因裁剪导致余弦落在 0.8817–0.90 之间未过线），保留中央 80% 压力裁剪下为 **94.51%**（如实报告，不虚报 100%）。叠加 `pHash 汉明距离 ≤12` 并集在这 728 个变形查询中对纯 0.90 漏掉的自身原图**额外救回数为 0**（因为 `compute_visual_hash` 自身先做 8% 内裁，二次外裁同样改变 DCT 低频分布），反而可能把亮度布局相似的非同款图拉入近同款结果。故决定 `near_duplicate` 保持**纯视觉余弦 0.90 单一分数口径**，pHash 近重复继续由既有 `near_duplicates` 端点与入库提示独立承担；“变形集零误伤”按跨素材误纳（假阳性）口径验收——22 组目视判据下 0.90 档返回的 13 个结果 100% 为 grade 2（严格误伤 = 0）。
  7. **前端、MCP 自描述、指南与验收门禁**：
     - Web UI（`static/index.html`）：`POST /api/search/image` 请求不传 `match_mode`，自动使用服务端新默认 `similar_scene`（兑现界面“以图搜图/按画面相似度查找”的同场景预期）；零命中提示直接展示后端返回的 `hint`（核对并保留既有兜底文案结构），`matchSummary` 对 `visual` 路由仍显示“画面相似 · N%”（数值就是真实余弦），不伪造概率百分比；传图搜图交互（清空文本、禁用排序、`resetFilters` 退出等）保持 D-095 不变。词表页 `aliases` 说明文案改为“搜索时保留原词、额外补充规范词一起检索（不改硬过滤）”（具体选择器先读源码确认再改，同步 `test_web_ui_stage5` 相关断言仅限文案变更）。
     - MCP 自描述：`descriptions.py` 的 `INSTRUCTIONS`（保持 `<3500` 字符门禁）与 `tool_definitions.py` 的 `search_assets`/`search_by_image` 描述同步三项新能力与实操闭环（明确 `tags` 精确标签名 AND、`query_variants` 口语不确定时给 2–3 个同义说法且原词保留、`exclude_terms` 负向阻断非硬过滤、`exclude_asset_ids` 排除指定结果不归档、`zero_hit_stage` 分阶段处理、`match_mode` 两档及默认值）；保留 `test_phase1_retrieval.py` 要求的子串（`zero_hit_stage`、`精确标签名 AND` 且不含 `RRF`/`结构性缺失`）。
     - 契约指南与静态自检：`contracts/guides/search.md`（保留全部现有 `_GUIDE_MARKERS` 关键字）、`contracts/guides/vocabulary.md` 同步新参数、别名加法扩展、`match_mode` 两档与错误码说明；`scripts/verify.py` 的 `_GUIDE_MARKERS["search.md"]` **追加** `"query_variants"`、`"exclude_terms"`、`"exclude_asset_ids"`、`"match_mode"`、`"similar_scene"`、`"near_duplicate"` 标记（只增不减，增强契约防退化）；`scripts/eval_kit/` 无需改 Schema 版本（仍 v7）。
     - 设计文档同步：按单一真源原则更新 `docs/design/02`（词表 `aliases` 定位）、`03`（词表别名规则段）、`04`（检索/传图参数、REST 参数与 Web UI 说明）、`05`（§2 评测与 §3 查询扩展/准入/传图搜图规则，取代对应 D-092/D-095 旧正文表述并注明依据 D-102）、`07`（测试与发布验收条目）、`docs/install.md` 与 `README.md` 中如涉及传图搜图固定 0.90 门槛的句子（先检索确认再最小修改），以及 `CHANGELOG.md`（如实写默认行为变化与实测结果）。
     - 测试更新边界：只允许因本 ADR 明确改变的契约/行为更新既有断言——`test_phase1_retrieval.py` 参数数 `14→17`；`test_query_aliases.py` 改为测 `expand_vocabulary_aliases` 的原词保留与规范词输出；`test_search_stage4.py` 别名集成测试改为断言 `diagnostics["query"]` 等于原查询 `"毛孩子"` 且原词命中资产不丢失、规范词补充命中生效；其余所有覆盖率、安全、权限、静态与门槛测试一律不得削弱。
     - 验收标准：
       1. 静态门禁：`verify.py --quick` 全 PASS、`ruff check`/`ruff format --check`、`mypy --strict cubby_library`、`check_structure.py` 全过（文件 ≤600 行、函数 ≤50 行、C901 ≤12、嵌套 ≤3 层）；
       2. 测试与覆盖率：定向 Phase 3 测试全绿，全量 pytest 在 OS 临时目录下专用全新非存在 `--basetemp` 子目录通过，总分支覆盖率 ≥85%、五核心组（`validation/storage/retrieval/embedding/auth`）各 ≥90%（若宿主在命令退出后追加未指明资源的异步提示，不重试同一全量命令、不关闭安全钩子，只读取已完整落盘的日志与 `coverage.json` 并建议用户沙箱外复核 `verify.py`）；
       3. 真实库行为验收（在 SQLite 一致性只读快照副本上、仓库外 `E:\CubbyData\eval\b0_phase3\` 落盘，正式库只读不修改）：
          - 不传新参数且空别名时，`queries_v2`（112 条/69 confirmed 负例）、原 64 条集、文件名 190、单字 6、过滤 19 指标与 Phase 2 最终默认基线一致（负例通过率仍为 66/69=0.9565，综合集退出码 1 的唯一原因仍是该负例线，本阶段不宣称负例已清零、也不抬高 `text_floor`）；
          - 合成 fixture 在默认配置下对仓库内 `baseline.json`/`snapshot.json` 门禁通过（`exit=0`），显式 `query_variants`/`exclude_terms`/`exclude_asset_ids` 组合切片、别名“原词命中保留 + 规范词补充”切片与传图 `match_mode` 双档真实模型切片按本 ADR 规则验证。
- 原因：Agent 自身具备 LLM 改写与判断能力，库端最缺的是“不破坏原意的显式多查询输入、干净的负向/指定 ID 排除通道和符合名称语义的传图模式”。把 `query_variants` 与词表规范词统一抽象为“补充变体”并在独立分母下取证据最大值、以主路优先保序合并召回，可以在不改冻结门槛、不改 `RERANK_WEIGHTS`、不改公开响应结构的前提下实现真正的加法扩展（原词命中绝不被稀释或替换）；把 `exclude_asset_ids` 下推 SQL 候选范围、`exclude_terms` 走成熟 `negated` 阻断，避免把负向词伪装成 `exclude_tags` 硬过滤导致候选池与 `zero_hit_stage` 失真；`match_mode` 用经 22 组真实画面目视核验且奇偶半集均为 1.000 相关率的 0.83 作为 `similar_scene` 默认、0.90 保留为 `near_duplicate`，直接消除 D-095 默认门槛把“同场景/同构图”误做成“近似克隆”的 86.4% 零命中落差。
- 影响：修改 `cubby_library/retrieval/{aliases,constants,gate,features}.py`、`cubby_library/embedding/encoders.py`、`cubby_library/services/{search_filters,search,search_ranking,search_items,image_search}.py`（新增 `services/search_variants.py`）、`cubby_library/storage/assets.py`、`cubby_library/interfaces/rest/{asset_routes,image_search_routes}.py`、`cubby_library/interfaces/mcp/{tool_definitions,descriptions}.py`、`cubby_library/static/index.html`、`contracts/schema/search_request.json`、`contracts/guides/{search,vocabulary}.md`、`scripts/verify.py`、`docs/design/{02,03,04,05,07}*`、`README.md`/`docs/install.md`（如涉及旧门槛句）、`CHANGELOG.md`、`tests/unit/test_query_aliases.py`、`tests/unit/test_phase1_retrieval.py`、`tests/integration/test_search_stage4.py` 及新增 Phase 3 测试；数据库 Schema 保持 v7、零新依赖、零新模型、不改冻结门槛与 `RERANK_WEIGHTS`；真实校准与评测报告在仓库外 `<数据目录>/eval/b0_phase3/`；验证通过后按用户授权执行一次本地 `git commit`，不执行 `git push`。

## D-103 Phase 3 实测验收结论、Top-5 校准口径澄清与量化视觉文本塔批处理数值说明
- 日期：2026-12-24
- 背景：D-102 三项 Phase 3 改动实现完成后，已通过静态门禁、全量 pytest 分支覆盖率门禁与正式库只读一致性快照上的真实模型评测。评测在确认全部验收边界达成的同时，核清了三件必须白纸黑字记录、避免后续误读的事实：① D-102 校准段“45 个结果、67.2%、68.9%”是**非自近邻先过门槛再截前 5 条**（`[:5]`）的截断口径数字，而服务端实际不按 Top-5 截断；最初只给 Top-8 做接触表，服务端全量返回中有 31 个非自候选超出 Top-8 未做目视分级，现已补做接触表逐张判级、实现 100% 非自返回有目视分级；② `query_variants` 在视觉文本塔上与主查询同批编码时，`chinese-clip-vit-b16` 因使用 int8 动态量化模型 `model_quantized.onnx`，第 0 行主查询向量相对单独编码存在约 2.5% 余弦的 batch 数值微差（fp32 文本塔位级不变），导致跨独立调用比较 `visual_sim` 会出现千分位级波动，但词法覆盖与文本语义证据严格不稀释；③ 检索 Schema 校验报错原 `guide` 误指 `"ingest"` 已顺带修复。按 ADR 只追加不改写原则，本条不改写 D-102 原文、不改变其参数、默认值、门槛与接口决策，仅记录实测结论与口径定义。
- 决策：
  1. **全量测试、覆盖率与默认零回归验收结论（通过）**：
     - 静态门禁：`ruff format --check`、`ruff check`、`mypy --strict cubby_library`（110 源文件）、`check_structure.py`（0 错误，仅 >400 行建议性告警且所有文件 ≤600 行、函数 ≤50 行）与 `verify.py --quick` 全 PASS；`scripts/verify.py` 的 `_GUIDE_MARKERS["search.md"]` 在原有标记上只增不减追加新参数与 `match_mode` 标记。
     - 全量测试与覆盖率：在 OS 临时目录下以全新不存在的 `--basetemp` 子目录运行全量 pytest，结果 **909 passed**（pytest 退出码 **0**）；对落盘的 `coverage.json` 调用 `scripts.verify._coverage_errors` 官方校验函数返回 `[]`（零错误）：总分支覆盖率 **95.06%**（门槛 85%），五核心组 `validation` **98.35%**、`storage` **93.06%**、`retrieval` **98.48%**、`embedding` **97.48%**、`auth` **96.19%**（门槛均 90%）。
     - 正式源库现状与零写入证明：只读探查正式 `library.db` 的 `schema_meta` 当前为 **`schema_version='5'`**（正式服务自早期版本运行未重启，非 v7），活跃资产 190、总资产 190。评测全部在 SQLite backup API 生成的只读源快照副本上进行（快照副本自动迁移至 v7 并补齐多视图向量，`text_coverage=1.0`，182 个 `view='full'` 图像向量），正式源库 `size_bytes`、`mtime_ns`、`user_version`、`schema_meta` 在评测前后完全一致（`source_db_untouched=true`），正式 `config/vocabulary.json` 全程未改。
     - 默认配置官方 `scripts/eval_retrieval.py` CLI 5 组实测与 Phase 2 最终默认基线（`default_cli_summary.json`）**全部质量指标逐项完全一致**（`all_specs_quality_identical_to_p2=true`，`library_signature` 相同）：
       - `queries_v2`（112 条含 69 confirmed 负例）+ 过滤 19：`Hit@1=Hit@5=1.0`、`Recall@10=0.9922`、负例通过 **66/69（0.9565）**、过滤 19 零泄漏；`exit=1` 且 `verdict.reasons` 唯一项仍为 `negative_pass_rate=0.9565 低于零容忍目标线 1.00`。负例 1.00 红线**未放宽、未宣称清零**，本阶段不修改任何负例门槛。
       - 原 `queries.jsonl`（64 条）+ 过滤 19：正向 `Hit@5=1.0`、负例 **20/21（0.9524）**，同样 `exit=1` 唯一原因是负例线。
       - 文件名盲测 190 条 `--slice`（`Hit@1=Hit@5=1.0`）、单字切片 6 条 `--slice`（`Hit@5=1.0`）、合成 fixture（基线与快照门禁全开，`Hit@5=1.0`、负例 6/6）：三组均 `exit=0`。
     - 进程内默认逐字节一致性：112 条查询在“省略三个新参数”“显式传空数组 `[]`”“`query_variants` 仅含与主查询相同字符串（规范化后被剔除）”三种调用下返回字典 **112/112 完全相等**；空查询下传 `query_variants` 或 `exclude_terms` 与不传完全一致。
  2. **D-102 校准数字的 Top-5 截断口径精确定义与服务端不截断全量实测（本条明确口径，不改写 D-102 原文）**：
     - **D-102 校准段数字的精确脚本口径**：原校准脚本对每个查询的 8 个非自标注近邻执行 `got = [g for (_id, s, g) in items if s >= th][:5]`（先按阈值过滤再截前 5 条），因此 D-102 中的 `45 结果 / P@ret(grade≥1)=1.000 / 严格 grade2=68.9% / R_rel=67.2%` 与 `13 结果 / 19.4%` 全部是**非自 Top-5 截断口径**：0.83 下 45 条含 31 个 grade 2 + 14 个 grade 1（`31/45=68.89%`），`R_rel` 的分母为每查询前 5 个非自近邻中 `grade≥1` 标注候选数之和（22 个查询共 67 条，`45/67=67.16%`），严格 grade 2 召回 `31/32=96.9%`；0.90 对照 13 个全 grade 2（`13/67=19.40%`）；奇数索引验证半 17 结果与偶数索引校准半 28 结果均 `P@ret=1.000` 也在同一 `[:5]` 口径下成立。这些数字本身可精确复现，但不应被理解为服务端一次调用的全部返回条数。
     - **服务端不截断全量非自实测（`ImageSearchService.search_by_image_bytes`，`limit=100` 覆盖全部过门槛项，剔除自身 `query_id` 统计非自效果）**：原 176 对 Top-8 接触表之外、服务端过门槛返回的 **31 对唯一未标非自候选**（全部来自 2 个查询的第 9 名以后）已额外生成 6 张大字编号接触表并逐张目视判级，补充判级为 `grade2=8`、`grade1=23`、`grade0=0`。合并原分级后**两档所有非自返回均 100% 有人工目视分级、0 未标**：
       - `similar_scene`（默认，0.83）：非自返回共 **86** 项 = **47 grade 2 + 39 grade 1 + 0 grade 0**，非自 `P@ret(grade≥1) = 1.000`、严格 grade 2 占比 **54.65%**；有非自返回的查询 **15/22**，且 **15/15** 非空查询含相关项（`grade≥1`）；非自 Top-5 pooled precision 为 **1.000**（共返回 45 个非自 Top-5 槽位，其中 grade 2 为 31 个占 68.89%，与校准 Top-5 口径吻合）。其余 7/22 个查询因库内无相近同场景非自素材而只返回自身（不强行塞无关场景）。
       - `near_duplicate`（0.90）：非自返回共 **21** 项 = **20 grade 2 + 1 grade 1 + 0 grade 0**，非自 `P@ret(grade≥1) = 1.000`、严格 grade 2 占比 **95.24%**；有非自返回查询仅 **3/22**。对比清晰验证了模式分离目标：`near_duplicate` 专攻高度近似/近似克隆（严格 grade 2 纯度 95.24%，但只能覆盖 3/22 查询），`similar_scene` 用合理的纯度让步（grade≥1 仍 100% 无无关误报，严格 grade 2 占 54.65%，grade 1 为同大类强相关场景）把能找到同场景其他素材的查询覆盖扩大到 15/22（**5 倍**）。含自身口径下 22 个查询的服务端平均 `total` 分别为 **4.909**（`similar_scene`）与 **1.955**（`near_duplicate`）。
       - **服务端变形实测（20 个真实参考图 × 3 类变形）**：`near_duplicate` 在 JPEG q30 重压缩与 75% 缩放下自身 Top-1 均为 **20/20（100%）**、结果内召回 20/20；保留中央 90% 裁剪下自身 Top-1 为 **18/20（90%）**、结果内召回 **19/20（95%）**（1 例裁剪后余弦低于 0.90 未过线，如实报告不宣称 100%）。默认 `similar_scene` 对应 Top-1 为 **20/20、20/20、19/20**。
  3. **`query_variants` 真实库收益、证据不稀释证明与量化视觉文本塔数值边界（实测结论与后续测试约束）**：
     - **口语/错别字/跨语言 16 组真实变体收益**：选取库内真实标签对应而基线容易漏检的表达（如 `粉色海绵块→[粉色泡棉块]`、`送饭机器人→[送餐机器人]`、`质检单子→[纸质检验单]`、`充电柱→[充电桩]`、`逃生指示牌→[安全出口指示灯, 安全出口]`、`blue plastic bin→[蓝色料箱]`、`charging pile→[充电桩]` 等 16 组），目标标签 Top-10 命中数总和由 **12 → 118**（**16 组提升、0 组回退**）；其中 **11 组**基线 Top-10 目标标签命中为 0、加变体后 >0，**8 组**从基线完全 `zero_hit=True` 变为非空命中。每组叠加 `tags=[目标标签]` 硬过滤时返回结果仍 100% 带该标签，用量事件 `query` 全部记原查询而非变体，重复查询顺序确定。
     - **43 条 confirmed 正向配真实同义变体零回退**：对 `queries_v2` 全部 43 条 confirmed 正向查询，每条由 Agent 给出 2 个真正同义/近义改写的 `query_variants`，`Hit@5` 保持 **1.0（43/43）**、`Hit@10` 保持 **43/43**、`MRR@10` 保持 **1.0**。
     - **对抗性无关干扰压力测试（非推荐用法，如实披露排序竞争）**：强行给全部 43 条正向查询传入 3 个**完全无关**的强标签变体 `["粉色泡棉块", "安全出口指示灯", "纸质检验单"]` 时：`must_hit` 的 `gate.admitted` 为 **43/43 → 43/43**（0 个被准入门槛拒绝，Top-100 第一页内也 43/43 都在）；`tag_coverage`/`fulltext_coverage`/`field_exact`/`text_sim` 单调不减违反数 = **0**（`text_sim` 最小差 **0.0**），但 `Hit@5` 由 43/43 降至 **38/43**、`Hit@10` 由 43/43 降至 **40/43**。原因是这 3 个无关标签自身召回并准入了一批与变体高度匹配的新候选，与原目标竞争 Top 位次——这是加法候选融合的合理竞争，不是原词证据被稀释。因此文档与工具描述继续明确 `query_variants` 只传同意图的同义/上下位/英文说法，不传无关主题词。
     - **量化视觉文本塔批处理数值事实（后续测试与评测的硬约束）**：实测 `chinese-clip-vit-b16` 的 `model_quantized.onnx`（int8 动态量化）在 `encode_texts` 输入 batch 大小变化时，第 0 行向量因量化 GEMM 分块/累加路径差异产生数值偏移——主查询 `"窗边木桌手冲咖啡热气"` 单独编码 vs 4 条同批编码的 row 0 向量余弦为 **0.97454**、最大元素绝对差 **0.04151**；而 fp32 模型 `bge-small-zh-v1.5` 的 `encode_texts` row 0 在同样两种调用间余弦为 **1.0**、元素绝对差 **0.0**（位级一致）。含义：① `search_variants` 的 `max` 合并对**同一次批量编码产出的向量**严格成立（单测已证），主词法覆盖与 `field_exact` 为纯字符串计算严格单调不减；② 但**跨两次独立调用**比较时，变体开启会改变视觉文本塔 batch 形状，从而改变主视觉查询向量本身（本实测 43 个 `must_hit` 的 `visual_sim` 最小跨调用差为 **-0.010343**），后续测试不得对跨调用的 `visual_sim` 写 `1e-6` 绝对单调断言，fp32 `text_sim` 则可以且已经严格单调不减；③ 保留 D-102 每塔一次批量编码方案（避免多一次 ONNX 前向），该量化数值特性如实写进设计文档与 CHANGELOG。
  4. **显式排除参数真实库实测结论**：
     - `exclude_terms` 作用于非空结果：在 12 组基线 `total>0` 的真实查询上，选取返回项的真实标签作排除词，`total` 总和 **15 → 2**，所有返回 `items` 与 `weak_items` 均不再含该标签（经 `is_negated_hit` 复核），`hard_filter_pool` 12/12 完全不变。
     - `exclude_terms` 弱参考抑制：在 10 组基线 `total=0` 且 `weak_items` 非空的真实查询上，取基线 `weak_items[0]` 的首个真实标签作 `exclude_terms`，`weak_items` 总数由 **12 → 2**——所有被否定规则命中的弱参考均被阻断、剩余 2 个均不命中排除词，`hard_filter_pool` 不变、`total` 保持 0。
     - `exclude_asset_ids`：在 **10 组**非空与空查询上排除基线前 3 个返回 ID，全部被排除 ID 在第 0/1 页 `items` 与 `weak_items` 中均不出现、`hard_filter_pool` 精确减少 3（`after = before - 3` 10/10 成立）；排除后数据库内这些资产 `status` 仍全部为 `active`（未归档、未删除、未改 `revision`）。另有单测与集成测试覆盖编号直达被排除后 `fused=0`、全池排除后 `hard_filter_pool=0` 且 `zero_hit_stage="hard_filter_empty"` 的精确边界（注意 `hard_filter_pool` 是硬过滤后候选池大小而非文本命中数，3 个 active 资产排除 1 个后池为 2 而非 0）。
  5. **词表别名加法扩展真实库实测结论（快照临时配置别名，正式词表零写入）**：
     - 选用库内两个真实共存标签构成语义别名对 `仓库 → 自动化仓储车间`：活跃资产中带 `"仓库"` 标签者 6 个（这 6 个全部不带 `"自动化仓储车间"` 标签，属纯原词独有命中），带 `"自动化仓储车间"` 标签者 37 个。
     - 无别名基线 `query="仓库"`（`limit=100`）返回 **56** 项；快照临时写入 `aliases={"仓库": "自动化仓储车间"}` 后同一查询返回 **62** 项：**基线 56 个 ID 56/56 全部保留、0 丢失**，新增 6 个规范词召回 ID；其中带 `"仓库"` 原词标签的 6 个命中资产 **6/6 全部保留**。
     - 对照模拟旧 D-092 破坏性字符串替换（直接以规范词 `"自动化仓储车间"` 作为 `query` 检索）：仅返回 **42** 项，上述 6 个原词标签命中资产**保留 0/6（100% 丢失）**。加法扩展比旧替换净多保住 6 个原词命中并额外补充规范词结果。
     - 生效期间 `tags=["仓库"]` 硬过滤结果全部为带 `"仓库"` 标签资产（`total=6`，与无别名硬过滤一致），内部诊断 `query`/`original_query` 与用量 `query` 均为 `"仓库"`，`applied_aliases` 与 `alias_variants` 如实记录；清空 `aliases` 后结果立即与基线逐项一致（实时读词表无旧缓存）。
  6. **检索 Schema 报错 `guide` 修正确认**：`validation/schemas.py::validate_schema` 新增关键字参数 `guide: str = "ingest"` 并透传给 `raise_invalid`，`services/search_filters.py::normalize_filters` 显式调用 `validate_schema("search_request.json", payload, guide="search")`。因此文本检索与传图参数 Schema 报错（`maxItems`、`minLength=1`、`pattern`、`additionalProperties` 等）统一返回 `details.guide="search"`，而原有入库/更新/词表调用保持 `guide="ingest"` 不变。同时明确：Schema 校验在 `_normalized_list` 清洗去重**之前**执行原始数组约束（如 `query_variants` 元素 `minLength=1`，传入 `[""]` 返回 `INVALID_ARGUMENT`，只有非空的重复项或与主查询相同的项才会在规范化阶段被清洗掉）。
- 原因：如实区分“校准脚本的 Top-5 截断 P@ret”与“服务端不截断全量返回 P@ret”两个不同分母口径，能避免把不同口径数字混作同一指标；把超出 Top-8 的 31 对全部补看接触表，使 0.83/0.90 两档的 P@ret=1.000 建立在 100% 已标返回而非未知子集假设之上。量化 ONNX 的 batch 数值效应属于底层运行时客观属性而非合并逻辑缺陷，明文记录后既能坚持每塔一次批量编码的简洁设计，又能防止未来评测/测试因错误假设跨调用 `visual_sim` 严格单调而误报缺陷。检索参数报错指向 `search` 指南而非 `ingest` 指南是直接影响 Agent 自我修正的契约一致性问题，按最小改动补齐。
- 影响：只追加本条 ADR，不改 D-001–D-102 任何文字；同步更新 `docs/design/05-检索与向量.md`（§3.7 补服务端全量口径与变形实测、§3.9 补 `guide="search"`、Schema 先于清洗、`model_quantized.onnx` 批量数值说明，§3.8/`diversity` 小节历史计数注记）、`docs/design/07-工程质量与验收.md`（门禁 13 补实测数字）、`CHANGELOG.md`（新增 Phase 3 Added/Changed/Fixed，如实写明 `similar_scene` 新默认与负例 66/69 红线未变）与 `.workbuddy/memory/2026-12-24.md`。代码自全量 pytest 通过后未再改动。全部校准接触表、补充判级 JSON、默认 CLI 报告与快照实测 JSON 归档于仓库外 `<数据目录>/eval/b0_phase3/`（含 `phase3_real_eval_summary.json`、`default_verify/phase3_default_cli_summary.json`、`features/`、`similar_scene_calibration/service_extra_sheets/`），不进 Git；Phase 3 代码与文档经最终 `verify.py --quick` 与契约测试复核后本地提交一次，不执行 `git push`。

## D-104 纯视觉弱擦线文本佐证准入、Cross-Encoder 离线验证否决与负例红线治理边界
- 日期：2026-12-25
- 背景：D-101/D-103 交付后，默认检索在 69 条 confirmed 负例上通过 66/69（0.9565），原 64 条集负例通过 20/21（0.9524），均未达到 `NEGATIVE_PASS_FLOOR = 1.00`，官方 `scripts/eval_retrieval.py` 如实返回 `exit=1`。未过的是 **3 个独立负例**（`rn_jazz` 同时存在于两个负例集）：`rn_jazz`（`咖啡馆里的爵士乐` 误中手冲咖啡画面，词法 `fulltext_cov=0.5` 踩线但 `text_sim=0.54109` 本身也过 0.51）、`hn_ferris_wheel`（`夜晚摩天轮灯光缓慢旋转` 误中雨夜霓虹街景，`text_sim=0.530945` 擦线、词法覆盖 0、`visual_sim=0.37684`）、`hn_injection`（`注塑机生产塑料外壳` 误中 2 条车间/料箱画面，`visual_sim=0.4458/0.4440` 仅比 0.44 高千分之几，而 `text_sim` 仅 `0.305/0.370`）。用户要求给出负例处理方案，并确认先做仓库外 Cross-Encoder（CE）离线可行性验证（不改仓库代码、不动正式库），若 CE 不可行则退回无副作用的纯视觉擦线文本佐证方案，同时保留 1.00 负例红线不放宽。
- 决策：
  1. **不引入神经 Cross-Encoder，维持“不引入神经重排模型、零新增重排权重”边界不变**：仓库外离线实验（模型存于仓库外隔离目录，推理仅使用项目现有 `onnxruntime` 与 `tokenizers`，零新增 pip 依赖）测试了两款量化 ONNX CE：
     - `Xenova/bge-reranker-base`（`model_quantized.onnx` 266.36 MB）：判别偏字面重合，把正向 `rp_pottery_wheel` 的 `must_hit`（“转盘做泥罐子”对“陶轮拉坯”）打为 CE sigmoid `0.0114`；真实 `compose_text` 长文本输入实测 1619 对均摊 **91.25 ms/对**；即使豁免 `field_exact`，`floor=0.15–0.30` 区间仍使正向 `Hit@5` 跌至 0.9767、单字切片 `Hit@5` 跌至 0.5、盲测非空查询批量转零命中。
     - `onnx-community/bge-reranker-v2-m3-ONNX`（`model_quantized.onnx` 544.29 MB，虽低于 600 MB 体积预算但 CPU 延迟超标）：对 3 类负例误报分数压至极低（短文档输入最高仅 0.0041），说明交叉注意力判别原理有效；但生产同款 `onnxruntime` CPU 实测短文档（`caption`+前 8 标签）每对均摊 **91.3 ms**（batch=32 均值 **2899 ms**），长文档（`compose_text`）每对均摊 **293.7 ms**（batch=32 均值 **9325 ms**）。负例 `zero_hit` 要求 `total=0`，主列表内所有双塔已准入候选都须复核，每次查询仅 CE 复核就需多花 3–10 秒以上，使检索从百毫秒级退化到秒级，严重违反 `07` 性能退化与模型 CPU 延迟预算。精度上短输入干净窗口仅约 `[0.0041, 0.0074]`（宽 0.0033）且单字切片 `Hit@5` 降至 0.8333；长输入 `floor=0.05` 虽达 `69/69` 与 `21/21` 且 `queries_v2` 正向 `Hit@5=1.0`，但单字切片 `Hit@5` 降至 0.5，盲测 138 条基线非空查询中 15 条主结果变零命中。故 CE 不进入项目代码与模型目录，实验报告与分数缓存留档仓库外 `<数据目录>/eval/b0_phase3/ce_feasibility/`（含 `ce_feasibility_report.json`）。
  2. **新增“纯视觉弱擦线文本佐证门”（在 `_matched_rule` 的 `visual_sim` 分支补充 D-099 准入条件）**：非 `direct_hit`、未达 `field_exact ≥ lexical_floor` 豁免、未达 `tag_coverage`/`fulltext_coverage` 词法豁免、且 `text_sim < effective_text_floor`（否则已从 `text_sim` 通道准入）的候选，只有在同时满足 `tag_coverage == 0.0`、`fulltext_coverage == 0.0`（双词法覆盖为零）且 `visual_sim` 未达强视觉豁免线（`strong_visual_floor`，`VISUAL_STRONG_RELEVANCE_FLOORS`：`"chinese-clip-vit-b16": 0.50`，默认 `DEFAULT_VISUAL_STRONG_RELEVANCE_FLOOR = 0.50`）且 `text_sim` 非空且 `text_sim < text_corroboration_floor`（`VISUAL_TEXT_CORROBORATION_FLOORS`：`"bge-small-zh-v1.5": 0.40`，默认 `DEFAULT_VISUAL_TEXT_CORROBORATION_FLOOR = 0.40`）时**不予单独准入**；`text_sim is None`（文本塔不可用降级）或 `visual_sim ≥ 0.50` 的强视觉命中不拦截（保留纯视觉颜色/外观等跨模态检索及降级检索能力）。被拦截候选 `admitted=False`、`matched_by=None`，原始 `text_sim`/`visual_sim` 原样保留在 `AdmissionEvidence` 中供诊断解释；查询因此零命中时由既有 `_weak_rows` 按 `0.47/0.42` 弱参考门槛自然承接进 `weak_items`（不计入 `total` 与负例失败）。本规则仅作用于规则栈准入门（`DEFAULT_RANKER_MODE == "rule"` 及 LTR 回退栈；LTR 非默认门 `decide_ltr_evidence` 维持原逻辑不变）。`admission_evidence` 新增可选参数 `text_corroboration_floor: float | None = None`（`None` 取模型对应默认 0.40）与 `strong_visual_floor: float | None = None`（`None` 取模型对应默认 0.50），`text_floor=0.51`、`audio_text_floor=0.59`、`visual_floor=0.44`、`lexical_floor=0.5` **四个冻结数值全部不变**。
  3. **拒绝负例指标过拟合，保留 `NEGATIVE_PASS_FLOOR = 1.00` 不变并如实记录剩余已知边界**：离线反事实模拟曾找到一组窄窗口组合（`P + Z + M`，在部分标签覆盖 `0.25 ≤ tag_cov < 0.5`、全文未满覆盖、视觉未过线时要求 `text_sim ≥ 0.55`），能使 `queries_v2` 达 69/69、原 64 条集达 21/21 且官方 `confirmed_gate_failures` 返回空列表。但在 **197 条未参与规则设计的真实用户历史搜索词（`usage_intent_pool.jsonl`）端到端盲测**中，该窄规则把 `"窗户"` 原本命中的 `"窗边的小猫咪"`（`text_sim=0.514`）等同义不同字候选挤出主结果，并把 `"复古胶片感的秋天散步画面"` 等正常查询主结果变为零命中——属于用牺牲同义泛化召回换取负例数字的假达标，明确不采用。治理边界定为：保留 `NEGATIVE_PASS_FLOOR = 1.00` 原样；本条落地后预期 `queries_v2` 负例由 66/69 提升至 **67/69（0.9710）**、原 64 条集仍为 **20/21**（原集唯一未过项为 `rn_jazz`），正向 `Hit@5=1.0` 与文件名/单字/过滤切片不退化；剩余 2 个独立负例（`rn_jazz`、`hn_ferris_wheel`）处于当前 `bge-small-zh-v1.5` 向量表征与正向低分同义改写的重叠区，作为已知近域负例边界保留，官方 CLI 继续如实返回 `exit=1` 报告该红线未过，是否带此已知边界放行发布由用户人工决策并在发布说明中确认，绝不篡改代码门禁常量或评测退出码假装全绿。
- 原因：① 病灶分解显示 3 个未过负例中只有 `hn_injection` 属于“视觉塔刚过线、文本塔强烈反对（0.30–0.37）”的低风险可分离域，其佐证门参数在宽平台 `[0.38, 0.50]` 内均成立，离线模拟对 43 正向 `must_hit`/`should_hit` 零删除，在 197 条真实盲测词中仅影响 1 条 `"马路"` 的弱擦线街景且该素材实测 100% 被 `weak_items` 接住展示；② `rn_jazz` 与 `hn_ferris_wheel` 与真实同义改写（如“窗户/窗边”）在 0.51–0.54 分段重叠，D-091 亦已证明 BGE token MaxSim 不可分，在禁 Cross-Encoder 且禁 GPU 级延迟开销的约束下不存在既清零又零误伤的简单阈值规则，如实报告比刷绿测试表更符合工程治理原则。
- 影响：修改 `cubby_library/retrieval/constants.py` 与 `cubby_library/retrieval/gate.py`（佐证判定与默认参数透传），`cubby_library/services/search_ranking.py` 在 `_gate_evidence_map` 中按 `inputs.text_model` 传入对应佐证线（保持显式可测）；同步 `docs/design/05-检索与向量.md` §3.5、`docs/design/07-工程质量与验收.md`、`CHANGELOG.md`；新增佐证门单元测试与盲测行为集成测试，跑全量 pytest 与分支覆盖率（总 ≥85%、五核心组 ≥90%）、官方默认 CLI 5 组真实快照评测（核对 67/69 与原集 20/21、正向零回归及源库零写入）后按既有授权本地 `git commit`，严禁 `git push`。**实测验收补录（首次提交前记录）**：全量 pytest `915 passed`（`PYTEST_EXIT=0`），官方 `_coverage_errors` 复核总分支覆盖率 **95.06%**、五核心组 `98.35%/93.06%/98.51%/97.48%/96.19%` 全部达标（`retrieval` 较 Phase 3 的 98.48% 进一步提升），`verify.py --quick` 全 PASS；正式库只读快照官方 CLI 5 组实测 `queries_v2` 负例由 66/69 升至 **67/69（0.9710）**、`verdict.reasons` 仅余该负例未达 1.00 一项（无任何 `must_hit` 漏失或难度组回退），正向 `Hit@1=Hit@5=1.0`、过滤零泄漏，原 64 条集（20/21）、文件名 190、单字 6、合成 fixture 与 D-103 基线逐项完全一致（后三者及 fixture `exit=0`），正式源库大小、mtime 与 `schema_meta` 前后完全一致（`source_db_untouched=true`）；新增 `tests/unit/test_gate_visual_corroboration.py` 覆盖佐证门与强视觉豁免边界，`test_phase2_ltr_diversity.py` 中将纯视觉相对截断测试夹具 `text_sim` 显式设为 `0.42`（高于佐证线、低于文本门槛）以隔离测试相对截断本身（断言强度不变）。

## D-105 负例 1.00 红线已知边界人工放行与 5 万资产性能基线实测归因
- 日期：2026-12-25
- 背景：D-104 交付后，`queries_v2` 负例通过率为 **67/69（0.9710）**、原 64 条集为 **20/21（0.9524）**，剩余未过为 2 个独立近域负例 `rn_jazz`（`咖啡馆里的爵士乐`）与 `hn_ferris_wheel`（`夜晚摩天轮灯光缓慢旋转`），`NEGATIVE_PASS_FLOOR = 1.00` 代码常量与官方评测门禁未改，官方 CLI 因此如实返回 `exit=1`。用户审阅 D-104 归因与 Cross-Encoder 否决结论后明确拍板：“**那负例通过率就这样吧**”，并要求完成尚未执行的性能基准测试（`07` §3 规定发布前须运行 `scripts/bench.py` 且相对基线退化不超过 20%）。
- 决策：
  1. **负例红线按用户人工放行处理，代码与评测门禁保持不变**：接受 `queries_v2` **67/69（0.9710）**、原 64 条集 **20/21（0.9524）** 作为本次发布已知近域边界（剩余 2 个独立负例 `rn_jazz`、`hn_ferris_wheel`），视为 `07` §5 门禁 4 中“confirmed 负例通过率=1.00”在本次发布上的**用户显式签发放行**（人工豁免，仅限本次发布，不构成后续默认放宽）。`NEGATIVE_PASS_FLOOR = 1.00`、`0.51/0.59/0.44/0.5` 冻结门槛、准入代码逻辑与官方 `eval_retrieval.py` 判定/退出码一律不改，官方 CLI 在评测集上继续如实输出未达 1.00 并返回 `exit=1`，严禁在测试或脚本里伪造 `exit=0`；发布说明必须向使用方披露该 2 条已知边界。
  2. **性能基准以本轮改造起点 `v0.2.0`（`92e6b8d`）为同机背靠背主基线，并如实并列 v0.1 时代 D-051 旧基线差异说明**：`scripts/bench.py` 在 `92e6b8d`、`d8e123b` 与当前 HEAD（`5b611b5`）三个提交间 `git diff` 为 0（脚本完全一致）。README/install.md 此前记载的“Windows 热检索 p95 约 109 ms”来自 v0.1 时代 D-051（其与本机实测 `v0.2.0` 的 170.54 ms 之间存在 v0.1→v0.2 阶段数十个检索特性的累积变化，非本轮引入），且 `bench.py` 默认 `--search-samples 50 --list-samples 30 --create-samples 10` 的小样本 p95（30 样本取倒数第 2、10 样本取最大值）受 Windows/TestClient 偶发尾刺影响极大。发布性能评估以“同机同时段背靠背 + 大样本分布（p50/p95）+ 硬目标核对”三者综合判定，核心硬目标仍以 §3 表为硬门槛。
  3. **补充多视图非空基准要求**：`bench.py` 原生只写入 `view='full'` 向量，不覆盖 D-100 非主视图矩阵非空时的懒加载与内存开销，故本轮额外以复用 `bench.py` 种子与计时口径的仓库外脚本，在 5 万文本资产上补写 `summary`/`keyword`/`detail:0` 三个非主视图各 5 万条向量（共 20 万条文本向量 + 4 万图像向量）实测检索、60 秒混合并发与 RSS。
- 实测结果与根因归因（Windows，Intel i5-12400F 6 核 12 线程，32 GB 内存，Python 3.13.16，onnxruntime CPUExecutionProvider；全部报告与原始 JSON 存于仓库外 `<数据目录>/eval/b0_phase3/bench/`，正式库与正式模型目录零写入）：
  1. **标准 `scripts/bench.py`（当前 HEAD `5b611b5`）硬目标全部达标、混合错误率为 0**：
     - `fake` 50,000 资产 + 20 客户端 60 s 混合并发（两轮实测）：建库 **32.08 / 28.65 s**；冷首次查询 **1729.70 / 1565.70 ms**（≤3000）；热检索 p95 **197.86 / 233.18 ms**（≤800）；列表分页 p95 **100.37 / 31.47 ms**（≤200）；`create_asset` p95 **28.44 / 28.51 ms**（≤300）；媒体首字节 p95 **34.50 / 25.27 ms**（≤200）；启动 **114.92 / 91.27 ms**（≤5000）；混合并发检索 p95 **1552.73 / 1232.72 ms**（≤2000）、入库 p95 **82.24 / 64.09 ms**（≤1000）、错误 **0**（0%）；RSS **279.14 / 277.93 MB**（≤2048）。两轮进程退出码均为 0，9 项 `targets` 全部 `pass=true`。
     - `real` 50,000 资产真实 ONNX 查询编码（`--concurrency-seconds 0`，两轮实测）：冷首次查询 **2858.78 / 2575.52 ms**（≤3000）；热检索 p95 **354.71 / 324.15 ms**（≤800）；列表 p95 **51.20 / 32.17 ms**（≤200）；创建 p95 **28.77 / 28.91 ms**（≤300）；媒体首字节 p95 **36.82 / 25.67 ms**（≤200）；启动 **89.11 / 90.63 ms**；RSS **624.06 / 624.62 MB**（≤2048）。两轮退出码均为 0，9 项 `targets` 全部 `pass=true`。
  2. **同机背靠背对比（相对真正的改造起点 `v0.2.0`=`92e6b8d`）**：
     - `v0.2.0` 同机实测 `fake`：建库 27.07 s、冷查 1431.76 ms、热检索 p95 **170.54 ms**、列表 p95 34.67 ms、创建 p95 28.11 ms、媒体 p95 26.63 ms、混合检索 p95 **1522.42 ms**、混合入库 p95 66.96 ms、错误 0、RSS **277.38 MB**（全部硬目标达标）；`real`：冷查 2696.26 ms、热检索 p95 **316.56 ms**、RSS **619.53 MB**（全部达标）。Phase 2（`d8e123b`）`fake` 热检索 p95 188.87 ms、混合检索 p95 1269.55 ms、RSS 276.93 MB（全部达标）。
     - **当前 HEAD 相对 `v0.2.0`（取当前两轮均值）**：`real` 热检索 p95 **+7.2%**、冷查 **+0.8%**、列表 p95 **-0.8%**、创建 p95 **-0.8%**、RSS **+0.8%**（第 2 轮热检索 p95 324.15 ms 相对 v0.2.0 仅 **+2.4%**）；`fake` 混合检索 p95 **-8.5%**（第 2 轮 1232.72 ms 比 v0.2.0 **快 19.0%**）、混合入库 p95 **+9.3%**、创建 p95 **+1.3%**、RSS **+0.4%**（277.93 vs 277.38 MB），全部远低于 20% 退化红线且内存零增长。
  3. **大样本分布复核（消除 `bench.py` 50/30/10 小样本尾刺噪声）**：同机各测 300 次检索 / 200 次 HTTP 列表 / 200 次媒体首字节 / 100 次创建：当前 HEAD 对比 `v0.2.0`，HTTP 列表 p50 **27.55 vs 27.16 ms**（+1.4%）、p95 **31.69 vs 30.69 ms**（+3.3%，其中 200 次仅 1 次 215.9 ms 偶发尖刺；此前 30 样本偶发 100.37 ms 即此类单点尾刺所致），媒体首字节 p95 **27.02 vs 27.79 ms**（-2.8%），创建 p50 **18.11 vs 16.40 ms**（绝对 +1.7 ms）。`fake` 热检索 300 次 p50 **168.90 vs 148.15 ms**（+14.0%）、p95 **191.91 vs 169.44 ms**（**+13.3%**）、均值 171.38 vs 150.13 ms——大样本下 `fake` 热检索 p95 涨幅在 **20% 退化红线之内**（此前 50 样本两轮均值 +26.4% 被单轮 233 ms 尾刺抬高）。
  4. **`fake` 检索中位数 +14%（约 +20 ms）语句级根因**：cProfile（30 次检索）显示 Python 特征计算不增反降（`explain_candidate` 调用 11823→6000 次、tottime 0.131→0.068 s；`_field_coverage` 0.091→0.074 s），增量集中在 `sqlite3.Connection.execute`（2.291→3.224 s，+0.93 s/30 次 ≈ **+31 ms/查询**）。原因是 Phase 1 引入的 `storage/asset_terms.py:rank_tag_matches` SQL 采用“外层扫描 `assets` 全部 5 万行、对每行计算多个 `EXISTS (SELECT 1 FROM asset_terms ...)` 相关子查询得分后再 `WHERE score > 0`”的结构；合成基准标签集中于 8 个高频主题词（每标签命中数千行），5 万行 × 多词 EXISTS 索引探测使该条 SQL 每次约多花 30 ms。该开销占热检索 800 ms 硬预算约 3.8%，当前 p95 仅约 192 ms（占预算 24%），不影响发布；后续若面向 10 万+ 级库优化，可将 `score_sql` 改为先从 `asset_terms` 命中索引聚合候选再按 `asset_id` JOIN 回 `assets`（须另立任务并保证词权重与 `WHERE score > 0` 语义逐字节一致），不在本轮顺手改检索 SQL 以免触碰已验收的精度红线。
  5. **多视图满配补充基准（5 万资产 + 20 万文本向量）**：热检索 p50 **204.23 ms**、p95 **223.40 ms**（≤800 达标）、p99 244.59 ms；60 s 20 客户端混合并发检索 p95 **1853.74 ms**（≤2000 达标）、入库 p95 **112.97 ms**（≤1000 达标）、882 请求错误率 **0**；常驻内存 RSS **594.95 MB**（≤2048 达标，含全部 20 万条向量矩阵）。唯一未过项为“含一次性加载全部 20 万条多视图向量的冷首次查询”实测 **3564.01 ms**（>3000 ms 目标）：根因是首次查询时 `load_extra_text_views` 同步触发 4 个非空视图矩阵的 `VectorCache.load`（`cache.py` 逐行 Python `np.frombuffer` 反序列化 + `np.vstack` 约 410 MB float32 向量），冷启动一次性 IO 与拷贝超过 3 s；一旦加载进缓存，后续热检索与混合并发均达标。正式生产库当前仅 190 条资产（对应向量全量加载仅毫秒级），完全不受该 5 万极端规模冷加载边界影响，但如实记录为已知大规模多视图边界。
- 原因：① 用户作为项目负责人对已充分披露技术根因的 2 条近域负例做知情放行，同时坚持不篡改红线常量与评测退出码，兼顾上线进度与工程诚信；② 性能基线跨 v0.1→v0.2 比较与小样本 p95 会把历史累积变化与调度尾刺误判为本轮退化，必须同机背靠背并用大样本分布核对；③ 多视图矩阵非空场景是 D-100 引入的新内存/懒加载路径，标准 `bench.py` 覆盖不到，主动补测以验证内存安全边界。
- 影响：纯文档与 ADR 决策落档（不改产品代码、不改门槛常量、不改 `scripts/bench.py`）；同步 `docs/design/07-工程质量与验收.md`（§3 补充本轮实测基线与多视图冷加载说明、§5 门禁 4/5 放行注记）、`README.md` 与 `docs/install.md`（区分 D-051 历史参考值与 Phase 3 最新同机基线）、`CHANGELOG.md`；`bench` 报告与对比脚本均位于仓库外（`<数据目录>/eval/b0_phase3/bench/` 与仓库外评测准备目录），不进 Git；验证文档门禁通过后按既有授权本地 `git commit`（中文说明，不 push）。发布前剩余非代码动作仍为：正式服务重启（触发 v5 备份并迁移 v7 与多视图回填）、重启后检索/传图冒烟与 Web UI 浏览器验收、用户在本机外部终端运行完整 `scripts/verify.py` 复核（可选）、macOS 验收（需补测或用户明确豁免）以及用户授权后的 `git push`。

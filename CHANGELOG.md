# 更新日志

本文件记录 Cubby 面向用户的版本变化。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [Semantic Versioning](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### Added

- 运行模式与在线切换：新增仅本机内置令牌可用的 `GET/POST /api/server/mode` 与 `/api/config.mode`；Web UI 侧栏底部显示「本机模式 / 局域网模式」，本机身份可打开弹窗查看地址并在线切换，主服务与文件通道同步重新监听并持久化 `config/cubby.json`，切换中防并发、失败自动回滚并返回中文原因（D-075）。
- MCP 新增 `update_vocabulary` 词表维护工具与 `vocabulary` 指南（MCP 工具共 13 个）。
- 内置「本机」主人令牌与令牌页「本机主人」卡片：可复制本机 MCP 配置、重置；令牌明文默认隐藏，仅在创建/重置时一次性展示（D-074）。
- 请求来源防护：Host 白名单、写请求同源校验，不信任代理头。
- 开源配套文档：英文 README、贡献指南、行为准则、安全策略、架构概览、文档地图、文档站配置。
- 每日维护：启动时与每 24 小时自动按保留期清理审计/用量明细，并回收未被引用且超过 7 天宽限期的对象与遗留 `.part` 文件（D-069）。
- 启用新版品牌 logo：由 `Icon.png` 抠出透明底的四格图标，Web UI 侧边栏与登录页品牌位通过同源 `/logo.png` 显示，`/favicon.png`、`/favicon.ico` 同步更新，浏览器标签页与 `cubby desktop` 的 `--app` 应用窗口/任务栏均显示新图标（D-071、D-073）。
- 模型卡与轻量可插拔：`models/<模型名>/model.json` 描述模型的 `arch`（`bert-mean` / `clip` 编码器族）、`dim`、`max_tokens`、`pooling`（mean/cls）、`query_prefix`/`passage_prefix`、`file_groups`、下载源等；内置注册表新增可选模型卡 `multilingual-e5-small` 与 `bge-m3`；自定义 ONNX 模型无需改代码即可接入（D-070）。
- 新增 `cubby models list [--json]`；`cubby models pull` 支持直接传模型名（`text` / `image` / `all` 仍按当前配置解析），自定义模型卡目录可用 `--from` 复制或声明下载源在线拉取。
- `scripts/eval_retrieval.py` 支持 `--text-model` / `--image-model` 指定评测模型。

### Changed

- **检索排序与结果截断（D-076）**：重排改为语义为主（`text_sim 0.33` / `visual_sim 0.23`），标签权重由 0.24 降为 0.10 且包含匹配按字符占比折算；结构性缺失（音频无视觉特征、未命中全文等）按 0 计分，不再放大剩余权重，仅模型不可用/向量未就绪等临时缺失归一化。非空查询新增按模型校准的相关度准入门槛（默认 `bge-small-zh-v1.5` 文本 0.42、`chinese-clip-vit-b16` 视觉 0.40），无关候选不再进入结果，`total` 为通过门槛的结果数，无相关素材返回零命中；分类/媒体类型/标签仍只作为显式硬过滤，查询文字不自动改写过滤条件（Web UI / MCP / API / CLI 共用）。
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

[Unreleased]: https://github.com/zhenhuli/Cubby/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/zhenhuli/Cubby/releases/tag/v0.1.0
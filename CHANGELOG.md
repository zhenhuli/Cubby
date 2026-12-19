# 更新日志

本文件记录 Cubby 面向用户的版本变化。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [Semantic Versioning](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### Added

- MCP 新增 `update_vocabulary` 词表维护工具与 `vocabulary` 指南（MCP 工具共 13 个）。
- 内置「本机」主人令牌与令牌页「本机主人」卡片：可查看明文、复制本机 MCP 配置、重置。
- 请求来源防护：Host 白名单、写请求同源校验，不信任代理头。
- 开源配套文档：英文 README、贡献指南、行为准则、安全策略、架构概览、文档地图、文档站配置。
- 每日维护：启动时与每 24 小时自动按保留期清理审计/用量明细，并回收未被引用且超过 7 天宽限期的对象与遗留 `.part` 文件（D-069）。
- 启用新版品牌 logo：由 `Icon.png` 抠出透明底的四格图标，Web UI 侧边栏与登录页品牌位通过同源 `/logo.png` 显示，`/favicon.png`、`/favicon.ico` 同步更新，浏览器标签页与 `cubby desktop` 的 `--app` 应用窗口/任务栏均显示新图标（D-071、D-073）。
- 模型卡与轻量可插拔：`models/<模型名>/model.json` 描述模型的 `arch`（`bert-mean` / `clip` 编码器族）、`dim`、`max_tokens`、`pooling`（mean/cls）、`query_prefix`/`passage_prefix`、`file_groups`、下载源等；内置注册表新增可选模型卡 `multilingual-e5-small` 与 `bge-m3`；自定义 ONNX 模型无需改代码即可接入（D-070）。
- 新增 `cubby models list [--json]`；`cubby models pull` 支持直接传模型名（`text` / `image` / `all` 仍按当前配置解析），自定义模型卡目录可用 `--from` 复制或声明下载源在线拉取。
- `scripts/eval_retrieval.py` 支持 `--text-model` / `--image-model` 指定评测模型。

### Changed

- **破坏性变更**：取消“回环免令牌”。回环访问同样需要凭证；`/mcp` 只接受 `Authorization: Bearer <令牌>`；桌面应用与自动打开的浏览器通过 `#host-token=` fragment 自动登录主人身份。升级后旧版无鉴权的本机 MCP 配置会返回 401，请在令牌页「本机主人」卡片重新「复制 MCP 配置」；旧格式会话 Cookie 失效，需要重新登录。
- Web UI 二期视觉改版：「暖纸画廊」风格覆盖登录页、健康度、词表、审计、用量与令牌管理页。
- 会话 Cookie 增加与令牌 secret 绑定的指纹（`SameSite=Strict`），重置令牌后旧 Cookie 与旧 Bearer 立即失效。
- 向量缓存哈希改为 `hash_key = <模型名>#<模型卡规格指纹>`（覆盖 arch / dim / max_tokens / pooling / query_prefix / passage_prefix）：切换模型名，或修改模型卡编码参数，worker 都会自动重算向量；升级到本版本后首次启动会因指纹变化后台重算一次全部向量。
- `cubby models pull` 的结果按模型名键控；图像模型不再写死 Chinese-CLIP 与固定 52 token，文本模型按模型卡支持 mean/cls 池化与查询/文档前缀（如 e5 的 `query: ` / `passage: `）。

### Fixed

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
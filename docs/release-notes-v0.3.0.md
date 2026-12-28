# Cubby v0.3.0

Cubby 是面向 Agent（MCP 优先）、支持局域网共享的自托管素材库（图片 / 视频 / 音频）。本版包含 Phase 0–3 检索能力与工程质量改进、数据库 Schema v7 多视图存储，以及传图搜图与词表别名行为升级。

## 核心亮点

- **确定性检索修复（Phase 0/1，D-097–D-099）**：中文自然语言查询切词与词法锚点、文件名/单字/标签字面证据通道修复；真实库只读快照上文件名盲测 190 条 `Hit@1` 从 0.0105 升至 1.0000，单字字面切片零命中率从 100% 降至 0，过滤硬条件零泄漏；绝不按查询文字自动改写 `media_type`/`category`/`tags`/`exclude_tags` 硬过滤。
- **多视图向量与 Schema v7（Phase 2，D-100/D-101）**：`asset_embeddings` 增加 `view` 列支持多视图文本向量（`full`/`summary`/`keyword`/`detail:*`），缓存按 `(modality, model, view)` 懒加载；LTR 运行时与 MMR 轻量多样性（`diversity="light"`）能力已内置但默认保持关闭（经真实数据交叉验证未过门禁，不强行开启；文本模型继续默认 `bge-small-zh-v1.5`）。非主视图向量后台异步编码，不阻塞入库与检索。
- **Agent 显式检索闭环（Phase 3，D-102/D-103）**：`search_assets`（`search_request.json` 扩至 17 个可选入参，MCP 与 REST `GET /api/assets` 同步）新增三个调用方显式参数：
  - `query_variants`：显式传入同义/上下位/英文改写，**主 `query` 原词永远保留**，文本与视觉文本塔各一次批量编码融合补充召回，主词法覆盖分母与主语义证据不被稀释；零命中时可配合 `zero_hit_stage` 做一次变体重试。
  - `exclude_terms`：显式负向词约束（命中标签/补充关键词即阻断，不进结果也不进 `weak_items`，不被显式 `tags` 豁免，不污染硬过滤池）。
  - `exclude_asset_ids`：精确排除指定素材 ID（SQL 下推，空查询与翻页均生效，不归档、不修改素材状态），方便“换一批”式检索。
- **词表别名加法扩展（取代 D-092 替换写法）**：别名命中时保留原查询检索，同时把规范词作为补充查询追加，不再丢失原口语词能命中的素材；硬过滤标签不做别名替换。
- **传图搜图双模式 `match_mode`**：新增可选参数 `match_mode`，默认 **`similar_scene`**（同场景/同构图，门槛 0.83），显式传 **`near_duplicate`** 保留原 0.90 严门槛找近似克隆同款。22 个真实跨场景查询服务端全量非自目视分级实测：`similar_scene` 相关返回 86 条（`P@ret=1.000`）、覆盖 15/22 查询；`near_duplicate` 严格同构图纯度 95.24%、覆盖 3/22。
- **纯视觉弱擦线文本佐证门（D-104）**：规则栈准入中，词法零覆盖、视觉分仅弱擦线（`0.44 ≤ visual_sim < 0.50`）且文本塔明确低分（`text_sim < 0.40`）的候选不单独进入主结果（零命中时仍正常进入 `weak_items` 弱参考展示）；`visual_sim ≥ 0.50` 强视觉命中与文本模型不可用降级不受影响。Cross-Encoder 重排模型经仓库外 CPU 延迟实测不达标，本版不引入。

## 升级说明

1. 推荐使用 pipx 升级（自动沿用已保存的 `cubby home set` 数据目录）：

   ```text
   pipx install --force https://github.com/zhenhuli/Cubby/releases/download/v0.3.0/cubby_library-0.3.0-py3-none-any.whl
   ```

   也可下载下方 `cubby_library-0.3.0-py3-none-any.whl` 后执行 `pipx install --force <本地 wheel 路径>`，或下载 `Cubby-0.3.0.zip` 源码包安装。本版相对 v0.2.0 **零新增 pip 依赖**。

2. **数据库自动迁移与备份**：从 Schema v5 / v6 旧版首次启动 v0.3.0 时，程序会自动备份数据库并将 Schema 迁移到 **v7**（`asset_embeddings` 增加 `view` 列），随后在后台补齐多视图向量。升级前仍建议先手动执行一次 `cubby backup` 并确认备份 zip 生成。

3. **默认行为变化提醒**：
   - 传图搜图（含 Web UI 以图搜图）默认从“近似克隆”切换为“同场景”模式（`similar_scene`）；如需原来的近似同款效果请传 `match_mode="near_duplicate"`。
   - 若配置了词表 `aliases`，搜索改为“原词保留 + 规范词补充”（`vocabulary.json` 未配置 `aliases` 时行为不变）。
   - 不传任何新参数时，常规文本检索结果与 Phase 2 默认基线一致。

## 已知边界与验证范围（如实披露）

- **负例已知边界（项目负责人批准放行）**：真实库 `queries_v2` confirmed 负例通过率为 **67/69（0.9710）**，剩余 2 条已知近域误报（`咖啡馆里的爵士乐`、`夜晚摩天轮灯光缓慢旋转`，原 64 条集负例为 20/21）。`NEGATIVE_PASS_FLOOR = 1.00` 代码常量与官方 `scripts/eval_retrieval.py` 门禁判定保持不变，在负例集上仍如实返回 `exit=1` 报告未达 1.00。经项目负责人确认（ADR `D-104` / `D-105`），接受这 2 条近域边界上线；43 条正向 `Hit@5 = 1.0`、过滤零泄漏。
- **验证平台**：本轮发布候选已通过 Windows 本机外部完整 `scripts/verify.py`（全量 pytest、覆盖率总 95.06% 且五核心组均 ≥93%、ruff、mypy --strict、结构、契约与文档门禁）以及 5 万资产 `scripts/bench.py` 性能基线实测（9 项硬目标全部达标、60 s 混合并发错误率 0，详见 ADR `D-105`）。**macOS 本轮未做实机复测**（历史版本曾在 macOS 通过验收）。
- **极端规模多视图冷加载边界**：在 5 万文本资产且 4 个文本视图全部满配（共 20 万条向量）的压力场景下，首次冷查询一次性加载全部视图矩阵约需 3.56 s（目标 3 s），缓存加载后检索 p95 223 ms、常驻内存约 595 MB 均达标；当前百级资产规模的实际使用不受影响。

完整变更记录见仓库 [CHANGELOG.md](https://github.com/zhenhuli/Cubby/blob/main/CHANGELOG.md) 与 `docs/adr/decisions.md`（D-097 至 D-105）。

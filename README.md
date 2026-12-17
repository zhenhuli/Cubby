# Cubby（素材小屋）

> 状态：阶段 4（本地向量编码、四路检索与模型拉取）完成；后续阶段按 `docs/08` 推进。
> 更新：2026-12-17

Cubby 是面向个人、小团队与小公司的本机 / 局域网小型全能素材库：以 Agent（MCP）为主要入口，库端专注严格入库校验、存储、向量计算与检索；程序与运行数据同目录（`CUBBY_HOME`），支持 Windows 与 macOS。

**适用上限**：单库 ≤5 万条资产、局域网同时 10–20 人；超出建议使用商业素材库。

## 快速开始（截至阶段 4）

- 环境要求：Python 3.11+。
- 安装依赖：由 Agent 执行 `pip install .`（网络慢时可使用 PyPI 国内镜像，如 `https://pypi.tuna.tsinghua.edu.cn/simple`）。运行时依赖包含 `numpy`、`onnxruntime`、`tokenizers`；缺少 `onnxruntime` 时服务仍可启动并降级为标签/全文检索。
- 拉取模型：`cubby models pull [text|image|all] [--from <本地模型目录>] [--home <运行根>]`（默认在线从 huggingface / hf-mirror 拉取 bge-small-zh-v1.5 与 chinese-clip-vit-b16；离线可用 `--from` 指定包含模型子目录的父目录或单个模型目录）。启动服务不会自动联网下载模型。
- 启动服务：`cubby serve` 或 `python -m cubby_library serve`（主服务默认 8765，文件通道默认 8766；`--host/--port/--file-port/--no-browser` 可覆盖配置）。
- 自检环境：`cubby doctor`（检查 Python、依赖、目录写权限、配置、端口、模型文件与向量运行时；`--json` 输出机读结果，缺模型或缺向量运行时为 WARN 不影响使用）。
- 接入 MCP：本机回环直接连接 `http://127.0.0.1:8765/mcp`（streamable-http，免令牌、自动主人权限）；局域网使用 Bearer 令牌并按权限执行。`initialize` 的 `instructions`、`tools/list` 与 `get_contract` 提供 12 个工具说明及 `ingest`/`search`/`inspect` 指南。
- CLI 入库与下载：
  - `cubby upload <文件> --caption "一句话标题" --description "描述（20–4000 字）" --tags 标签1,标签2 [--media-type image|video|audio --preview 封面.jpg --category clip|raw|bgm|voice|sfx --duration 秒 --width 像素 --height 像素 --proxy 代理.mp4 --json]`
  - `cubby download <asset_id> [-o 目标路径] [--variant original|preview|proxy] [--force]`
  - 远程调用追加 `--server http://<主机>:8765 --token <令牌>`。
- 当前已具备：配置加载（`config/cubby.json` / `CUBBY_*`）、契约 Schema 与 `contracts/guides/`、SQLite 迁移与备份、对象存储、严格字段校验与审计基础、多令牌与 Cookie 会话鉴权、8766 签名上传/下载文件通道、资产服务（入库/强制去重/修改/归档/恢复/彻底删除、FTS5 trigram 全文检索、标签检索与四路向量检索）、本地 ONNX 模型拉取与校验、后台单线程向量 worker 与内存向量缓存（pending/ready/failed/unavailable 状态、失败记录与重启补算）、REST `/api/*`（资产、Range 媒体、治理接口含真实 `/api/vector/reindex`、令牌管理）与 MCP `/mcp`。
- 检索质量评测：`python scripts/eval_retrieval.py --models-from <models 目录> [--json]`（真实模型 golden 集合，输出 Recall@10 与 MRR；首次基线见 `docs/decisions.md` D-046）。
- 后续阶段：阶段 5 实现 Web UI 与启动脚本；阶段 6 发布验收。详见 `docs/08`。

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [01-AI开发治理.md](docs/01-AI开发治理.md) | 全章定稿：规则优先级与硬约束、改动流程、代码干净标准、门禁与自查、文档治理 |
| [02-产品定位与范围.md](docs/02-产品定位与范围.md) | 产品定位与范围全章定稿（定位、原则、用户与规模、场景、边界、词表、成功标准） |
| [03-资产模型与数据契约.md](docs/03-资产模型与数据契约.md) | 全章定稿：统一资产模型、字段契约与严格校验、配置、SQLite 表结构、错误码、安全与写入流程 |
| [04-接口与WebUI.md](docs/04-接口与WebUI.md) | 全章定稿：服务端口与文件通道、MCP 工具集（12 个）、REST 端点、CLI、Web UI 页面规格 |
| [05-检索与向量.md](docs/05-检索与向量.md) | 全章定稿：分媒体文本拼装、四路召回与融合重排、模型交付与降级、评测调优 |
| [06-AI素材治理.md](docs/06-AI素材治理.md) | 人驱动巡检、主机/令牌权限划分、审计与只读健康度/用量 |
| [07-工程质量与验收.md](docs/07-工程质量与验收.md) | 全章定稿：测试分层与 P0 旅程、覆盖率与门禁、性能基线、缺陷分级与发布验收 |
| [08-重构计划与文档规范.md](docs/08-重构计划与文档规范.md) | 全章定稿：仓库目录结构、`CUBBY_HOME`、安装/启停/打包、重构阶段与回滚、`AGENTS.md` 落地 |
| [decisions.md](docs/decisions.md) | 决策记录（只追加不改写） |

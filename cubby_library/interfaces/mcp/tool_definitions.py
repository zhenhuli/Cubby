"""14 个 MCP 工具的自描述定义（名称、描述与入参 Schema，docs/04 §2）。"""

from __future__ import annotations

from typing import Any

from cubby_library.interfaces.mcp.descriptions import GUIDE_SUMMARIES
from cubby_library.validation import load_schema

TOOL_NAMES: tuple[str, ...] = (
    "get_contract",
    "library_health",
    "update_vocabulary",
    "find_duplicate",
    "get_upload_url",
    "get_download_url",
    "create_asset",
    "get_asset",
    "update_asset",
    "search_assets",
    "search_by_image",
    "archive_asset",
    "restore_asset",
    "delete_asset",
)
ASSET_ID_PATTERN = "^as_[0-9a-f]{12}$"
_HASH_PATTERN = "^[0-9a-f]{64}$"
_ASSET_KEY_PATTERN = "^(images|videos|audios)/\\d{4}/\\d{2}/[0-9a-f]{12}\\.[a-z0-9]{2,5}$"
_IMAGE_KEY_PATTERN = "^previews/\\d{4}/\\d{2}/[0-9a-f]{12}\\.[a-z0-9]{2,5}$"
_GUIDE_TEXT = "；".join(f"{name}: {summary}" for name, summary in GUIDE_SUMMARIES.items())


def _contract_schema(name: str) -> dict[str, Any]:
    schema = dict(load_schema(name))
    schema.pop("$schema", None)
    schema.pop("$id", None)
    return schema


def _tool(name: str, description: str, input_schema: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "description": description, "inputSchema": input_schema}


def _asset_id_schema(extra: dict[str, Any] | None = None, required: list[str] | None = None) -> dict[str, Any]:
    properties: dict[str, Any] = {
        "asset_id": {
            "type": "string",
            "pattern": ASSET_ID_PATTERN,
            "description": "资产 ID（as_ + 12 位小写十六进制）",
            "examples": ["as_0123456789ab"],
        }
    }
    if extra:
        properties.update(extra)
    return {
        "type": "object",
        "properties": properties,
        "required": required or ["asset_id"],
        "additionalProperties": False,
    }


def _get_contract_tool() -> dict[str, Any]:
    return _tool(
        "get_contract",
        "【权限：只读】获取契约（词表、JSON Schema 与执行指南）。注意：section=all（默认）只返回指南摘要、"
        "Schemas 与词表，不含指南正文。入库前必须先调用 get_contract(section='guides', names=['ingest']) 拉取正文，"
        "检索/传图搜图前必须先调用 get_contract(section='guides', names=['search']) 拉取正文。"
        "section=vocabulary|schemas|guides|all；"
        f"names 可按名称限定 guides/schemas，指南：{_GUIDE_TEXT}。无副作用；参数非法返回 INVALID_ARGUMENT。",
        {
            "type": "object",
            "properties": {
                "section": {
                    "type": "string",
                    "enum": ["vocabulary", "schemas", "guides", "all"],
                    "default": "all",
                    "description": "取契约分段：词表 / Schema / 指南全文 / 全部（指南仅摘要）",
                },
                "names": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "按名称限定 guides（ingest/search/inspect/vocabulary）或 schemas 文件名",
                },
            },
            "additionalProperties": False,
        },
    )


def _library_health_tool() -> dict[str, Any]:
    return _tool(
        "library_health",
        "【权限：只读】只读健康度：资产总数与分类分布、对象存储占用、模型与向量状态、待补/失败数量、"
        "是否配置词表与数据库/索引健康状态。不写库、不产生任务。",
        {"type": "object", "properties": {}, "additionalProperties": False},
    )


def _update_vocabulary_tool() -> dict[str, Any]:
    return _tool(
        "update_vocabulary",
        "【权限：仅主机主人（持内置「本机」主人令牌）】整体写回词表（入参出参与 vocabulary.json 一致）：先用 "
        "get_contract(section=vocabulary) 读取当前词表与版本，在其基础上修改后完整提交 version/groups/aliases/forbidden"
        "（整体替换，未提交的条目会被移除）。规则：groups 最多 100 组，name 1–60 字、tags 最多 200 个且每个 1–40 字，"
        "同一标签只能属于一个分组；aliases 最多 500 条、键值 1–40 字且别名不得指向另一个别名；forbidden 最多 500 个、"
        "每个 1–40 字。写入成功返回保存后的完整词表，version 自动递增为当前版本+1 并写审计 vocabulary.update；"
        "字段错误返回 INVALID_ARGUMENT 与 details.errors（guide=vocabulary）；"
        "未持内置「本机」主人令牌的调用返回 FORBIDDEN（details.reason=host_only）。",
        _contract_schema("vocabulary.json"),
    )


def _find_duplicate_tool() -> dict[str, Any]:
    return _tool(
        "find_duplicate",
        "【权限：只读】按 file_hash 或 asset_key 查重，返回命中资产（含 asset_id 与 status）与 notes"
        "（命中归档资产时含 duplicate_archived）；不写库、不上传。file_hash 至少提供其一。",
        {
            "type": "object",
            "properties": {
                "file_hash": {
                    "type": "string",
                    "pattern": _HASH_PATTERN,
                    "description": "文件 SHA-256（64 位小写十六进制）",
                },
                "asset_key": {
                    "type": "string",
                    "pattern": _ASSET_KEY_PATTERN,
                    "description": "已上传的原对象 key（get_upload_url 返回）",
                },
            },
            "additionalProperties": False,
        },
    )


def _get_upload_url_tool() -> dict[str, Any]:
    return _tool(
        "get_upload_url",
        "【权限：读写】申请 purpose=asset|preview|proxy 的限时（900 秒，单次使用）上传 URL 与对象 key；"
        "需写权限令牌。申请后用 HTTP PUT upload_url 上传整文件（不支持分片）；"
        "mime 必须在白名单内且与 purpose 匹配；超限返回 PAYLOAD_TOO_LARGE，非法 mime 返回 UNSUPPORTED_MEDIA。"
        "原始文件名不在申请上传时提交，创建资产时通过 create_asset 的 source_filename 传入。",
        {
            "type": "object",
            "properties": {
                "purpose": {
                    "type": "string",
                    "enum": ["asset", "preview", "proxy"],
                    "description": (
                        "asset=原素材；preview=视频/音频封面图片，"
                        "也用于上传传图搜图的查询图片（mime=image/*）；proxy=浏览器可播代理"
                    ),
                },
                "mime": {
                    "type": "string",
                    "description": "文件 mime（如 image/png、video/mp4、audio/mpeg）",
                    "examples": ["video/mp4"],
                },
                "size_bytes": {"type": "integer", "minimum": 0, "description": "声明文件字节数，用于生成上传大小上限"},
            },
            "required": ["purpose", "mime", "size_bytes"],
            "additionalProperties": False,
        },
    )


def _get_download_url_tool() -> dict[str, Any]:
    return _tool(
        "get_download_url",
        "【权限：只读】按 variant=original|preview|proxy 申请限时（900 秒，可重复使用）下载 URL；"
        "需读权限。资产不存在或该变体不存在返回 NOT_FOUND；随后对 download_url 发 GET 获取文件。",
        {
            "type": "object",
            "properties": {
                "asset_id": {"type": "string", "pattern": ASSET_ID_PATTERN, "description": "资产 ID"},
                "variant": {
                    "type": "string",
                    "enum": ["original", "preview", "proxy"],
                    "default": "original",
                    "description": "下载变体：原文件 / 预览封面 / 代理文件",
                },
            },
            "required": ["asset_id"],
            "additionalProperties": False,
        },
    )


def _create_asset_tool() -> dict[str, Any]:
    return _tool(
        "create_asset",
        "【权限：读写】按 asset_create.json 严格校验并创建资产（写 FTS、审计与用量）；需写权限，"
        "owner 由令牌名称自动写入。asset_key 必须来自 get_upload_url 且文件已上传；"
        "库端复算 file_hash，重复内容返回既有资产（duplicate=true, idempotent=true；"
        "归档资产 notes 含 duplicate_archived，不自动恢复）；新建图片/视频响应顶层 near_duplicates"
        " 返回同媒体类型感知哈希近重复提示（最多 5 条，不阻止创建，需与精确重复区分）；响应顶层 quality_warnings"
        " 是泛化检索质量软提示（描述偏短、标签少于 3 个、缺 extra_keywords/attributes，"
        "非阻断，按 code 补齐后可 update_asset）；"
        "入库后按大类别/子类/场景动作/用途口语四类查询自测。视频必须提供 preview_key 与"
        " technical{duration,width,height}；音频提供 category 与 technical{duration}，voice 还需 transcript；"
        "图片不接受 technical/preview_key/proxy_key/transcript。字段错误返回 INVALID_ARGUMENT 与 details.errors。",
        _contract_schema("asset_create.json"),
    )


def _get_asset_tool() -> dict[str, Any]:
    return _tool(
        "get_asset",
        "【权限：只读】返回单条资产完整字段（asset.json）与派生 vector_status"
        "（text/image：pending|ready|failed|unavailable）；资产不存在返回 NOT_FOUND。",
        _asset_id_schema(),
    )


def _update_asset_schema() -> dict[str, Any]:
    base = _contract_schema("asset_update.json")
    properties = dict(base.get("properties", {}))
    properties["asset_id"] = {
        "type": "string",
        "pattern": ASSET_ID_PATTERN,
        "description": "要修改的资产 ID",
        "examples": ["as_0123456789ab"],
    }
    return {"type": "object", "properties": properties, "required": ["asset_id"], "additionalProperties": False}


def _update_asset_tool() -> dict[str, Any]:
    return _tool(
        "update_asset",
        "【权限：读写（仅自己创建的资产，主机可改任意资产）】按 asset_update.json 修改可写字段"
        "（category/caption/description/tags/extra_keywords/attributes/transcript/batch_id/preview_key/proxy_key），"
        "支持 if_revision 乐观锁（冲突返回 REVISION_CONFLICT 与 details.current_revision）；"
        "响应为更新后资产并附带顶层 quality_warnings 软提示（非阻断，按提示补齐泛化检索字段）；"
        "未知或不可变字段返回 INVALID_ARGUMENT；越权返回 FORBIDDEN（details.reason=not_owner/read_only）。",
        _update_asset_schema(),
    )


def _search_assets_tool() -> dict[str, Any]:
    return _tool(
        "search_assets",
        "【权限：只读】检索素材或列出资产（调用前先 get_contract(section='guides', names=['search']) 读检索指南正文）。"
        "空查询 query='' 配合过滤/分页即资产列表。非空查询同时从标签、全文（含标题/文件名/描述/分类中文词）、"
        "文本语义、视觉语义四路找候选，筛掉相关度不够的项后按语义匹配度排序。"
        "query 支持自然语言、关键词、单字（如“船”）、原文件名、资产编号 as_xxx 或哈希前缀、同义词与否定说法"
        "（如“无人声的背景音乐”）；库端只按词项做相关性判断，绝不因 query 文字自动改写 media_type/category/tags。"
        "注意：tags 是精确标签名 AND 硬过滤，拿不准库里是否有该标签名时不要传 tags，把词写进 query；"
        "media_type/category/tags 等过滤参数只在用户明确指定时传。"
        "返回 items（含 match_reason 与 vector_status）、total、limit、offset、notes、zero_hit、hint、"
        "zero_hit_stage、stage_counts 与 weak_items。zero_hit=true 时按 zero_hit_stage 处理："
        "hard_filter_empty 才说明筛选条件过严，可减少筛选标签或放宽媒体类型/分类/时长后重试；"
        "vector_not_ready 表示向量模型不可用，提示主人运行 cubby models pull 或改用更具体的关键词/标签词；"
        "no_candidate 表示四路都没召回到候选，优先换同义词/换个说法/用文件名关键词重试；"
        "admission_rejected 表示有候选但相关度不够，优先补充更具体的主体/场景词或换同义说法，不要乱加 tags 硬过滤。"
        "weak_items 只是弱相关参考（最多 5 条，不计入 total/zero_hit），不是正常命中。"
        "支持 media_type、category、tags、exclude_tags、status、owner、batch_id、"
        "duration_min/max、limit、offset、sort；可选 diversity（默认 off，仅在 sort=relevance 非空查询下传 light 时"
        "对前 50 已准入结果轻度打散、跨页无重漏）。口语拿不准时传 2–3 个 query_variants（同义变体，原 query 保留、"
        "一次批量编码做加法融合，不改硬过滤）；排除含特定词作标签/关键词的候选传 exclude_terms（准入阻断，"
        "不进结果也不进 weak_items，不改硬过滤池）；排除看过不要的资产传 exclude_asset_ids（只排除本次结果，"
        "不归档素材，空查询也生效）。zero_hit_stage 为 admission_rejected/no_candidate 时优先用 query_variants 换说法，"
        "不要删用户明确指定的 tags 或乱改硬过滤。不写库（仅记录用量）。",
        _contract_schema("search_request.json"),
    )


def _search_by_image_tool() -> dict[str, Any]:
    base = _contract_schema("search_request.json")
    properties = dict(base.get("properties", {}))
    for key in ("query", "sort", "diversity", "query_variants", "exclude_terms", "exclude_asset_ids"):
        properties.pop(key, None)
    properties["image_key"] = {
        "type": "string",
        "pattern": _IMAGE_KEY_PATTERN,
        "description": "查询图片对象 key；先用 get_upload_url(purpose=preview, mime=image/*) 上传",
    }
    properties["match_mode"] = {
        "type": "string",
        "enum": ["similar_scene", "near_duplicate"],
        "default": "similar_scene",
        "description": (
            "传图匹配模式（D-102）：similar_scene=找同场景/同构图素材（默认，chinese-clip-vit-b16 门槛 0.83）；"
            "near_duplicate=找同一素材近似克隆/压缩缩放版（门槛 0.90）"
        ),
        "examples": ["similar_scene", "near_duplicate"],
    }
    return _tool(
        "search_by_image",
        "【权限：只读】传图搜图：用 image_key 指向已上传的查询图片（JPEG/PNG/WebP，最大 10 MB、"
        "4000 万像素），先 get_upload_url(purpose=preview) 上传得到 previews/ key，再调用本工具。"
        "查询图用图像模型视觉塔编码，与库内图片原图及视频封面图像向量做余弦相似度。match_mode 默认 similar_scene"
        "（找同场景/同构图，chinese-clip-vit-b16 门槛 0.83，经真实画面判据校准）；想找近似克隆同款时显式传 "
        "match_mode=near_duplicate（保留原 0.90 严门槛）。结果固定按画面相似度降序。不支持 "
        "query/sort/diversity 与 query_variants/exclude_terms/exclude_asset_ids（传非空值报 INVALID_ARGUMENT）。"
        "硬过滤（media_type/category/tags/"
        "exclude_tags/status/owner/batch_id/duration_min/max）与分页 limit/offset 与 search_assets 同义；"
        "音频无图像向量，不参与匹配。返回结构与 search_assets 相同（weak_items 恒为空数组），"
        'match_reason.routes=["visual"]、'
        "visual_sim 为真实画面余弦相似度（0–1）；模型不可用/编码失败时 notes 含 visual: unavailable 且零命中。"
        "不写库（仅记录用量）；查询图片对象不上传入库，按孤儿对象宽限期回收。",
        {
            "type": "object",
            "properties": properties,
            "required": ["image_key"],
            "additionalProperties": False,
        },
    )


def _archive_asset_tool() -> dict[str, Any]:
    return _tool(
        "archive_asset",
        "【权限：读写（仅自己创建的资产，主机可归档任意资产）】归档（软删除）：status=archived、记录 archived_at、"
        "revision+1、写审计；对象与向量保留，默认不出现在列表/检索。不满足 owner 返回 FORBIDDEN"
        "（details.reason=not_owner）。",
        _asset_id_schema(),
    )


def _restore_asset_tool() -> dict[str, Any]:
    return _tool(
        "restore_asset",
        "【权限：读写（仅自己创建的资产，主机可恢复任意资产）】恢复归档资产为 active（清空 archived_at、revision+1、"
        "写审计）；非归档资产返回 INVALID_ARGUMENT；越权返回 FORBIDDEN。",
        _asset_id_schema(),
    )


def _delete_asset_tool() -> dict[str, Any]:
    return _tool(
        "delete_asset",
        "【权限：仅主机主人（持内置「本机」主人令牌）】彻底删除已归档资产："
        "必须提交 confirm_asset_id=asset_id 二次确认，"
        "事务删除记录、标签、向量、FTS，提交后清理未被其他资产引用的对象文件（删除失败不阻断并返回 warnings），"
        "不可恢复；未归档返回 INVALID_ARGUMENT；"
        "未持内置「本机」主人令牌的调用返回 FORBIDDEN（details.reason=host_only）。",
        _asset_id_schema(
            {
                "confirm_asset_id": {
                    "type": "string",
                    "pattern": ASSET_ID_PATTERN,
                    "description": "二次确认字段，必须等于 asset_id",
                }
            },
            required=["asset_id", "confirm_asset_id"],
        ),
    )


def tool_definitions() -> list[dict[str, Any]]:
    return [
        _get_contract_tool(),
        _library_health_tool(),
        _update_vocabulary_tool(),
        _find_duplicate_tool(),
        _get_upload_url_tool(),
        _get_download_url_tool(),
        _create_asset_tool(),
        _get_asset_tool(),
        _update_asset_tool(),
        _search_assets_tool(),
        _search_by_image_tool(),
        _archive_asset_tool(),
        _restore_asset_tool(),
        _delete_asset_tool(),
    ]


def find_tool(name: str) -> dict[str, Any] | None:
    for tool in tool_definitions():
        if tool["name"] == name:
            return tool
    return None

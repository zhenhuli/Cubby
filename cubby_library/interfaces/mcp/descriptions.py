"""MCP 自描述文本：initialize instructions 与指南摘要（docs/04 §2.1）。"""

from __future__ import annotations

INSTRUCTIONS = "\n".join(
    [
        "Cubby MCP 使用说明（必读）：",
        "",
        "1. 入库或查询前先拉取指南正文与契约：get_contract(section=all) 只返回指南摘要、Schemas 与词表，不含指南正文；"
        '入库前必须调用 get_contract(section="guides", names=["ingest"]) 拉取正文，'
        '检索/传图搜图前必须调用 get_contract(section="guides", names=["search"]) 拉取正文；'
        "词表供打标与检索参考，入库不拦截、不自动改标签；检索时 aliases 保留原词并补充规范词变体，不改写硬过滤。",
        "2. 标准入库顺序：find_duplicate（传 file_hash）→ get_upload_url（purpose=asset；"
        "视频再传 purpose=preview 封面，可选 purpose=proxy）→ 对返回的 upload_url 发 HTTP PUT 上传文件 → "
        "create_asset 提交元数据与对象 key；新建图片/视频响应顶层 near_duplicates 是感知哈希近重复提示"
        "（同媒体类型最多 5 条，不阻止入库、不等于精确重复，需核对是否误传变体）；"
        "创建、重复与修改响应顶层 quality_warnings 是泛化检索质量软提示（非阻断时按 code 补齐字段）；"
        "get_asset 检查 vector_status，再用 search_assets 做泛化查询自测。",
        "3. 硬规则：caption（2–120 字）、description（20–4000 字）、tags（1–20 个）必填；"
        "视频必须提供 preview_key 与 technical{duration,width,height}；音频必须提供 category 与 technical{duration}，"
        "category=voice 时 transcript 必填；图片不接受 technical、preview_key、proxy_key、transcript；"
        "禁止伪造 asset_key 或 file_hash。",
        "4. description 的目标不是还原原片，而是让检索后的剪辑 Agent 无需再抽帧或重新识别就能判断素材是什么、"
        "怎么拍、能怎么用：首段约 100–200 字写检索摘要（主体 + 核心动作/状态 + 场景 + 关键属性 + 景别/风格/用途），"
        "后段补剪辑可用性信息（景别、构图、运镜、光线/色调、动作与时间变化、画面文字/水印/遮挡、声音类型、"
        "适合段落/用途/情绪）；从泛化检索视角写：主体要带具体词、上位类别、同义词/口语词与常见英文词，"
        "并覆盖场景、动作、用途和用户可能的口语说法（词表只是业务参考，不能覆盖跨领域泛化查询）；"
        "只写看得见听得到的事实，不编造；caption 写具体一句话；tags 用 3–8 个短分类词（大类+子类+场景）；"
        "extra_keywords 放同义词/上位词/口语词/英文词/品牌细节，重要词放前；"
        "attributes 用稳定键记录主体/场景/动作/景别/用途；"
        "transcript 保留原话；避免“素材/视频/好看”等空泛词。入库后按大类别、子类、场景动作、用途口语四类查询自测，"
        "搜不到就补字段再测。",
        "5. 校验失败按 details.errors[] 逐字段修正后重试，不要重复提交同一非法 payload；"
        "命中归档资产返回 notes 含 duplicate_archived 时不自动恢复，需主人 restore_asset 后再 update_asset，"
        "或由主人彻底删除。",
        "6. 权限：只读令牌可检索/查看/下载/取契约/健康度；读写令牌另可申请上传、创建资产，"
        "并只能修改/归档/恢复 owner 为自身令牌名的资产；彻底删除仅持内置「本机」主人令牌可执行。",
        "7. 下载先 get_download_url（variant=original|preview|proxy）再 GET download_url；"
        "search_assets 空查询 + 过滤/分页即资产列表，非空查询走标签/全文/文本语义/视觉语义四路融合排序；"
        "search_by_image 传图搜图：先 get_upload_url(purpose=preview, mime=image/*) 上传查询图片，"
        "再用返回的 previews/ key 作为 image_key 调用；match_mode 默认 similar_scene（同场景/构图 0.83），"
        "找近似克隆同款传 near_duplicate（0.90），固定相似度降序，"
        "不支持 query/sort/diversity 及 query_variants/exclude_terms/exclude_asset_ids（最大 10 MB、JPEG/PNG/WebP）；"
        "notes 出现 vector: unavailable 或 visual: unavailable 表示模型缺失降级，可提示主人运行 cubby models pull。"
        "文本查询零命中时先看 zero_hit_stage：hard_filter_empty 才放宽过滤条件；"
        "vector_not_ready 提示补齐模型或换关键词；"
        "no_candidate/admission_rejected 优先传 2–3 个 query_variants 换同义说法或核对 hint，"
        "排除看过不要的素材用 exclude_asset_ids、排除标签负向词用 exclude_terms，不要乱加或删改 tags 硬过滤；"
        "weak_items（最多 5 条、不计入 total/zero_hit）只是被门槛拒绝的弱相关参考，不是正常命中；传图搜图不做弱兜底。",
        "8. 词表维护仅持内置「本机」主人令牌可做：先 get_contract(section=vocabulary) 读取当前词表，修改后调用 "
        "update_vocabulary 完整提交 version/groups/aliases/forbidden（整体替换，未提交条目会被移除），"
        "版本自动递增并写审计 vocabulary.update；规则与流程见 vocabulary 指南。",
    ]
)

GUIDE_SUMMARIES: dict[str, str] = {
    "ingest": "完整入库流程、逐字段与泛化检索写法、分媒体/机器人模板、质量提示与错误修正闭环",
    "search": "自然语言、标签/过滤与传图搜图查询，结果解读、weak_items 弱相关参考与下载流程",
    "inspect": "主机巡检：空查询翻页 → get_asset 与泛化查询自测 → 人确认 → update_asset",
    "vocabulary": "主机词表维护：读取当前词表 → 修改并整体写回 update_vocabulary → 校验与审计",
}

"""检索召回/融合/重排的唯一常量源（docs/05 §3；调参前须跑评测集）。"""

from __future__ import annotations

ROUTE_K = 200
RRF_K = 60
ROUTE_NAMES: tuple[str, ...] = ("tag", "fulltext", "text", "visual")
ROUTE_WEIGHTS: dict[str, float] = {
    "tag": 1.0,
    "fulltext": 1.0,
    "text": 1.0,
    "visual": 1.0,
}

RERANK_WEIGHTS: dict[str, float] = {
    "tag_coverage": 0.17,
    "semantic_sim": 0.51,
    "bm25_norm": 0.06,
    "field_exact": 0.14,
    "quality": 0.05,
    "freshness": 0.04,
    "usage": 0.03,
}

# 文本与视觉语义按统一语义块计价：视觉模型的余弦分布更压缩，按模型校准后在语义块内取最强证据，避免图片/视频双计。
VISUAL_SEMANTIC_GAINS: dict[str, float] = {"chinese-clip-vit-b16": 1.5}
DEFAULT_VISUAL_SEMANTIC_GAIN = 1.0

# 相关度准入门槛：按向量模型分别校准，未列出的模型使用保守默认值（切换模型后应跑评测集复核）。
# 2026-12-21（D-085）经合成集 30 条 + 真实库 draft 集复核：文本门槛 0.422 → 0.48，压掉同海域/同乐器类近域误召回。
# 2026-12-21（D-086）加入真实库近域负例（鸟叫/蝉鸣/爵士乐/雨伞雨声）复核：文本 0.48 → 0.51、视觉 0.43 → 0.44。
TEXT_RELEVANCE_FLOORS: dict[str, float] = {"bge-small-zh-v1.5": 0.51}
VISUAL_RELEVANCE_FLOORS: dict[str, float] = {"chinese-clip-vit-b16": 0.44}
DEFAULT_TEXT_RELEVANCE_FLOOR = 0.51
DEFAULT_VISUAL_RELEVANCE_FLOOR = 0.44
# 纯视觉弱擦线文本佐证线（D-104）：零词法覆盖且未过文本门槛时，视觉单独准入要求文本塔分数不低于该线。
VISUAL_TEXT_CORROBORATION_FLOORS: dict[str, float] = {"bge-small-zh-v1.5": 0.40}
DEFAULT_VISUAL_TEXT_CORROBORATION_FLOOR = 0.40
# 强视觉豁免线（D-104）：visual_sim 达到该线的强视觉命中允许跨模态独立准入，不受文本佐证线约束。
VISUAL_STRONG_RELEVANCE_FLOORS: dict[str, float] = {"chinese-clip-vit-b16": 0.50}
DEFAULT_VISUAL_STRONG_RELEVANCE_FLOOR = 0.50

# 词法豁免（标签/全文/精确字段）需达到的查询覆盖率，避免长查询里单个短词或标签绕过语义门槛。
LEXICAL_COVERAGE_FLOOR = 0.5

# 相对语义截断（D-088）：仅靠语义准入的候选，其语义相似度需达到本次候选最高语义相似度的该比例；
# 精确字段/标签/全文覆盖达到门槛的词法命中不受相对截断影响。
SEMANTIC_RELATIVE_CUTOFF = 0.83
LEXICAL_ADMISSION_RULES: frozenset[str] = frozenset({"field_exact", "tag_coverage", "fulltext_coverage"})

# 零命中弱相关参考（D-096）：仅在严格准入结果 total=0 时作为单独 weak_items 输出，
# 不计入 items/total/zero_hit，不改变评测口径；阈值低于对应语义准入门槛，只做核对与补充描述提示。
WEAK_TEXT_RELEVANCE_FLOORS: dict[str, float] = {"bge-small-zh-v1.5": 0.47}
DEFAULT_WEAK_TEXT_RELEVANCE_FLOOR = 0.47
WEAK_VISUAL_RELEVANCE_FLOORS: dict[str, float] = {"chinese-clip-vit-b16": 0.42}
DEFAULT_WEAK_VISUAL_RELEVANCE_FLOOR = 0.42
# 音频弱参考单独阈值（D-098）：低于音频正常准入 0.59，避免弱参考噪音过高。
WEAK_AUDIO_TEXT_RELEVANCE_FLOORS: dict[str, float] = {"bge-small-zh-v1.5": 0.50}
DEFAULT_WEAK_AUDIO_TEXT_RELEVANCE_FLOOR = 0.50
WEAK_FALLBACK_MAX_ITEMS = 5

# 音频只有文本语义证据（没有视觉模态做补充），D-089 起语义准入使用更高的文本门槛；
# 校准自真实库：近域误报 0.548–0.556、非 gold 弱尾部 0.575–0.584、真值语义命中最低 0.606。
AUDIO_TEXT_RELEVANCE_FLOORS: dict[str, float] = {"bge-small-zh-v1.5": 0.59}
DEFAULT_AUDIO_TEXT_RELEVANCE_FLOOR = 0.59

# 传图搜图（图像查询向量 vs 入库图像向量）相似度门槛（D-095）：
# 2026-12-21 在开发库 13 条视觉素材（9 图 + 4 视频封面）上离线校准：
# 65 个变形查询（缩放/JPEG 压缩/5% 与 10% 裁剪/亮度）对自身最低 0.949（JPEG q30）、10% 裁剪最低 0.961，
# 不同素材最高 0.861；取 0.90 为保守门槛，换图像模型后须重跑校准。
IMAGE_QUERY_RELEVANCE_FLOORS: dict[str, float] = {"chinese-clip-vit-b16": 0.90}
DEFAULT_IMAGE_QUERY_RELEVANCE_FLOOR = 0.90

# 传图搜图同场景/同构图模式门槛（D-102）：chinese-clip-vit-b16 经 22 个跨场景真实查询 × Top-8 目视判据校准
# （整体与奇偶分半返回结果相关率 grade≥1 均为 1.000，非空查询覆盖从 0.90 的 3/22 提升到 15/22）；换模型须重校。
IMAGE_SCENE_RELEVANCE_FLOORS: dict[str, float] = {"chinese-clip-vit-b16": 0.83}
DEFAULT_IMAGE_SCENE_RELEVANCE_FLOOR = 0.83

FRESHNESS_HALF_LIFE_DAYS = 30.0
TAG_WEIGHT = 1.0
KEYWORD_WEIGHT = 0.5

# D-100 Phase 2 开关：多视图召回/特征、LTR 排序器默认模式与 MMR 轻量多样性参数。
# DEFAULT_RANKER_MODE 只有簇隔离 OOF 硬门禁全部达标才允许改为 "ltr"；运行时通过模块属性动态读取以便测试注入。
MULTIVIEW_ENABLED = True
DEFAULT_RANKER_MODE = "rule"
MMR_LAMBDA = 0.85
MMR_POOL_SIZE = 50

# D-102 显式补充变体与词表规范词共享的最大补充变体数，以及多路一致命中的规则栈排序加分参数。
MAX_EXTRA_VARIANTS = 6
VARIANT_SUPPORT_BONUS = 0.01
VARIANT_SUPPORT_BONUS_MAX_HITS = 3

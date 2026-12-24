"""B0 基线与无争议切片构建辅助：IME 碎片识别、文件名盲测、字面证据切片与 pooled 标注模板（D-097）。"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

DEFAULT_LITERAL_CHARS: tuple[str, ...] = ("船", "街", "山", "水", "树", "河", "风")
_IME_MIXED_RE = re.compile(r"[\u4e00-\u9fff][A-Za-z]|[A-Za-z][\u4e00-\u9fff]")
_FILENAME_SPLIT_RE = re.compile(r"[_\-\s\.（）()【】\[\]]+")
_COMMON_ENGLISH = {
    "vlog",
    "bgm",
    "sfx",
    "video",
    "music",
    "photo",
    "image",
    "logo",
    "cat",
    "dog",
    "raw",
    "clip",
    "city",
    "view",
    "jazz",
    "rock",
    "neon",
    "bokeh",
    "drone",
    "lofi",
    "beach",
    "ocean",
    "night",
    "light",
    "sunset",
    "coffee",
    "food",
    "travel",
    "morning",
    "nature",
    "flower",
    "forest",
    "water",
    "street",
    "window",
}
_PINYIN_HINT_RE = re.compile(r"(zh|ch|sh|iao|ang|eng|ing|ong|ian|uan|ai|ao|ou|en|ei)")


def is_ime_fragment(query: str) -> bool:
    """识别输入法未上屏铁证碎片：含拼音分隔单引号，或汉字与 ASCII 字母直接相邻混输。"""
    text = query.strip()
    if "'" in text or "’" in text:
        return True
    return bool(_IME_MIXED_RE.search(text))


def looks_like_pure_pinyin(query: str) -> bool:
    """启发式标记疑似纯小写拼音串（仅作人工复核参考，绝不据此自动删除查询）。"""
    text = query.strip()
    if not (text.isascii() and text.isalpha() and text.islower()):
        return False
    if len(text) < 3 or text in _COMMON_ENGLISH:
        return False
    return bool(_PINYIN_HINT_RE.search(text))


def extract_filename_fragment(meta: Mapping[str, Any]) -> str | None:
    """从 source_filename stem 提取 ≥4 字且未在 caption/tags 中出现的首个分段（前 16 字），无则返回 None。"""
    technical = meta.get("technical") if isinstance(meta.get("technical"), Mapping) else {}
    raw_name = technical.get("source_filename")
    if not raw_name or not str(raw_name).strip():
        return None
    stem = Path(str(raw_name)).stem
    caption = str(meta.get("caption") or "")
    tags = [str(tag) for tag in (meta.get("tags") or [])]
    for part in _FILENAME_SPLIT_RE.split(stem):
        if len(part) >= 4 and part not in caption and all(part not in tag for tag in tags):
            return part[:16]
    return None


def build_filename_cases(metadata: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """生成文件名盲测集：金标为文件名对应资产本身，source=filename、confirmed、must_hit=[asset_id]。"""
    cases: list[dict[str, Any]] = []
    for asset_id in sorted(metadata):
        meta = metadata[asset_id]
        if meta.get("status") != "active":
            continue
        fragment = extract_filename_fragment(meta)
        if not fragment:
            continue
        cases.append(
            {
                "case_id": f"fn_{asset_id}",
                "query": fragment,
                "difficulty": "medium",
                "media": str(meta.get("media_type") or "mixed"),
                "source": "filename",
                "review_status": "confirmed",
                "filters": {},
                "expected": {
                    "must_hit": [asset_id],
                    "should_hit": [],
                    "must_not": [],
                    "zero_hit": False,
                },
            }
        )
    return cases


def build_literal_cases(
    metadata: Mapping[str, Mapping[str, Any]],
    chars: Sequence[str] = DEFAULT_LITERAL_CHARS,
) -> list[dict[str, Any]]:
    """生成字面证据切片：标题明写该字的资产必须在检索中出现。

    must_hit 取标题最短的前 3 条核心代表（保证 Top10 可容纳完整召回判据）；
    全部标题包含该字的活跃资产写入 judged_pool 与 relevance_grades（核心 2 级、其余 1 级），
    使 precision_at_5、nDCG 与 unjudged_at_10 都基于完整字面判据计算。
    """
    active = [(aid, meta) for aid, meta in metadata.items() if meta.get("status") == "active"]
    cases: list[dict[str, Any]] = []
    for char in chars:
        token = str(char).strip()
        if not token:
            continue
        hits = [(aid, meta) for aid, meta in active if token in str(meta.get("caption") or "")]
        if not hits:
            continue
        hits.sort(key=lambda pair: (len(str(pair[1].get("caption") or "")), str(pair[0])))
        must_hit = [str(aid) for aid, _meta in hits[:3]]
        must_set = set(must_hit)
        judged_pool = sorted(str(aid) for aid, _meta in hits)
        grades = {str(aid): (2 if str(aid) in must_set else 1) for aid, _meta in hits}
        media_types = {str(meta.get("media_type") or "mixed") for _aid, meta in hits}
        media = next(iter(media_types)) if len(media_types) == 1 else "mixed"
        cases.append(
            {
                "case_id": f"lit_char_{len(cases) + 1:02d}",
                "query": token,
                "difficulty": "medium",
                "media": media,
                "source": "manual",
                "review_status": "confirmed",
                "filters": {},
                "expected": {
                    "must_hit": must_hit,
                    "should_hit": [],
                    "must_not": [],
                    "zero_hit": False,
                    "judged_pool": judged_pool,
                    "relevance_grades": grades,
                },
            }
        )
    return cases


def build_pooled_template(items: Sequence[Mapping[str, Any]], library_signature: str) -> list[dict[str, Any]]:
    """把真实意图查询及其当前检索 Top-K 候选汇总为待人工判相关性模板（draft，填写确认后再转 confirmed）。"""
    rows: list[dict[str, Any]] = []
    for index, entry in enumerate(items, 1):
        query = str(entry.get("query") or "").strip()
        if not query:
            continue
        candidates: list[dict[str, Any]] = []
        seen: set[str] = set()
        for hit in entry.get("results") or []:
            aid = str(hit.get("asset_id") or "")
            if not aid or aid in seen:
                continue
            seen.add(aid)
            candidates.append(
                {
                    "asset_id": aid,
                    "caption": hit.get("caption"),
                    "media_type": hit.get("media_type"),
                    "category": hit.get("category"),
                }
            )
        rows.append(
            {
                "case_id": f"b0_pooled_{index:03d}",
                "query": query,
                "difficulty": "medium",
                "media": "mixed",
                "source": "usage",
                "review_status": "draft",
                "filters": {},
                "library_signature": library_signature or None,
                "expected": {
                    "must_hit": [],
                    "should_hit": [],
                    "must_not": [],
                    "zero_hit": False,
                    "judged_pool": [c["asset_id"] for c in candidates],
                },
                "pooled_candidates": candidates,
                "review_note": (
                    "人工核对原图/原视频后填写：强相关 asset_id 填入 expected.must_hit，一般相关填入 should_hit；"
                    "judged_pool 保留为已核对候选全集。若库内确无相关素材，改 difficulty=negative 且 "
                    "expected.zero_hit=true、must_hit=[]。填写完成后再把 review_status 改为 confirmed 运行评测。"
                ),
            }
        )
    return rows

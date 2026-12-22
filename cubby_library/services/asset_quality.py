"""入库元数据质量软提示（D-096）：只提示、不阻断，不写入数据库。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

DESCRIPTION_SOFT_MIN = 80
TAGS_SOFT_MIN = 3

WarningItem = dict[str, str]


def _warning(code: str, field: str, message: str, hint: str) -> WarningItem:
    return {"code": code, "field": field, "message": message, "hint": hint}


def quality_warnings(asset: Mapping[str, Any]) -> list[WarningItem]:
    """按最终资产字段返回面向泛化检索的软提示，不参与严格校验。"""
    description = asset.get("description")
    text = description if isinstance(description, str) else ""
    tags = asset.get("tags")
    tag_count = len(tags) if isinstance(tags, list) else 0
    extra = asset.get("extra_keywords")
    attributes = asset.get("attributes")

    warnings: list[WarningItem] = []
    if len(text) < DESCRIPTION_SOFT_MIN:
        warnings.append(
            _warning(
                "description_short",
                "description",
                "描述偏短，泛化检索时不容易被搜到",
                "建议首段 100–200 字，写清主体与上位类别、同义词/口语词、场景、动作和用途",
            )
        )
    if tag_count < TAGS_SOFT_MIN:
        warnings.append(
            _warning(
                "few_tags",
                "tags",
                "标签少于 3 个",
                "建议 3–8 个短分类词，覆盖大类别和具体子类",
            )
        )
    if not isinstance(extra, list) or not extra:
        warnings.append(
            _warning(
                "no_extra_keywords",
                "extra_keywords",
                "未填写补充关键词",
                "补充同义词、上位类别、口语说法或英文常用词，把最重要的放前面",
            )
        )
    if not isinstance(attributes, dict) or not attributes:
        warnings.append(
            _warning(
                "no_attributes",
                "attributes",
                "未填写属性",
                "用稳定键值补充主体、场景、动作、景别/运镜或用途",
            )
        )
    return warnings

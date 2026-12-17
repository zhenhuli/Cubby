"""严格校验的可配置上下限（对应 config.validation）。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ValidationLimits:
    """字段长度与数量限制；默认值见 docs/03 §3。"""

    caption_min: int = 2
    caption_max: int = 120
    description_min: int = 20
    description_max: int = 4000
    max_tags: int = 20
    tag_max_len: int = 40
    max_attributes: int = 20

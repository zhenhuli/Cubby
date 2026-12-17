"""校验与规范化公共入口（docs/03 §2、§5）。"""

from __future__ import annotations

from cubby_library.validation.asset import (
    IMMUTABLE_FIELDS,
    WRITABLE_FIELDS,
    validate_asset_create,
    validate_asset_patch,
)
from cubby_library.validation.common import field_error, raise_invalid
from cubby_library.validation.limits import ValidationLimits
from cubby_library.validation.normalize import (
    dedupe_preserve,
    normalize_attributes,
    normalize_keywords,
    normalize_tag,
    normalize_tags,
    normalize_text,
    sanitize_source_filename,
)
from cubby_library.validation.schemas import (
    SCHEMA_NAMES,
    default_schema_dir,
    load_schema,
    validate_payload_against_schema,
    validate_schema,
)
from cubby_library.validation.vocabulary import (
    DEFAULT_VOCABULARY,
    default_vocabulary,
    load_vocabulary,
    validate_vocabulary_data,
    vocabulary_path,
)

__all__ = [
    "DEFAULT_VOCABULARY",
    "IMMUTABLE_FIELDS",
    "SCHEMA_NAMES",
    "WRITABLE_FIELDS",
    "ValidationLimits",
    "dedupe_preserve",
    "default_schema_dir",
    "default_vocabulary",
    "field_error",
    "load_schema",
    "load_vocabulary",
    "normalize_attributes",
    "normalize_keywords",
    "normalize_tag",
    "normalize_tags",
    "normalize_text",
    "raise_invalid",
    "sanitize_source_filename",
    "validate_asset_create",
    "validate_asset_patch",
    "validate_payload_against_schema",
    "validate_schema",
    "validate_vocabulary_data",
    "vocabulary_path",
]

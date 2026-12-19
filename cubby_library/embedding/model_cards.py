"""模型卡（model.json）：模型规格数据化、内置注册表与解析校验（docs/05 §4）。

模型卡描述一个模型"是什么、怎么编码、需要哪些文件、从哪里下载"：
- 内置模型卡定义在 `BUILTIN_MODELS`，随代码发布；
- 用户自定义模型在 `models/<模型名>/model.json` 放置同结构模型卡；
- 架构（arch）决定使用哪一个内置编码器族，不执行任何第三方代码。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cubby_library.errors import CubbyError

CARD_FILENAME = "model.json"
CARD_SCHEMA_VERSION = 1
SUPPORTED_MODALITIES = ("text", "image")
SUPPORTED_ARCHS = ("bert-mean", "clip")
ARCH_MODALITY: dict[str, str] = {"bert-mean": "text", "clip": "image"}
SUPPORTED_POOLING = ("mean", "cls")

_CARD_KEYS = frozenset(
    {
        "schema",
        "name",
        "modality",
        "arch",
        "dim",
        "max_tokens",
        "pooling",
        "query_prefix",
        "passage_prefix",
        "file_groups",
        "sources",
        "downloads",
        "description",
    }
)
_REQUIRED_KEYS = ("schema", "name", "modality", "arch", "dim", "max_tokens", "file_groups")


@dataclass(frozen=True)
class ModelSource:
    """在线下载源（如 huggingface 官方源与国内镜像）。"""

    name: str
    base_url: str


@dataclass(frozen=True)
class ModelDownload:
    """在线下载映射：远程仓库路径 → 模型目录内文件名。"""

    remote_path: str
    filename: str


@dataclass(frozen=True)
class ModelCard:
    name: str
    modality: str
    arch: str
    dim: int
    max_tokens: int
    pooling: str = "none"
    query_prefix: str = ""
    passage_prefix: str = ""
    file_groups: tuple[tuple[str, ...], ...] = ()
    sources: tuple[ModelSource, ...] = ()
    downloads: tuple[ModelDownload, ...] = ()
    description: str = ""

    @property
    def fingerprint(self) -> str:
        """影响向量结果的规格指纹：任一项变化都会让旧向量缓存键失效并触发重算。"""
        payload = json.dumps(
            {
                "name": self.name,
                "arch": self.arch,
                "dim": self.dim,
                "max_tokens": self.max_tokens,
                "pooling": self.pooling,
                "query_prefix": self.query_prefix,
                "passage_prefix": self.passage_prefix,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    @property
    def hash_key(self) -> str:
        """向量缓存哈希键：模型名 + 规格指纹，避免同名模型卡改参数后误复用旧向量。"""
        return f"{self.name}#{self.fingerprint}"


def is_safe_model_name(name: str) -> bool:
    """模型名只允许单层目录名，避免配置指向 models 目录之外。"""
    if not name or name in (".", "..") or ".." in name:
        return False
    return "/" not in name and "\\" not in name and ":" not in name


def _card_error(message: str, hint: str = "修正模型目录下的 model.json 后重试") -> CubbyError:
    return CubbyError("MODEL_UNAVAILABLE", message, hint=hint)


def _check_card_keys(raw: dict[str, Any]) -> None:
    unknown = sorted(set(raw) - _CARD_KEYS)
    if unknown:
        raise _card_error(f"模型卡包含未知字段：{', '.join(unknown)}")
    missing = [key for key in _REQUIRED_KEYS if key not in raw]
    if missing:
        raise _card_error(f"模型卡缺少必填字段：{', '.join(missing)}")


def _parse_identity(raw: dict[str, Any], expected_name: str | None) -> tuple[str, str]:
    schema = raw["schema"]
    if isinstance(schema, bool) or schema != CARD_SCHEMA_VERSION:
        raise _card_error(f"模型卡 schema 必须为 {CARD_SCHEMA_VERSION}")
    name = raw["name"]
    if not isinstance(name, str) or not is_safe_model_name(name):
        raise _card_error("模型卡 name 非法：只允许单层目录名")
    if expected_name is not None and name != expected_name:
        raise _card_error(f"模型卡 name（{name}）与模型目录名（{expected_name}）不一致")
    modality = raw["modality"]
    if modality not in SUPPORTED_MODALITIES:
        raise _card_error("模型卡 modality 只能是 text 或 image")
    return name, str(modality)


def _parse_int(raw: dict[str, Any], key: str) -> int:
    value = raw[key]
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise _card_error(f"模型卡 {key} 必须是正整数")
    return value


def _parse_encoding(raw: dict[str, Any], modality: str) -> tuple[str, int, int, str, str, str]:
    arch = raw["arch"]
    if arch not in SUPPORTED_ARCHS:
        raise _card_error(f"不支持的模型架构：{arch}（支持 {', '.join(SUPPORTED_ARCHS)}）")
    if ARCH_MODALITY[str(arch)] != modality:
        raise _card_error(f"模型架构 {arch} 与 modality {modality} 不匹配")
    dim = _parse_int(raw, "dim")
    max_tokens = _parse_int(raw, "max_tokens")
    default_pooling = "mean" if modality == "text" else "none"
    pooling = raw.get("pooling", default_pooling)
    if modality == "text" and pooling not in SUPPORTED_POOLING:
        raise _card_error("文本模型 pooling 只能是 mean 或 cls")
    if modality == "image" and pooling != "none":
        raise _card_error("图像模型 pooling 只能为 none")
    query_prefix = raw.get("query_prefix", "")
    passage_prefix = raw.get("passage_prefix", "")
    if not isinstance(query_prefix, str) or not isinstance(passage_prefix, str):
        raise _card_error("模型卡 query_prefix / passage_prefix 必须是字符串")
    if modality == "image" and passage_prefix:
        raise _card_error("图像模型不支持 passage_prefix")
    return str(arch), dim, max_tokens, str(pooling), query_prefix, passage_prefix


def _safe_filename(value: object) -> str:
    if not isinstance(value, str) or not is_safe_model_name(value):
        raise _card_error(f"模型卡文件路径非法：{value}")
    return value


def _parse_file_groups(raw: dict[str, Any]) -> tuple[tuple[str, ...], ...]:
    value = raw["file_groups"]
    if not isinstance(value, list) or not value:
        raise _card_error("模型卡 file_groups 必须是非空的分组列表")
    groups: list[tuple[str, ...]] = []
    for group in value:
        if not isinstance(group, list) or not group:
            raise _card_error("模型卡 file_groups 每组必须是非空文件名列表")
        names = tuple(_safe_filename(item) for item in group)
        if CARD_FILENAME in names:
            raise _card_error("模型卡 file_groups 不能包含 model.json（由模型卡自身管理）")
        if len(set(names)) != len(names):
            raise _card_error("模型卡 file_groups 同一组内文件名重复")
        groups.append(names)
    return tuple(groups)


def _parse_sources(raw: dict[str, Any]) -> tuple[ModelSource, ...]:
    value = raw.get("sources", [])
    if not isinstance(value, list):
        raise _card_error("模型卡 sources 必须是列表")
    sources: list[ModelSource] = []
    for item in value:
        if not isinstance(item, dict):
            raise _card_error("模型卡 sources 每项必须是对象")
        name, base_url = item.get("name"), item.get("base_url")
        if not isinstance(name, str) or not name.strip():
            raise _card_error("模型卡 sources[].name 必须是非空字符串")
        if not isinstance(base_url, str) or not base_url.startswith(("http://", "https://")):
            raise _card_error("模型卡 sources[].base_url 必须以 http:// 或 https:// 开头")
        sources.append(ModelSource(name.strip(), base_url.rstrip("/")))
    return tuple(sources)


def _parse_downloads(raw: dict[str, Any], groups: tuple[tuple[str, ...], ...]) -> tuple[ModelDownload, ...]:
    value = raw.get("downloads", [])
    if not isinstance(value, list):
        raise _card_error("模型卡 downloads 必须是列表")
    known = {name for group in groups for name in group}
    downloads: list[ModelDownload] = []
    for item in value:
        if not isinstance(item, dict):
            raise _card_error("模型卡 downloads 每项必须是对象")
        remote_path, filename = item.get("remote_path"), item.get("filename")
        if not isinstance(remote_path, str) or not remote_path or ".." in remote_path.split("/"):
            raise _card_error("模型卡 downloads[].remote_path 非法")
        safe_name = _safe_filename(filename)
        if safe_name not in known:
            raise _card_error(f"模型卡 downloads[].filename 不在 file_groups 中：{safe_name}")
        downloads.append(ModelDownload(remote_path, safe_name))
    return tuple(downloads)


def card_from_dict(raw: object, *, expected_name: str | None = None) -> ModelCard:
    """解析并严格校验模型卡 JSON 对象；任何字段问题抛 MODEL_UNAVAILABLE。"""
    if not isinstance(raw, dict):
        raise _card_error("模型卡顶层必须是 JSON 对象")
    _check_card_keys(raw)
    name, modality = _parse_identity(raw, expected_name)
    arch, dim, max_tokens, pooling, query_prefix, passage_prefix = _parse_encoding(raw, modality)
    groups = _parse_file_groups(raw)
    sources = _parse_sources(raw)
    downloads = _parse_downloads(raw, groups)
    description = raw.get("description", "")
    if not isinstance(description, str):
        raise _card_error("模型卡 description 必须是字符串")
    return ModelCard(
        name=name,
        modality=modality,
        arch=arch,
        dim=dim,
        max_tokens=max_tokens,
        pooling=pooling,
        query_prefix=query_prefix,
        passage_prefix=passage_prefix,
        file_groups=groups,
        sources=sources,
        downloads=downloads,
        description=description,
    )


def read_card(folder: Path, *, expected_name: str | None = None) -> ModelCard | None:
    """读取目录下的 model.json；不存在返回 None，非法抛 MODEL_UNAVAILABLE。"""
    path = folder / CARD_FILENAME
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise _card_error("模型卡 model.json 无法读取或不是合法 JSON") from exc
    return card_from_dict(raw, expected_name=expected_name)


def _hf_sources(repo: str) -> tuple[ModelSource, ...]:
    return (
        ModelSource("huggingface", f"https://huggingface.co/{repo}/resolve/main"),
        ModelSource("hf-mirror", f"https://hf-mirror.com/{repo}/resolve/main"),
    )


BUILTIN_MODELS: tuple[ModelCard, ...] = (
    ModelCard(
        name="bge-small-zh-v1.5",
        modality="text",
        arch="bert-mean",
        dim=512,
        max_tokens=512,
        pooling="mean",
        file_groups=(("model.onnx", "tokenizer.json"),),
        sources=_hf_sources("Xenova/bge-small-zh-v1.5"),
        downloads=(
            ModelDownload("onnx/model.onnx", "model.onnx"),
            ModelDownload("tokenizer.json", "tokenizer.json"),
        ),
        description="中文文本向量（默认，512 维）",
    ),
    ModelCard(
        name="chinese-clip-vit-b16",
        modality="image",
        arch="clip",
        dim=512,
        max_tokens=52,
        pooling="none",
        file_groups=(
            ("model_quantized.onnx", "tokenizer.json", "preprocessor_config.json"),
            ("vision_model.onnx", "text_model.onnx", "tokenizer.json", "preprocessor_config.json"),
        ),
        sources=_hf_sources("Xenova/chinese-clip-vit-base-patch16"),
        downloads=(
            ModelDownload("onnx/model_quantized.onnx", "model_quantized.onnx"),
            ModelDownload("tokenizer.json", "tokenizer.json"),
            ModelDownload("preprocessor_config.json", "preprocessor_config.json"),
        ),
        description="中英文图像向量（默认，以文搜图/视频封面）",
    ),
    ModelCard(
        name="multilingual-e5-small",
        modality="text",
        arch="bert-mean",
        dim=384,
        max_tokens=512,
        pooling="mean",
        query_prefix="query: ",
        passage_prefix="passage: ",
        file_groups=(("model.onnx", "tokenizer.json"),),
        sources=_hf_sources("Xenova/multilingual-e5-small"),
        downloads=(
            ModelDownload("onnx/model_quantized.onnx", "model.onnx"),
            ModelDownload("tokenizer.json", "tokenizer.json"),
        ),
        description="多语言轻量文本向量（384 维，非默认，未经评测基线）",
    ),
    ModelCard(
        name="bge-m3",
        modality="text",
        arch="bert-mean",
        dim=1024,
        max_tokens=8192,
        pooling="cls",
        file_groups=(("model.onnx", "tokenizer.json"),),
        sources=_hf_sources("Xenova/bge-m3"),
        downloads=(
            ModelDownload("onnx/model_quantized.onnx", "model.onnx"),
            ModelDownload("tokenizer.json", "tokenizer.json"),
        ),
        description="多语言长文本向量（1024 维，非默认，量化权重约 570MB，未经评测基线）",
    ),
)
_BUILTIN_BY_NAME: dict[str, ModelCard] = {card.name: card for card in BUILTIN_MODELS}


def builtin_card(name: str) -> ModelCard | None:
    return _BUILTIN_BY_NAME.get(name)


def builtin_cards() -> tuple[ModelCard, ...]:
    return BUILTIN_MODELS


def resolve_card(name: str, folder: Path) -> ModelCard:
    """解析模型卡：目录内 model.json 优先，其次内置注册表；都没有时报 MODEL_UNAVAILABLE。"""
    card = read_card(folder, expected_name=name)
    if card is not None:
        return card
    builtin = builtin_card(name)
    if builtin is not None:
        return builtin
    raise _card_error(
        f"未找到模型卡（model.json）：{name}",
        hint=(
            f"自定义模型需在 models/{name}/model.json 提供模型卡（字段见 docs/05 §4）；内置可选模型见 cubby models list"
        ),
    )


def select_file_group(card: ModelCard, folder: Path) -> tuple[str, ...]:
    """选出最接近齐备的文件组：任一组完整即返回该组；否则返回缺文件最少的一组（并列取靠前）。"""
    best: tuple[str, ...] | None = None
    best_missing: list[str] = []
    for group in card.file_groups:
        missing = [name for name in group if not (folder / name).is_file()]
        if not missing:
            return group
        if best is None or len(missing) < len(best_missing):
            best, best_missing = group, missing
    assert best is not None  # 模型卡校验保证 file_groups 非空
    return best


def missing_files(card: ModelCard, folder: Path) -> list[str]:
    group = select_file_group(card, folder)
    return [name for name in group if not (folder / name).is_file()]

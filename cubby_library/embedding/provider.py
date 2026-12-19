"""模型可用性检测、编码器装载与 vector_status 派生（docs/05 §4、docs/03 §2）。"""

from __future__ import annotations

import importlib.util
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from cubby_library.config import Config
from cubby_library.embedding.encoders import ImageEncoder, OnnxImageEncoder, OnnxTextEncoder, TextEncoder
from cubby_library.embedding.model_cards import (
    ModelCard,
    is_safe_model_name,
    missing_files,
    resolve_card,
)
from cubby_library.errors import CubbyError


@dataclass(frozen=True)
class ModelInfo:
    """单个模型的状态描述；health / doctor 共用。"""

    name: str
    available: bool
    reason: str
    hint: str

    def to_dict(self) -> dict[str, object]:
        return {"name": self.name, "available": self.available, "reason": self.reason, "hint": self.hint}


@dataclass(frozen=True)
class EncoderSet:
    """可注入的编码器集合（测试用假编码器；None 表示走真实 ONNX 模型）。"""

    text: TextEncoder | None = None
    image: ImageEncoder | None = None


def text_model_name(config: Config) -> str:
    return config.vector.text_model


def image_model_name(config: Config) -> str:
    return config.vector.image_model


def _configured_name(kind: str, config: Config) -> str:
    return text_model_name(config) if kind == "text" else image_model_name(config)


def missing_runtime_dependencies() -> list[str]:
    """检查向量编码所需的 Python 运行时依赖是否可导入。"""
    return [name for name in ("numpy", "onnxruntime", "tokenizers") if importlib.util.find_spec(name) is None]


def _pull_hint(kind: str) -> str:
    return f"cubby models pull {kind}（或 cubby models pull {kind} --from <本地目录>）"


def _base_info(kind: str, home: Path, config: Config) -> ModelInfo:
    name = _configured_name(kind, config)
    if config.vector.mode != "on":
        return ModelInfo(name, False, "向量模式已关闭（vector.mode=off）", "将 vector.mode 设为 on 后拉取模型")
    if not is_safe_model_name(name):
        return ModelInfo(name, False, "模型名称非法", "检查 config 中 vector.text_model / vector.image_model 配置")
    folder = home / "models" / name
    try:
        card = resolve_card(name, folder)
    except CubbyError as exc:
        return ModelInfo(name, False, exc.message, exc.hint or _pull_hint(kind))
    if card.modality != kind:
        return ModelInfo(
            name,
            False,
            f"模型卡声明的模态（{card.modality}）与当前配置（{kind}）不一致",
            "检查 config 中 vector.text_model / vector.image_model 或模型卡 model.json",
        )
    missing = missing_files(card, folder)
    if missing:
        return ModelInfo(name, False, f"模型文件缺失：{', '.join(missing)}", _pull_hint(kind))
    missing_deps = missing_runtime_dependencies()
    if missing_deps:
        return ModelInfo(
            name,
            False,
            f"向量运行时依赖缺失：{', '.join(missing_deps)}",
            "执行 pip install onnxruntime tokenizers numpy（可使用 PyPI 国内镜像）后重启服务",
        )
    return ModelInfo(name, True, "", "")


def inspect_models(home: Path, config: Config) -> dict[str, ModelInfo]:
    """只检查模式、模型卡、模型文件与运行时依赖（不加载 ONNX，供 doctor 快速自检）。"""
    return {"text": _base_info("text", home, config), "image": _base_info("image", home, config)}


def _build_text_encoder(card: ModelCard, folder: Path) -> TextEncoder:
    if card.arch != "bert-mean":
        raise CubbyError(
            "MODEL_UNAVAILABLE", f"文本模型不支持架构：{card.arch}", hint="model.json 的 arch 应为 bert-mean"
        )
    return OnnxTextEncoder(
        folder,
        model_name=card.name,
        max_tokens=card.max_tokens,
        pooling=card.pooling,
        query_prefix=card.query_prefix,
        passage_prefix=card.passage_prefix,
        hash_key=card.hash_key,
    )


def _build_image_encoder(card: ModelCard, folder: Path) -> ImageEncoder:
    if card.arch != "clip":
        raise CubbyError("MODEL_UNAVAILABLE", f"图像模型不支持架构：{card.arch}", hint="model.json 的 arch 应为 clip")
    return OnnxImageEncoder(
        folder,
        model_name=card.name,
        max_tokens=card.max_tokens,
        query_prefix=card.query_prefix,
        hash_key=card.hash_key,
    )


def _load_model_encoder(
    kind: str,
    name: str,
    folder: Path,
    builder: Callable[[ModelCard, Path], object],
) -> tuple[object | None, ModelInfo]:
    """按模型卡与架构族装载编码器；卡片/架构/加载错误统一转为不可用状态。"""
    try:
        card = resolve_card(name, folder)
        if card.modality != kind:
            raise CubbyError(
                "MODEL_UNAVAILABLE",
                f"模型卡声明的模态（{card.modality}）与当前配置（{kind}）不一致",
                hint="检查 config 中的模型名或模型卡 model.json",
            )
        return builder(card, folder), ModelInfo(name, True, "", "")
    except CubbyError as exc:
        return None, ModelInfo(name, False, f"模型加载失败：{exc.message}", exc.hint or _pull_hint(kind))
    except Exception as exc:
        return None, ModelInfo(name, False, f"模型加载失败：{exc}", _pull_hint(kind))


class EncoderProvider:
    """按需加载并缓存真实 ONNX 编码器，或在测试中返回注入的假编码器。"""

    def __init__(
        self,
        home: Path,
        config: Config,
        *,
        encoders: EncoderSet | None = None,
    ) -> None:
        self.home = home
        self.config = config
        self._injected = encoders or EncoderSet()
        self._text_encoder: TextEncoder | None = None
        self._image_encoder: ImageEncoder | None = None
        self._text_info: ModelInfo | None = None
        self._image_info: ModelInfo | None = None
        self._text_loaded = False
        self._image_loaded = False
        # worker 线程与请求线程会并发触发懒加载/重载，所有读写与装载都在锁内完成，避免半初始化状态。
        self._load_lock = threading.RLock()

    def _folder(self, kind: str) -> Path:
        name = _configured_name(kind, self.config)
        if not is_safe_model_name(name):
            return self.home / "models" / "__invalid_model_name__"
        return self.home / "models" / name

    def _load_injected(self, kind: str) -> bool:
        if self.config.vector.mode != "on":
            return False
        if kind == "text":
            text_injected = self._injected.text
            if text_injected is None:
                return False
            self._text_encoder = text_injected
            self._text_info = ModelInfo(text_model_name(self.config), True, "", "")
            self._text_loaded = True
            return True
        image_injected = self._injected.image
        if image_injected is None:
            return False
        self._image_encoder = image_injected
        self._image_info = ModelInfo(image_model_name(self.config), True, "", "")
        self._image_loaded = True
        return True

    def _load_text_model(self) -> tuple[TextEncoder | None, ModelInfo]:
        """装载文本编码器并返回 (编码器, 状态)；不修改实例状态，供持锁调用方提交。"""
        base = _base_info("text", self.home, self.config)
        if not base.available:
            return None, base
        encoder, info = _load_model_encoder("text", base.name, self._folder("text"), _build_text_encoder)
        return cast(TextEncoder | None, encoder), info

    def _load_image_model(self) -> tuple[ImageEncoder | None, ModelInfo]:
        """装载图像编码器并返回 (编码器, 状态)；不修改实例状态，供持锁调用方提交。"""
        base = _base_info("image", self.home, self.config)
        if not base.available:
            return None, base
        encoder, info = _load_model_encoder("image", base.name, self._folder("image"), _build_image_encoder)
        return cast(ImageEncoder | None, encoder), info

    def _ensure_text_locked(self) -> None:
        if self._load_injected("text"):
            return
        encoder, info = self._load_text_model()
        self._text_encoder = encoder
        self._text_info = info
        self._text_loaded = True

    def _ensure_image_locked(self) -> None:
        if self._load_injected("image"):
            return
        encoder, info = self._load_image_model()
        self._image_encoder = encoder
        self._image_info = info
        self._image_loaded = True

    def reload(self) -> None:
        """重新检测并加载非注入的模型（模型补齐或重算前调用）。"""
        with self._load_lock:
            if self._injected.text is None:
                self._text_loaded = False
                self._text_encoder = None
                self._text_info = None
            if self._injected.image is None:
                self._image_loaded = False
                self._image_encoder = None
                self._image_info = None

    def text_info(self) -> ModelInfo:
        with self._load_lock:
            if not self._text_loaded:
                self._ensure_text_locked()
            info = self._text_info
            assert info is not None
            return info

    def image_info(self) -> ModelInfo:
        with self._load_lock:
            if not self._image_loaded:
                self._ensure_image_locked()
            info = self._image_info
            assert info is not None
            return info

    def model_infos(self) -> dict[str, ModelInfo]:
        return {"text": self.text_info(), "image": self.image_info()}

    def text_available(self) -> bool:
        return self.text_info().available

    def image_available(self) -> bool:
        return self.image_info().available

    def text_encoder(self) -> TextEncoder | None:
        with self._load_lock:
            self.text_info()
            return self._text_encoder

    def image_encoder(self) -> ImageEncoder | None:
        with self._load_lock:
            self.image_info()
            return self._image_encoder


class VectorStates:
    """派生资产 vector_status 与检索降级 notes 的统一入口。"""

    def __init__(self, home: Path, config: Config, provider: EncoderProvider | None = None) -> None:
        self.home = home
        self.config = config
        self.provider = provider

    def text_available(self) -> bool:
        if self.provider is not None:
            return self.provider.text_available()
        return inspect_models(self.home, self.config)["text"].available

    def image_available(self) -> bool:
        if self.provider is not None:
            return self.provider.image_available()
        return inspect_models(self.home, self.config)["image"].available

    def status_for(
        self,
        media_type: str,
        *,
        has_text: bool = False,
        has_image: bool = False,
        text_failed: bool = False,
        image_failed: bool = False,
    ) -> dict[str, str]:
        if not self.text_available():
            text = "unavailable"
        elif has_text:
            text = "ready"
        elif text_failed:
            text = "failed"
        else:
            text = "pending"
        if media_type == "audio" or not self.image_available():
            image = "unavailable"
        elif has_image:
            image = "ready"
        elif image_failed:
            image = "failed"
        else:
            image = "pending"
        return {"text": text, "image": image}

    def search_notes(self) -> list[str]:
        notes: list[str] = []
        if not self.text_available():
            notes.append("vector: unavailable")
        if not self.image_available():
            notes.append("visual: unavailable")
        return notes

"""模型可用性检测、编码器装载与 vector_status 派生（docs/05 §4、docs/03 §2）。"""

from __future__ import annotations

import importlib.util
import threading
from dataclasses import dataclass
from pathlib import Path

from cubby_library.config import Config
from cubby_library.embedding.encoders import ImageEncoder, OnnxImageEncoder, OnnxTextEncoder, TextEncoder
from cubby_library.errors import CubbyError

TEXT_MODEL_FILES: tuple[str, ...] = ("model.onnx", "tokenizer.json")
IMAGE_MODEL_SINGLE: tuple[str, ...] = ("model_quantized.onnx",)
IMAGE_MODEL_SPLIT: tuple[str, ...] = ("vision_model.onnx", "text_model.onnx")
IMAGE_MODEL_EXTRA: tuple[str, ...] = ("tokenizer.json", "preprocessor_config.json")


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


def is_safe_model_name(name: str) -> bool:
    """模型名只允许单层目录名，避免配置指向 models 目录之外。"""
    if not name or name in (".", "..") or ".." in name:
        return False
    return "/" not in name and "\\" not in name and ":" not in name


def missing_files_in_folder(kind: str, folder: Path) -> list[str]:
    if kind == "text":
        return [name for name in TEXT_MODEL_FILES if not (folder / name).is_file()]
    if all((folder / name).is_file() for name in IMAGE_MODEL_SINGLE):
        return [name for name in IMAGE_MODEL_EXTRA if not (folder / name).is_file()]
    if all((folder / name).is_file() for name in IMAGE_MODEL_SPLIT):
        return [name for name in IMAGE_MODEL_EXTRA if not (folder / name).is_file()]
    return list(IMAGE_MODEL_SPLIT) + [name for name in IMAGE_MODEL_EXTRA if not (folder / name).is_file()]


def missing_text_files(home: Path, config: Config) -> list[str]:
    return missing_files_in_folder("text", home / "models" / text_model_name(config))


def missing_image_files(home: Path, config: Config) -> list[str]:
    return missing_files_in_folder("image", home / "models" / image_model_name(config))


def missing_runtime_dependencies() -> list[str]:
    """检查向量编码所需的 Python 运行时依赖是否可导入。"""
    return [name for name in ("numpy", "onnxruntime", "tokenizers") if importlib.util.find_spec(name) is None]


def _pull_hint(kind: str) -> str:
    return f"cubby models pull {kind}（或 cubby models pull {kind} --from <本地目录>）"


def _base_info(kind: str, home: Path, config: Config) -> ModelInfo:
    name = text_model_name(config) if kind == "text" else image_model_name(config)
    if config.vector.mode != "on":
        return ModelInfo(name, False, "向量模式已关闭（vector.mode=off）", "将 vector.mode 设为 on 后拉取模型")
    if not is_safe_model_name(name):
        return ModelInfo(name, False, "模型名称非法", "检查 config 中 vector.text_model / vector.image_model 配置")
    missing = missing_text_files(home, config) if kind == "text" else missing_image_files(home, config)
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
    """只检查模式、模型文件与运行时依赖（不加载 ONNX，供 doctor 快速自检）。"""
    return {"text": _base_info("text", home, config), "image": _base_info("image", home, config)}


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
        name = text_model_name(self.config) if kind == "text" else image_model_name(self.config)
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

    def _load_failure(self, kind: str, exc: CubbyError) -> ModelInfo:
        name = text_model_name(self.config) if kind == "text" else image_model_name(self.config)
        hint = exc.hint or _pull_hint(kind)
        return ModelInfo(name, False, f"模型加载失败：{exc.message}", hint)

    def _load_text_model(self) -> tuple[TextEncoder | None, ModelInfo]:
        """装载文本编码器并返回 (编码器, 状态)；不修改实例状态，供持锁调用方提交。"""
        base = _base_info("text", self.home, self.config)
        if not base.available:
            return None, base
        try:
            encoder = OnnxTextEncoder(self._folder("text"), model_name=base.name)
        except CubbyError as exc:
            return None, self._load_failure("text", exc)
        except Exception as exc:
            return None, ModelInfo(base.name, False, f"模型加载失败：{exc}", _pull_hint("text"))
        return encoder, ModelInfo(base.name, True, "", "")

    def _load_image_model(self) -> tuple[ImageEncoder | None, ModelInfo]:
        """装载图像编码器并返回 (编码器, 状态)；不修改实例状态，供持锁调用方提交。"""
        base = _base_info("image", self.home, self.config)
        if not base.available:
            return None, base
        try:
            encoder = OnnxImageEncoder(self._folder("image"), model_name=base.name)
        except CubbyError as exc:
            return None, self._load_failure("image", exc)
        except Exception as exc:
            return None, ModelInfo(base.name, False, f"模型加载失败：{exc}", _pull_hint("image"))
        return encoder, ModelInfo(base.name, True, "", "")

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

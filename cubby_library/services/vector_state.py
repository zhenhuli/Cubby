"""向量模型可用性与资产 vector_status 派生（阶段 3 仅输出 pending/unavailable 路标）。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from cubby_library.config import Config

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


def text_model_name(config: Config) -> str:
    return config.vector.text_model


def image_model_name(config: Config) -> str:
    return config.vector.image_model


def missing_text_files(home: Path, config: Config) -> list[str]:
    folder = home / "models" / text_model_name(config)
    return [name for name in TEXT_MODEL_FILES if not (folder / name).is_file()]


def missing_image_files(home: Path, config: Config) -> list[str]:
    folder = home / "models" / image_model_name(config)
    if all((folder / name).is_file() for name in IMAGE_MODEL_SINGLE):
        found = True
    else:
        found = all((folder / name).is_file() for name in IMAGE_MODEL_SPLIT)
    if found:
        return [name for name in IMAGE_MODEL_EXTRA if not (folder / name).is_file()]
    return list(IMAGE_MODEL_SPLIT) + [name for name in IMAGE_MODEL_EXTRA if not (folder / name).is_file()]


def _model_info(kind: str, home: Path, config: Config) -> ModelInfo:
    name = text_model_name(config) if kind == "text" else image_model_name(config)
    hint = f"cubby models pull {kind}（或 cubby models pull {kind} --from <本地目录>）"
    if config.vector.mode != "on":
        return ModelInfo(name, False, "向量模式已关闭（vector.mode=off）", "将 vector.mode 设为 on 后拉取模型")
    missing = missing_text_files(home, config) if kind == "text" else missing_image_files(home, config)
    if missing:
        return ModelInfo(name, False, f"模型文件缺失：{', '.join(missing)}", hint)
    # 阶段 3 仅落地向量状态路标；编码器在阶段 4 接入。
    return ModelInfo(name, False, "向量编码器尚未启用（阶段 4 接入）", hint)


def inspect_models(home: Path, config: Config) -> dict[str, ModelInfo]:
    return {"text": _model_info("text", home, config), "image": _model_info("image", home, config)}


class VectorStates:
    """派生资产 vector_status 与检索降级 notes 的唯一入口。"""

    def __init__(self, home: Path, config: Config) -> None:
        self.home = home
        self.config = config

    def text_available(self) -> bool:
        return False

    def image_available(self) -> bool:
        return False

    def status_for(
        self,
        media_type: str,
        *,
        has_text: bool = False,
        has_image: bool = False,
    ) -> dict[str, str]:
        text = ("ready" if has_text else "pending") if self.text_available() else "unavailable"
        if media_type == "audio":
            image = "unavailable"
        elif self.image_available():
            image = "ready" if has_image else "pending"
        else:
            image = "unavailable"
        return {"text": text, "image": image}

    def search_notes(self) -> list[str]:
        notes: list[str] = []
        if not self.text_available():
            notes.append("vector: unavailable")
        if not self.image_available():
            notes.append("visual: unavailable")
        return notes

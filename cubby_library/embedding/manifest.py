"""模型清单、完整性校验与 cubby models pull 拉取实现（docs/05 §4、docs/04 CLI）。"""

from __future__ import annotations

import importlib
import json
import os
import shutil
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from cubby_library.config import Config
from cubby_library.embedding.provider import (
    IMAGE_MODEL_EXTRA,
    IMAGE_MODEL_SINGLE,
    IMAGE_MODEL_SPLIT,
    TEXT_MODEL_FILES,
    image_model_name,
    is_safe_model_name,
    missing_files_in_folder,
    text_model_name,
)
from cubby_library.errors import CubbyError

DOWNLOAD_ATTEMPTS_PER_SOURCE = 2
DOWNLOAD_TIMEOUT_SECONDS = 120
DOWNLOAD_RETRY_DELAY_SECONDS = 0.5


@dataclass(frozen=True)
class ModelFileSpec:
    remote_path: str
    filename: str


@dataclass(frozen=True)
class ModelSource:
    name: str
    base_url: str


@dataclass(frozen=True)
class ModelSpec:
    kind: str
    files: tuple[ModelFileSpec, ...]
    sources: tuple[ModelSource, ...]


def _hf_sources(repo: str) -> tuple[ModelSource, ...]:
    return (
        ModelSource("huggingface", f"https://huggingface.co/{repo}/resolve/main"),
        ModelSource("hf-mirror", f"https://hf-mirror.com/{repo}/resolve/main"),
    )


MODEL_SPECS: dict[str, ModelSpec] = {
    "text": ModelSpec(
        kind="text",
        files=(
            ModelFileSpec("onnx/model.onnx", "model.onnx"),
            ModelFileSpec("tokenizer.json", "tokenizer.json"),
        ),
        sources=_hf_sources("Xenova/bge-small-zh-v1.5"),
    ),
    "image": ModelSpec(
        kind="image",
        files=(
            ModelFileSpec("onnx/model_quantized.onnx", "model_quantized.onnx"),
            ModelFileSpec("tokenizer.json", "tokenizer.json"),
            ModelFileSpec("preprocessor_config.json", "preprocessor_config.json"),
        ),
        sources=_hf_sources("Xenova/chinese-clip-vit-base-patch16"),
    ),
}


def _model_name(kind: str, config: Config) -> str:
    name = text_model_name(config) if kind == "text" else image_model_name(config)
    if not is_safe_model_name(name):
        raise CubbyError(
            "INVALID_ARGUMENT",
            f"模型名称非法：{name}",
            hint="检查 config 中 vector.text_model / vector.image_model 配置",
        )
    return name


def _onnx_files_for(kind: str, folder: Path) -> list[str]:
    if kind == "text":
        return ["model.onnx"]
    if (folder / "model_quantized.onnx").is_file():
        return ["model_quantized.onnx"]
    return ["vision_model.onnx", "text_model.onnx"]


def _required_files_for(kind: str, folder: Path) -> list[str]:
    if kind == "text":
        return list(TEXT_MODEL_FILES)
    if (folder / "model_quantized.onnx").is_file():
        return list(IMAGE_MODEL_SINGLE) + list(IMAGE_MODEL_EXTRA)
    return list(IMAGE_MODEL_SPLIT) + list(IMAGE_MODEL_EXTRA)


def _read_varint(data: bytes, position: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while position < len(data) and shift <= 63:
        byte = data[position]
        position += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, position
        shift += 7
    raise ValueError("varint 截断")


def _read_proto_field(data: bytes, position: int) -> tuple[int, int, int | None, int]:
    """解析一个 protobuf 顶层字段，返回 (field, wire, 数值/长度, 下一位置)。"""
    tag, position = _read_varint(data, position)
    field, wire = tag >> 3, tag & 7
    if field == 0:
        raise ValueError("非法字段号")
    if wire == 0:
        value, next_position = _read_varint(data, position)
        return field, wire, value, next_position
    if wire == 1:
        return field, wire, None, position + 8
    if wire == 2:
        length, data_start = _read_varint(data, position)
        end = data_start + length
        if end > len(data):
            raise ValueError("长度越界")
        return field, wire, length, end
    if wire == 5:
        return field, wire, None, position + 4
    raise ValueError("不支持的 wire type")


def _onnx_invalid(path: Path) -> CubbyError:
    return CubbyError(
        "MODEL_UNAVAILABLE",
        f"ONNX 模型文件非法：{path.name}",
        hint="模型文件可能损坏，请重新拉取或更换 --from 来源",
    )


def _structural_onnx_check(path: Path) -> None:
    """无 onnxruntime 时的兜底结构校验：顶层必须是含 ir_version 与 graph 的 protobuf。"""
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise _onnx_invalid(path) from exc
    position = 0
    ir_version: int | None = None
    has_graph = False
    try:
        while position < len(data):
            field, wire, value, position = _read_proto_field(data, position)
            if field == 1 and wire == 0 and value is not None:
                ir_version = value
            if field == 7 and wire == 2:
                has_graph = bool(value)
    except ValueError as exc:
        raise _onnx_invalid(path) from exc
    if ir_version is None or ir_version < 1 or not has_graph:
        raise _onnx_invalid(path)


def _load_onnx_session(path: Path) -> object | None:
    """优先真实加载 ONNX；缺少 onnxruntime 时退化到结构校验。"""
    try:
        runtime = importlib.import_module("onnxruntime")
    except ImportError:
        _structural_onnx_check(path)
        return None
    try:
        session: object = runtime.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    except Exception as exc:
        raise CubbyError(
            "MODEL_UNAVAILABLE",
            f"ONNX 模型无法加载：{path.name}",
            hint="模型文件可能损坏，请重新拉取或更换 --from 来源",
        ) from exc
    return session


def _validate_json_object(path: Path, label: str) -> None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CubbyError("MODEL_UNAVAILABLE", f"{label} 无法读取或不是合法 JSON") from exc
    if not isinstance(raw, dict):
        raise CubbyError("MODEL_UNAVAILABLE", f"{label} 顶层必须是对象")


def validate_model_folder(kind: str, folder: Path) -> None:
    """校验必需文件、JSON 配置与 ONNX 可加载性；失败抛 MODEL_UNAVAILABLE。"""
    missing = missing_files_in_folder(kind, folder)
    if missing:
        raise CubbyError(
            "MODEL_UNAVAILABLE",
            f"模型文件不完整，缺少：{', '.join(missing)}",
            hint="检查模型目录或 --from 路径是否齐备",
        )
    _validate_json_object(folder / "tokenizer.json", "tokenizer.json")
    if kind == "image":
        _validate_json_object(folder / "preprocessor_config.json", "preprocessor_config.json")
    for name in _onnx_files_for(kind, folder):
        _load_onnx_session(folder / name)


def _download_file(url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "Cubby-Model-Puller/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response, target.open("wb") as handle:
            shutil.copyfileobj(response, handle)
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        target.unlink(missing_ok=True)
        raise RuntimeError(f"{type(exc).__name__}: {exc}") from exc
    if target.stat().st_size == 0:
        target.unlink(missing_ok=True)
        raise RuntimeError("下载文件为空")


def _download_with_retry(url: str, target: Path) -> None:
    last_error: Exception | None = None
    for attempt in range(DOWNLOAD_ATTEMPTS_PER_SOURCE):
        try:
            _download_file(url, target)
            return
        except RuntimeError as exc:
            last_error = exc
            if attempt + 1 < DOWNLOAD_ATTEMPTS_PER_SOURCE:
                time.sleep(DOWNLOAD_RETRY_DELAY_SECONDS)
    raise RuntimeError(str(last_error))


def _install_directory(temp: Path, destination: Path) -> None:
    backup: Path | None = None
    if destination.exists():
        backup = destination.with_name(f".{destination.name}.bak-{os.getpid()}-{temp.name}")
        try:
            os.replace(destination, backup)
        except OSError as exc:
            raise CubbyError("STORAGE_ERROR", "替换旧模型目录失败", hint="检查 models 目录权限后重试") from exc
    try:
        os.replace(temp, destination)
    except OSError as exc:
        if backup is not None and backup.exists() and not destination.exists():
            os.replace(backup, destination)
        raise CubbyError("STORAGE_ERROR", "写入模型目录失败", hint="检查 models 目录权限后重试") from exc
    if backup is not None:
        shutil.rmtree(backup, ignore_errors=True)


def _copy_from_local(kind: str, source: Path, temp: Path) -> None:
    for name in _required_files_for(kind, source):
        shutil.copy2(source / name, temp / name)


def _resolve_local_source(kind: str, from_dir: Path, model_name: str, single: bool) -> Path:
    nested = from_dir / model_name
    if nested.is_dir():
        return nested
    if single:
        return from_dir
    raise CubbyError(
        "INVALID_ARGUMENT",
        f"本地模型目录缺少子目录：{model_name}",
        hint="拉取 all 时 --from 应指向包含各模型子目录的父目录，或指定 text/image 单个目标",
    )


def _existing_is_valid(kind: str, destination: Path) -> bool:
    if not destination.is_dir():
        return False
    try:
        validate_model_folder(kind, destination)
    except CubbyError:
        return False
    return True


def _result(kind: str, name: str, action: str, source: str, destination: Path) -> dict[str, object]:
    return {"kind": kind, "name": name, "action": action, "source": source, "path": str(destination)}


def _pull_from_local(
    kind: str,
    model_name: str,
    destination: Path,
    models_root: Path,
    source_dir: Path,
) -> dict[str, object]:
    missing = missing_files_in_folder(kind, source_dir)
    if missing:
        raise CubbyError(
            "MODEL_UNAVAILABLE",
            f"本地目录模型不完整，缺少：{', '.join(missing)}",
            hint="检查 --from 路径是否包含齐备的模型文件",
        )
    temp = Path(tempfile.mkdtemp(prefix=f".pull-{kind}-", dir=models_root))
    try:
        _copy_from_local(kind, source_dir, temp)
        validate_model_folder(kind, temp)
        _install_directory(temp, destination)
    finally:
        shutil.rmtree(temp, ignore_errors=True)
    return _result(kind, model_name, "pulled", f"local:{source_dir}", destination)


def _pull_from_remote(kind: str, model_name: str, destination: Path, models_root: Path) -> dict[str, object]:
    spec = MODEL_SPECS[kind]
    failures: list[dict[str, str]] = []
    for source in spec.sources:
        temp = Path(tempfile.mkdtemp(prefix=f".pull-{kind}-", dir=models_root))
        try:
            for file_spec in spec.files:
                _download_with_retry(f"{source.base_url}/{file_spec.remote_path}", temp / file_spec.filename)
            validate_model_folder(kind, temp)
            _install_directory(temp, destination)
        except (RuntimeError, CubbyError, OSError) as exc:
            failures.append({"source": source.name, "reason": str(exc)})
            continue
        finally:
            shutil.rmtree(temp, ignore_errors=True)
        return _result(kind, model_name, "pulled", source.name, destination)
    raise CubbyError(
        "MODEL_UNAVAILABLE",
        f"模型下载失败：{model_name}",
        hint="检查网络/代理，或改用 cubby models pull <text|image|all> --from <本地目录>",
        details={"sources": failures},
    )


def _pull_one(
    home: Path,
    config: Config,
    kind: str,
    *,
    from_dir: Path | None,
    single: bool,
) -> dict[str, object]:
    model_name = _model_name(kind, config)
    models_root = home / "models"
    models_root.mkdir(parents=True, exist_ok=True)
    destination = models_root / model_name
    if from_dir is None and _existing_is_valid(kind, destination):
        return _result(kind, model_name, "skipped", "existing", destination)
    if from_dir is not None:
        source_dir = _resolve_local_source(kind, from_dir, model_name, single)
        return _pull_from_local(kind, model_name, destination, models_root, source_dir)
    return _pull_from_remote(kind, model_name, destination, models_root)


def pull_models(
    home: Path,
    config: Config,
    *,
    target: str = "all",
    from_dir: Path | None = None,
) -> dict[str, object]:
    """拉取一个或全部模型，返回每个模型的处理结果。"""
    if target not in ("text", "image", "all"):
        raise CubbyError("INVALID_ARGUMENT", "模型目标只能是 text、image 或 all")
    if from_dir is not None and not from_dir.is_dir():
        raise CubbyError("INVALID_ARGUMENT", f"本地模型目录不存在：{from_dir}")
    kinds = ["text", "image"] if target == "all" else [target]
    results: dict[str, dict[str, object]] = {}
    for kind in kinds:
        results[kind] = _pull_one(home, config, kind, from_dir=from_dir, single=target != "all")
    return {"ok": True, "models": results}

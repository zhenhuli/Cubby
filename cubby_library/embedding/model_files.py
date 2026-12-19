"""模型文件校验：必需文件、JSON 配置与 ONNX 可加载性（docs/05 §4）。"""

from __future__ import annotations

import importlib
import json
from pathlib import Path

from cubby_library.embedding.model_cards import ModelCard, missing_files, select_file_group
from cubby_library.errors import CubbyError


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


def validate_model_folder(card: ModelCard, folder: Path) -> None:
    """按模型卡校验必需文件、JSON 配置与 ONNX 可加载性；失败抛 MODEL_UNAVAILABLE。"""
    missing = missing_files(card, folder)
    if missing:
        raise CubbyError(
            "MODEL_UNAVAILABLE",
            f"模型文件不完整，缺少：{', '.join(missing)}",
            hint="检查模型目录或 --from 路径是否齐备",
        )
    group = select_file_group(card, folder)
    for name in group:
        if name.endswith(".json"):
            _validate_json_object(folder / name, name)
    for name in group:
        if name.endswith(".onnx"):
            _load_onnx_session(folder / name)

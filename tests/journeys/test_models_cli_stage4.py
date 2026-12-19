"""阶段 4 旅程测试：cubby models pull --from 离线拉取、跳过与失败提示。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from cubby_library.embedding import model_files
from cubby_library.interfaces.cli import main
from tests.helpers import make_home

MINIMAL_ONNX = b"\x08\x07\x12\x04test\x3a\x02\x0a\x00"


def _write_source(folder: Path, kind: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if kind == "text":
        (folder / "model.onnx").write_bytes(MINIMAL_ONNX)
        (folder / "tokenizer.json").write_text("{}", encoding="utf-8")
        return
    (folder / "model_quantized.onnx").write_bytes(MINIMAL_ONNX)
    (folder / "tokenizer.json").write_text("{}", encoding="utf-8")
    (folder / "preprocessor_config.json").write_text("{}", encoding="utf-8")


def test_models_pull_from_local_and_skip(tmp_path: Path, capsys: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(model_files, "_load_onnx_session", lambda path: None)
    home = make_home(tmp_path)
    config = json.loads((home / "config" / "cubby.json").read_text(encoding="utf-8"))
    text_model = config.get("vector", {}).get("text_model", "bge-small-zh-v1.5")
    image_model = config.get("vector", {}).get("image_model", "chinese-clip-vit-b16")
    source = tmp_path / "models_source"
    _write_source(source / text_model, "text")
    _write_source(source / image_model, "image")

    code = main(["models", "pull", "all", "--from", str(source), "--home", str(home)])
    captured = capsys.readouterr()
    assert code == 0 and captured.err == ""
    assert "文本模型已拉取" in captured.out and "图像模型已拉取" in captured.out
    assert (home / "models" / text_model / "model.onnx").is_file()
    assert (home / "models" / image_model / "model_quantized.onnx").is_file()
    leftovers = [path.name for path in (home / "models").iterdir() if path.name.startswith(".pull-")]
    assert leftovers == []

    code = main(["models", "pull", "all", "--home", str(home)])
    captured = capsys.readouterr()
    assert code == 0 and captured.err == ""
    assert captured.out.count("跳过") == 2
    assert "已拉取" not in captured.out


def test_models_pull_single_direct_folder_and_errors(tmp_path: Path, capsys: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(model_files, "_load_onnx_session", lambda path: None)
    home = make_home(tmp_path)
    config = json.loads((home / "config" / "cubby.json").read_text(encoding="utf-8"))
    image_model = config.get("vector", {}).get("image_model", "chinese-clip-vit-b16")
    text_model = config.get("vector", {}).get("text_model", "bge-small-zh-v1.5")
    direct = tmp_path / "direct_image"
    _write_source(direct, "image")
    code = main(["models", "pull", "image", "--from", str(direct), "--home", str(home)])
    captured = capsys.readouterr()
    assert code == 0 and "图像模型已拉取" in captured.out
    assert (home / "models" / image_model / "model_quantized.onnx").is_file()
    assert not (home / "models" / text_model).exists()

    code = main(["models", "pull", "text", "--from", str(tmp_path / "missing"), "--home", str(home)])
    captured = capsys.readouterr()
    assert code == 1 and "错误：" in captured.err

    incomplete_parent = tmp_path / "incomplete"
    _write_source(incomplete_parent / text_model, "text")
    code = main(["models", "pull", "all", "--from", str(incomplete_parent), "--home", str(home)])
    captured = capsys.readouterr()
    assert code == 1 and "错误：" in captured.err

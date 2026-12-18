"""`cubby doctor` 自检：Python/依赖/目录可写/端口/模型可用性（docs/04 §3、docs/08 §2.1）。"""

from __future__ import annotations

import importlib.util
import json
import socket
import sys
from typing import Any

from cubby_library.config import Config, load_config
from cubby_library.embedding.provider import inspect_models, missing_runtime_dependencies
from cubby_library.errors import CubbyError
from cubby_library.runtime import ensure_home, resolve_home


def _check(name: str, status: str, detail: str) -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _writable_check(home: Any) -> dict[str, str]:
    targets = [("data", home / "data"), ("config", home / "config")]
    failed: list[str] = []
    for label, folder in targets:
        probe = folder / ".cubby-doctor.tmp"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as exc:
            failed.append(f"{label}: {exc.strerror or exc}")
    if failed:
        return _check("数据目录可写性", "FAIL", "；".join(failed))
    return _check("数据目录可写性", "PASS", f"{home} 下 data/、config/ 均可写")


def _port_free(host: str, port: int) -> tuple[bool, str]:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.bind((host, port))
        return True, ""
    except OSError as exc:
        return False, str(exc)
    finally:
        sock.close()


def _ports_check(config: Config | None) -> dict[str, str]:
    if config is None:
        return _check("端口可用性", "FAIL", "配置加载失败，无法检查端口")
    problems: list[str] = []
    for label, port in (("主服务端口", config.server.port), ("文件通道端口", config.server.file_port)):
        ok, detail = _port_free(config.server.host, port)
        if not ok:
            problems.append(f"{label} {config.server.host}:{port} 不可用（{detail}）")
    if problems:
        return _check("端口可用性", "FAIL", "；".join(problems) + "；修改 config/cubby.json 或 --port/--file-port")
    return _check(
        "端口可用性",
        "PASS",
        f"{config.server.host}:{config.server.port} 与 {config.server.host}:{config.server.file_port} 可用",
    )


def _models_check(home: Any, config: Config | None) -> list[dict[str, str]]:
    if config is None:
        return [_check("模型文件", "WARN", "配置加载失败，跳过模型检查")]
    if config.vector.mode != "on":
        return [_check("模型文件", "WARN", "向量模式已关闭（vector.mode=off）")]
    checks: list[dict[str, str]] = []
    infos = inspect_models(home, config)
    entries = (
        ("文本模型", "text", config.vector.text_model, infos["text"]),
        ("图像模型", "image", config.vector.image_model, infos["image"]),
    )
    for label, _kind, folder, info in entries:
        if info.available:
            checks.append(_check(label, "PASS", f"{folder} 文件齐备"))
        else:
            detail = f"{folder}：{info.reason}；{info.hint}"
            checks.append(_check(label, "WARN", detail))
    return checks


def _collect_checks(home: Any) -> list[dict[str, str]]:
    checks = [
        _check(
            "Python 版本",
            "PASS" if sys.version_info >= (3, 11) else "FAIL",
            f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        )
    ]
    required = ("jsonschema", "starlette", "uvicorn", "PIL", "numpy")
    missing = [name for name in required if importlib.util.find_spec(name) is None]
    checks.append(
        _check(
            "核心依赖",
            "PASS" if not missing else "FAIL",
            "jsonschema/starlette/uvicorn/Pillow/numpy 可导入" if not missing else f"缺少：{', '.join(missing)}",
        )
    )
    vector_missing = missing_runtime_dependencies()
    checks.append(
        _check(
            "向量运行时",
            "PASS" if not vector_missing else "WARN",
            "numpy/onnxruntime/tokenizers 可导入"
            if not vector_missing
            else f"缺少 {', '.join(vector_missing)}；语义检索不可用，执行 pip install onnxruntime tokenizers 后重启",
        )
    )
    try:
        ensure_home(home)
    except CubbyError as exc:
        checks.append(_check("数据目录可写性", "FAIL", exc.message))
    else:
        checks.append(_writable_check(home))
    config: Config | None = None
    try:
        config = load_config(home)
    except CubbyError as exc:
        checks.append(_check("配置加载", "FAIL", f"{exc.message}（{exc.hint}）"))
    else:
        checks.append(_check("配置加载", "PASS", "config/cubby.json 与环境变量合法"))
    checks.append(_ports_check(config))
    checks.extend(_models_check(home, config))
    return checks


def run_doctor(args: Any) -> int:
    home = resolve_home(getattr(args, "home", None))
    checks = _collect_checks(home)
    ok = all(check["status"] != "FAIL" for check in checks)
    if getattr(args, "json", False):
        print(json.dumps({"ok": ok, "checks": checks}, ensure_ascii=False, indent=2), flush=True)
    else:
        for check in checks:
            print(f"[{check['status']}] {check['name']}：{check['detail']}", flush=True)
    return 0 if ok else 1

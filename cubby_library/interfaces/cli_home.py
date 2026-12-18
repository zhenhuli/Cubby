"""`cubby home set/show` 子命令实现（docs/04 §3、docs/08 §1.1）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from cubby_library import runtime
from cubby_library.runtime import RUNTIME_DIRS


def run_home_set(args: Any) -> int:
    environment = runtime.current_environment()
    home = runtime.set_saved_home(args.path)
    pointer = runtime.pointer_path()
    print(f"已保存 Cubby 数据目录（环境：{environment}）：{home}", flush=True)
    print(f"配置文件：{pointer}", flush=True)
    print(f"数据子目录：{', '.join(RUNTIME_DIRS)}（均已创建并校验可写）", flush=True)
    return 0


def _show_payload(home: Path, source: str, pointer: Path, environment: str) -> dict[str, Any]:
    return {
        "configured": True,
        "environment": environment,
        "home": str(home),
        "source": source,
        "pointer": str(pointer),
        "pointer_exists": pointer.is_file(),
    }


def _print_unconfigured(pointer: Path, as_json: bool, environment: str) -> int:
    message = f"尚未设置 Cubby 数据目录（当前环境：{environment}）"
    hint = "请先询问用户要把 Cubby 数据保存在哪个目录（不要默认放 C 盘），然后执行：cubby home set <目录>"
    payload = {
        "configured": False,
        "environment": environment,
        "pointer": str(pointer),
        "pointer_exists": pointer.is_file(),
        "message": message,
        "hint": hint,
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    else:
        print(f"{message}（配置文件：{pointer}）", flush=True)
        print(hint, flush=True)
    return 1


def run_home_show(args: Any) -> int:
    environment = runtime.current_environment()
    pointer = runtime.pointer_path()
    explicit = getattr(args, "home", None)
    as_json = bool(getattr(args, "json", False))
    if explicit is not None and str(explicit).strip():
        home = Path(explicit).expanduser().resolve()
        source = "--home"
    else:
        saved = runtime.load_saved_home(pointer)
        if saved is None:
            return _print_unconfigured(pointer, as_json, environment)
        home = runtime.resolve_home(pointer=pointer)
        source = "saved"
    payload = _show_payload(home, source, pointer, environment)
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    else:
        label = "命令行 --home" if source == "--home" else f"已保存（{pointer}）"
        print(f"当前数据目录：{home}（环境：{environment}，来源：{label}）", flush=True)
        print(f"配置文件：{pointer}", flush=True)
    return 0

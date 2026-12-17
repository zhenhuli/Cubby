"""运行根目录解析与初始化（CUBBY_HOME，见 docs/08 §1.1）。"""

from __future__ import annotations

import os
from pathlib import Path

RUNTIME_DIRS = ("data", "config", "logs", "models")


def default_home() -> Path:
    """默认运行根：程序/安装包同级目录（源码树即仓库根）。"""
    return Path(__file__).resolve().parent.parent


def resolve_home(explicit: str | Path | None = None) -> Path:
    """优先级：显式参数 > CUBBY_HOME > 程序同级目录。"""
    if explicit is not None and str(explicit).strip():
        return Path(explicit).expanduser().resolve()
    env_value = os.environ.get("CUBBY_HOME", "").strip()
    if env_value:
        return Path(env_value).expanduser().resolve()
    return default_home()


def ensure_home(home: Path) -> None:
    """创建运行根下固定目录，已存在则跳过。"""
    home.mkdir(parents=True, exist_ok=True)
    for name in RUNTIME_DIRS:
        (home / name).mkdir(parents=True, exist_ok=True)

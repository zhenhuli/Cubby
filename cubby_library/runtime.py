"""数据目录解析、环境区分与初始化（CUBBY_ENV=prod|dev，见 docs/08 §1.1）。"""

from __future__ import annotations

import contextlib
import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path

from cubby_library.errors import CubbyError

RUNTIME_DIRS = ("data", "config", "logs", "models")
ENVIRONMENTS = ("prod", "dev")
DEFAULT_ENVIRONMENT = "prod"
_ENVIRONMENT_ENV_VAR = "CUBBY_ENV"
_POINTER_FILENAMES = {"prod": "home.json", "dev": "home-dev.json"}


def current_environment(env: Mapping[str, str] | None = None) -> str:
    """解析当前环境：仅接受 prod/dev，未设置或空值默认 prod。"""
    effective_env = os.environ if env is None else env
    raw = effective_env.get(_ENVIRONMENT_ENV_VAR)
    if raw is None or not str(raw).strip():
        return DEFAULT_ENVIRONMENT
    value = str(raw).strip().lower()
    if value not in ENVIRONMENTS:
        raise CubbyError(
            "CONFIG_ERROR",
            f"无效的 {_ENVIRONMENT_ENV_VAR}：{raw}",
            hint=f"{_ENVIRONMENT_ENV_VAR} 只能设置为 prod 或 dev",
        )
    return value


def pointer_path(platform: str | None = None, env: Mapping[str, str] | None = None) -> Path:
    """返回当前环境保存数据目录指针的配置文件路径（正式与开发使用不同文件）。"""
    effective_platform = platform or sys.platform
    effective_env = os.environ if env is None else env
    filename = _POINTER_FILENAMES[current_environment(effective_env)]
    if effective_platform == "win32":
        raw_base = effective_env.get("APPDATA", "").strip()
        base = Path(raw_base).expanduser() if raw_base else Path.home() / "AppData" / "Roaming"
        return base / "Cubby" / filename
    if effective_platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Cubby" / filename
    raw_base = effective_env.get("XDG_CONFIG_HOME", "").strip()
    base = Path(raw_base).expanduser() if raw_base else Path.home() / ".config"
    return base / "cubby" / filename


def _corrupt_pointer(file: Path, reason: str) -> CubbyError:
    return CubbyError(
        "CONFIG_ERROR",
        f"数据目录配置文件损坏：{file}（{reason}）",
        hint="修复或删除该文件后重新执行：cubby home set <目录>",
    )


def load_saved_home(pointer: Path | None = None) -> Path | None:
    """读取已保存的数据目录；文件不存在返回 None，损坏或无法读取抛 CONFIG_ERROR。"""
    file = pointer if pointer is not None else pointer_path()
    if not file.exists():
        return None
    try:
        raw = file.read_text(encoding="utf-8")
    except OSError as exc:
        raise CubbyError(
            "CONFIG_ERROR",
            f"无法读取数据目录配置文件：{file}",
            hint=f"请检查文件权限后重新执行：cubby home set <目录>（{exc.strerror or exc}）",
        ) from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise _corrupt_pointer(file, "不是合法 JSON") from exc
    raw_path = data.get("path") if isinstance(data, dict) else None
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise _corrupt_pointer(file, "缺少有效的 path 字段")
    return Path(raw_path).expanduser().resolve(strict=False)


def ensure_home(home: Path) -> None:
    """创建数据目录下固定子目录，已存在则跳过。"""
    try:
        home.mkdir(parents=True, exist_ok=True)
        for name in RUNTIME_DIRS:
            (home / name).mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise CubbyError(
            "CONFIG_ERROR",
            f"无法创建数据目录：{home}",
            hint=f"请检查路径与写入权限（{exc.strerror or exc}）",
        ) from exc


def _probe_directory(folder: Path) -> None:
    probe = folder / f".cubby-write-test-{os.getpid()}.tmp"
    try:
        probe.write_text("ok", encoding="utf-8")
    finally:
        with contextlib.suppress(OSError):
            probe.unlink()


def _verify_writable(home: Path) -> None:
    folders = [home, *(home / name for name in RUNTIME_DIRS if (home / name).exists())]
    for folder in folders:
        try:
            _probe_directory(folder)
        except OSError as exc:
            reason = exc.strerror or str(exc)
            raise CubbyError(
                "CONFIG_ERROR",
                f"数据目录不可写：{folder}",
                hint=f"请选择有写入权限的目录后重新执行：cubby home set <目录>（{reason}）",
            ) from exc


def _atomic_write_pointer(file: Path, payload: str) -> None:
    temp = file.with_name(f".{file.name}.{os.getpid()}.tmp")
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        temp.write_text(payload, encoding="utf-8")
        os.replace(temp, file)
    except OSError as exc:
        with contextlib.suppress(OSError):
            temp.unlink()
        raise CubbyError(
            "CONFIG_ERROR",
            f"无法保存数据目录配置：{file}",
            hint=f"请检查配置目录写入权限：{file.parent}",
        ) from exc


def set_saved_home(target: str | Path, pointer: Path | None = None) -> Path:
    """校验/创建数据目录并原子保存其绝对路径；返回绝对路径。"""
    text = str(target).strip()
    if not text:
        raise CubbyError("INVALID_ARGUMENT", "数据目录不能为空", hint="用法：cubby home set <目录>")
    home = Path(text).expanduser().resolve()
    if home.exists() and not home.is_dir():
        raise CubbyError("CONFIG_ERROR", f"数据目录路径不是文件夹：{home}", hint="请指定一个目录")
    file = pointer if pointer is not None else pointer_path()
    ensure_home(home)
    _verify_writable(home)
    payload = json.dumps({"path": str(home)}, ensure_ascii=False, indent=2) + "\n"
    _atomic_write_pointer(file, payload)
    return home


def resolve_home(explicit: str | Path | None = None, *, pointer: Path | None = None) -> Path:
    """优先级：显式 --home > cubby home set 保存目录；均未设置时报错，不设隐式默认。"""
    if explicit is not None and str(explicit).strip():
        return Path(explicit).expanduser().resolve()
    file = pointer if pointer is not None else pointer_path()
    environment = current_environment()
    saved = load_saved_home(file)
    if saved is None:
        raise CubbyError(
            "CONFIG_ERROR",
            f"尚未设置 Cubby 数据目录（当前环境：{environment}）",
            hint=(
                "请先询问用户要把 Cubby 数据保存在哪个目录（不要默认放 C 盘），"
                "然后执行：cubby home set <目录>；单次临时使用可加 --home <目录>"
            ),
        )
    if not saved.exists():
        raise CubbyError(
            "CONFIG_ERROR",
            f"已保存的数据目录不存在：{saved}",
            hint=f"请重新执行 cubby home set <目录> 指定数据目录（配置文件：{file}）",
        )
    if not saved.is_dir():
        raise CubbyError(
            "CONFIG_ERROR",
            f"已保存的数据目录不是文件夹：{saved}",
            hint=f"请重新执行 cubby home set <目录> 指定数据目录（配置文件：{file}）",
        )
    _verify_writable(saved)
    return saved

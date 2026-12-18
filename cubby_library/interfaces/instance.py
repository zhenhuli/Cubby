"""运行实例记录（data/instance.json）与健康探测：供 CLI 启停、状态查询与单实例判断共用。"""

from __future__ import annotations

import json
import os
import urllib.request
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

INSTANCE_FILENAME = "instance.json"


@dataclass(frozen=True)
class InstanceRecord:
    """一次运行中服务进程的落盘信息（pid 与监听配置）。"""

    pid: int
    host: str
    port: int
    file_port: int
    mode: str
    started_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "pid": self.pid,
            "host": self.host,
            "port": self.port,
            "file_port": self.file_port,
            "mode": self.mode,
            "started_at": self.started_at,
        }


def instance_path(home: Path) -> Path:
    return home / "data" / INSTANCE_FILENAME


def write_instance(home: Path, record: InstanceRecord) -> None:
    """原子写入实例记录。"""
    path = instance_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp")
    tmp.write_text(json.dumps(record.to_dict(), ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def read_instance(home: Path) -> InstanceRecord | None:
    """读取实例记录；文件缺失、损坏或字段非法时返回 None。"""
    path = instance_path(home)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    try:
        return InstanceRecord(
            pid=int(raw["pid"]),
            host=str(raw["host"]),
            port=int(raw["port"]),
            file_port=int(raw["file_port"]),
            mode=str(raw["mode"]),
            started_at=str(raw["started_at"]),
        )
    except (KeyError, TypeError, ValueError):
        return None


def clear_instance(home: Path, *, pid: int | None = None) -> None:
    """删除实例记录；传入 pid 时只删除同一进程写入的记录，避免误清新实例。"""
    path = instance_path(home)
    if not path.is_file():
        return
    if pid is not None:
        record = read_instance(home)
        if record is not None and record.pid != pid:
            return
    with suppress(FileNotFoundError):
        path.unlink()


def probe_health(port: int, host: str = "127.0.0.1", timeout: float = 0.6) -> bool:
    """探测指定端口是否为本机 Cubby 服务（只认 /health 的 service 字段）。"""
    url = f"http://{host}:{port}/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            payload: object = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(payload, dict) and payload.get("service") == "cubby"

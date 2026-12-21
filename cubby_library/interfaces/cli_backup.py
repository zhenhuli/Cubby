"""`cubby backup/restore` 子命令实现（docs/04 §3）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from cubby_library.runtime import resolve_home
from cubby_library.services.backup import create_backup, restore_backup


def run_backup(args: Any) -> int:
    home = resolve_home(args.home)
    output = Path(args.output).expanduser() if args.output else None
    result = create_backup(home, output)
    payload = {
        "archive": str(result.archive),
        "created_at": result.created_at,
        "schema_version": result.schema_version,
        "asset_count": result.asset_count,
        "object_count": result.object_count,
        "size_bytes": result.size_bytes,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
        return 0
    print(f"备份完成：{result.archive}", flush=True)
    print(
        f"素材 {result.asset_count} 条，对象 {result.object_count} 个，归档 {result.size_bytes} 字节。",
        flush=True,
    )
    print("备份包含数据库（含访问令牌）与素材对象，请按敏感文件保管。", flush=True)
    return 0


def run_restore(args: Any) -> int:
    home = resolve_home(args.home)
    result = restore_backup(Path(args.archive), home)
    payload = {
        "home": str(result.home),
        "archive": str(result.archive),
        "created_at": result.created_at,
        "schema_version": result.schema_version,
        "asset_count": result.asset_count,
        "object_count": result.object_count,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
        return 0
    print(f"恢复完成：{result.home}", flush=True)
    print(
        f"素材 {result.asset_count} 条，对象 {result.object_count} 个，数据库版本 v{result.schema_version}。",
        flush=True,
    )
    print("备份不包含 config/ 与 models/；按需恢复配置、拉取模型，并执行 cubby home set <目录>。", flush=True)
    return 0

"""契约聚合服务：get_contract 读取词表、Schema 与指南（docs/04 §2.1）。"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from cubby_library.errors import CubbyError
from cubby_library.resources import contracts_root
from cubby_library.validation import load_schema, load_vocabulary
from cubby_library.validation.common import field_error, raise_invalid

CONTRACTS_ROOT = contracts_root()
GUIDES_DIR = CONTRACTS_ROOT / "guides"
SCHEMA_DIR = CONTRACTS_ROOT / "schema"
GUIDE_NAMES: tuple[str, ...] = ("ingest", "search", "inspect", "vocabulary")
SECTIONS = ("vocabulary", "schemas", "guides", "all")


def _read_text(path: Path, label: str) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CubbyError("CONFIG_ERROR", f"契约文件缺失或无法读取：{label}", hint="检查 contracts/ 目录") from exc


def _hash_parts(parts: list[str]) -> str:
    digest = hashlib.sha256()
    for part in parts:
        digest.update(part.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()[:12]


def _guide_meta(name: str, content: str) -> dict[str, str]:
    title = ""
    summary = ""
    for line in content.splitlines():
        stripped = line.strip()
        if not title and stripped.startswith("# "):
            title = stripped[2:].strip()
        if not summary and stripped.startswith("> 摘要："):
            summary = stripped[len("> 摘要：") :].strip()
    if not title:
        raise CubbyError("CONFIG_ERROR", f"指南缺少标题：{name}.md", hint="指南首行使用 # 标题")
    return {"name": name, "title": title, "summary": summary, "version": _hash_parts([name, content])}


class ContractProvider:
    """聚合 contracts/ 下的 Schema、指南与运行根词表，带版本号返回。"""

    def __init__(self, *, home: Path) -> None:
        self.home = home

    def _schema_names(self) -> list[str]:
        if not SCHEMA_DIR.is_dir():
            raise CubbyError("CONFIG_ERROR", "contracts/schema 目录缺失")
        names = sorted(path.name for path in SCHEMA_DIR.glob("*.json"))
        if not names:
            raise CubbyError("CONFIG_ERROR", "contracts/schema 下没有 Schema 文件")
        return names

    def _all_schemas(self) -> tuple[dict[str, dict[str, Any]], str]:
        names = self._schema_names()
        schemas: dict[str, dict[str, Any]] = {}
        parts: list[str] = []
        for name in names:
            schema = load_schema(name)
            schemas[name] = schema
            parts.append(name + "\n" + str(schema))
        return schemas, _hash_parts(parts)

    def _all_guides(self) -> tuple[list[tuple[str, str, dict[str, str]]], str]:
        entries: list[tuple[str, str, dict[str, str]]] = []
        parts: list[str] = []
        for name in GUIDE_NAMES:
            path = GUIDES_DIR / f"{name}.md"
            content = _read_text(path, f"guides/{name}.md")
            meta = _guide_meta(name, content)
            entries.append((name, content, meta))
            parts.append(name + "\n" + content)
        return entries, _hash_parts(parts)

    def _select_names(self, names: object, available: list[str], label: str) -> list[str]:
        if names is None:
            return list(available)
        if not isinstance(names, list) or not all(isinstance(item, str) for item in names):
            raise_invalid([field_error("names", "type", "names 必须是字符串数组", f"从 {label} 中选择")], guide="")
        unknown = [item for item in names if item not in available]
        if unknown:
            raise_invalid(
                [field_error("names", "enum", f"未知名称：{', '.join(unknown)}", f"可用：{', '.join(available)}")],
                guide="",
            )
        return list(names)

    def _vocabulary(self) -> dict[str, Any]:
        return load_vocabulary(self.home)

    def _guides_section(self, names: object) -> dict[str, Any]:
        entries, version = self._all_guides()
        selected = self._select_names(names, [name for name, _, _ in entries], "guides")
        by_name = {name: (content, meta) for name, content, meta in entries}
        guides = []
        for name in selected:
            content, meta = by_name[name]
            item = dict(meta)
            item["content"] = content
            guides.append(item)
        return {"section": "guides", "version": version, "guides": guides}

    def _schemas_section(self, names: object) -> dict[str, Any]:
        schemas, version = self._all_schemas()
        selected = self._select_names(names, list(schemas), "schemas")
        return {"section": "schemas", "version": version, "schemas": {name: schemas[name] for name in selected}}

    def get_contract(self, args: Mapping[str, Any]) -> dict[str, Any]:
        section = args.get("section", "all")
        if not isinstance(section, str) or section not in SECTIONS:
            raise_invalid(
                [field_error("section", "enum", "section 只能是 vocabulary/schemas/guides/all", "选择分段")], guide=""
            )
        names = args.get("names")
        if section == "vocabulary":
            vocab = self._vocabulary()
            return {"section": "vocabulary", "version": int(vocab["version"]), "vocabulary": vocab}
        if section == "schemas":
            return self._schemas_section(names)
        if section == "guides":
            return self._guides_section(names)
        entries, guides_version = self._all_guides()
        schemas, schemas_version = self._all_schemas()
        vocab = self._vocabulary()
        return {
            "section": "all",
            "versions": {
                "vocabulary": int(vocab["version"]),
                "schemas": schemas_version,
                "guides": guides_version,
            },
            "vocabulary": vocab,
            "schemas": schemas,
            "guides": [
                {"name": meta["name"], "title": meta["title"], "summary": meta["summary"]} for _, _, meta in entries
            ],
        }

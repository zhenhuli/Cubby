#!/usr/bin/env python3
"""Cubby 统一验证入口：`--quick` 做文档/契约/静态检查，默认加 pytest 与覆盖率门槛。"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

ROOT = Path(__file__).resolve().parents[1]
CORE_GROUPS = ("validation", "storage", "retrieval", "embedding", "auth")
OVERALL_COVERAGE_MIN = 85.0
CORE_COVERAGE_MIN = 90.0
REQUIRED_SCHEMAS = (
    "asset_create.json",
    "asset_update.json",
    "asset.json",
    "asset_list.json",
    "search_request.json",
    "search_response.json",
    "vocabulary.json",
    "config.json",
)
ALLOWED_RUNTIME_DEPS = {"jsonschema", "starlette", "uvicorn", "onnxruntime", "numpy", "pillow", "tokenizers", "mcp"}
ALLOWED_DEV_DEPS = {"httpx", "mypy", "pytest", "pytest-cov", "ruff"}
_PLACEHOLDER_RE = re.compile(r"(?im)^\s*(?:[-*#>\s]*(?:TODO|TBD|FIXME)\b|.*此处占位.*|\s*待补充\s*$)")
_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
_SECRET_PATTERNS = (
    re.compile(r"[A-Za-z]:[\\/]Users[\\/]"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._-]{20,}"),
)
SKIP_SCAN_DIRS = {
    ".git",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "data",
    "models",
}
SKIP_SCAN_FILES = {".coverage"}


def _creationflags() -> int:
    if os.name == "nt":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return 0


def _run(cmd: list[str], *, env: dict[str, str] | None = None) -> bool:
    print("$ " + " ".join(cmd))
    kwargs: dict[str, Any] = {"cwd": ROOT, "env": env}
    flags = _creationflags()
    if flags:
        kwargs["creationflags"] = flags
    result = subprocess.run(cmd, check=False, **kwargs)
    if result.returncode != 0:
        print(f"失败（退出码 {result.returncode}）：{cmd[0]}")
        return False
    return True


def _markdown_file_errors(file: Path) -> list[str]:
    errors: list[str] = []
    text = file.read_text(encoding="utf-8")
    rel = file.relative_to(ROOT).as_posix()
    for lineno, line in enumerate(text.splitlines(), 1):
        if _PLACEHOLDER_RE.search(line):
            errors.append(f"{rel}:{lineno} 存在未清理标记")
    for match in _LINK_RE.finditer(text):
        raw_target = match.group(1).strip().split()[0].strip("<>")
        if not raw_target or raw_target.startswith(("#", "http://", "https://", "mailto:", "file:")):
            continue
        target_path = unquote(raw_target.split("#", 1)[0])
        if target_path and not (file.parent / target_path).exists():
            errors.append(f"{rel} 链接目标不存在：{target_path}")
    return errors


def _doc_errors() -> list[str]:
    errors: list[str] = []
    readme = ROOT / "README.md"
    docs_dir = ROOT / "docs"
    design_dir = docs_dir / "design"
    if not readme.is_file():
        return ["缺少 README.md"]
    numbered = sorted(p for p in design_dir.glob("[0-9][0-9]-*.md") if re.match(r"^\d{2}-", p.name))
    if len(numbered) != 8:
        errors.append(f"docs/design/ 下应有 8 篇编号文档，实际 {len(numbered)} 篇")
    decisions = docs_dir / "adr" / "decisions.md"
    if not decisions.is_file():
        errors.append("缺少 docs/adr/decisions.md")
    readme_text = readme.read_text(encoding="utf-8")
    for doc in [*numbered, decisions]:
        if doc.is_file() and doc.name not in readme_text:
            errors.append(f"README 文档索引缺少 {doc.name}")
    for file in [readme, *sorted(docs_dir.rglob("*.md"))]:
        if file.is_file():
            errors.extend(_markdown_file_errors(file))
    decisions_text = decisions.read_text(encoding="utf-8") if decisions.is_file() else ""
    numbers = [int(m.group(1)) for m in re.finditer(r"(?m)^## D-(\d+)\b", decisions_text)]
    if numbers != list(range(1, len(numbers) + 1)) or not numbers:
        errors.append("决策编号必须从 D-001 起连续且唯一")
    return errors


def _secret_errors() -> list[str]:
    errors: list[str] = []
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file() or any(part in SKIP_SCAN_DIRS for part in path.parts):
            continue
        if path.name.startswith(".coverage"):
            continue
        if path.suffix.lower() in {".pyc", ".png", ".jpg", ".jpeg", ".webp", ".zip", ".whl"}:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if len(text) > 500_000:
            continue
        for pattern in _SECRET_PATTERNS:
            if pattern.search(text):
                errors.append(f"{path.relative_to(ROOT).as_posix()} 疑似包含本机绝对路径或密钥")
                break
    return errors


def _contract_errors() -> list[str]:
    errors: list[str] = []
    schema_dir = ROOT / "contracts" / "schema"
    files = sorted(schema_dir.glob("*.json")) if schema_dir.is_dir() else []
    if not files:
        errors.append("contracts/schema/ 下没有 Schema 文件")
    names = {path.name for path in files}
    for required in REQUIRED_SCHEMAS:
        if required not in names:
            errors.append(f"contracts/schema/ 缺少必含 Schema：{required}")
    for path in files:
        rel = path.relative_to(ROOT).as_posix()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"{rel} 不是合法 JSON：{exc}")
            continue
        if not isinstance(data, dict) or "$schema" not in data:
            errors.append(f"{rel} 缺少 $schema")
            continue
        try:
            Draft202012Validator.check_schema(data)
        except SchemaError as exc:
            errors.append(f"{rel} 不是合法 JSON Schema：{exc.message}")
    if not (ROOT / "contracts" / "guides").is_dir():
        errors.append("缺少 contracts/guides/ 目录")
    errors.extend(_guide_errors())
    return errors


_GUIDE_MARKERS: dict[str, tuple[str, ...]] = {
    "ingest.md": (
        "asset_key",
        "media_type",
        "category",
        "caption",
        "description",
        "tags",
        "extra_keywords",
        "attributes",
        "transcript",
        "technical",
        "preview_key",
        "proxy_key",
        "batch_id",
        "file_hash",
        "图片",
        "视频",
        "音频",
        "bgm",
        "voice",
        "sfx",
        "正例",
        "反例",
        "INVALID_ARGUMENT",
        "details.errors",
        "duplicate_archived",
        "quality_warnings",
        "weak_items",
        "泛化检索",
        "机器人",
        "contract_hint",
        "检索摘要",
        "剪辑",
        "无需再抽帧",
        "get_contract",
        "find_duplicate",
        "get_upload_url",
        "create_asset",
        "get_asset",
        "search_assets",
        "词表",
    ),
    "search.md": (
        "search_assets",
        "search_by_image",
        "传图搜图",
        "image_key",
        "POST /api/search/image",
        "match_reason",
        "zero_hit",
        "weak_items",
        "弱相关",
        "notes",
        "get_download_url",
        "空查询",
        "分页",
        "vector: unavailable",
        "query_variants",
        "exclude_terms",
        "exclude_asset_ids",
        "match_mode",
        "similar_scene",
        "near_duplicate",
    ),
    "inspect.md": (
        "search_assets",
        "get_asset",
        "update_asset",
        "revision",
        "if_revision",
        "REVISION_CONFLICT",
        "archive_asset",
        "delete_asset",
        "confirm_asset_id",
        "quality_warnings",
        "weak_items",
        "泛化",
    ),
}


def _guide_errors() -> list[str]:
    """检查面向 Agent 的三份指南存在且覆盖必填字段、媒体模板、正反例与错误恢复（docs/04 §2.1）。"""
    errors: list[str] = []
    guides_dir = ROOT / "contracts" / "guides"
    for filename, markers in _GUIDE_MARKERS.items():
        path = guides_dir / filename
        if not path.is_file():
            errors.append(f"contracts/guides/ 缺少指南：{filename}")
            continue
        text = path.read_text(encoding="utf-8")
        if len(text.strip()) < 400:
            errors.append(f"contracts/guides/{filename} 内容过短")
            continue
        missing = [marker for marker in markers if marker not in text]
        if missing:
            errors.append(f"contracts/guides/{filename} 缺少要点：{', '.join(missing)}")
    return errors


def _frontend_dep_errors() -> list[str]:
    errors: list[str] = []
    static_dir = ROOT / "cubby_library" / "static"
    pages = sorted(static_dir.glob("*.html"))
    if not pages:
        errors.append("cubby_library/static/ 下没有 HTML 页面")
    for page in pages:
        text = page.read_text(encoding="utf-8")
        if re.search(r"https?://", text) or re.search(r"<script[^>]+\bsrc\s*=", text):
            errors.append(f"{page.relative_to(ROOT).as_posix()} 含外链或 CDN 引用")
    pyproject = ROOT / "pyproject.toml"
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    project = data.get("project", {})
    deps = project.get("dependencies", [])
    dev_deps = project.get("optional-dependencies", {}).get("dev", [])
    for group, allow in ((deps, ALLOWED_RUNTIME_DEPS), (dev_deps, ALLOWED_DEV_DEPS)):
        for spec in group:
            name = re.split(r"[<>=!~;\[\s]", str(spec), maxsplit=1)[0].strip().lower()
            if name not in allow:
                errors.append(f"依赖不在允许清单：{name}")
    return errors


def _run_quick() -> bool:
    print("== 快速检查：文档 / 契约 / 安全红线 ==")
    checks = {
        "文档与决策": _doc_errors,
        "密钥与路径扫描": _secret_errors,
        "契约 Schema": _contract_errors,
        "前端与依赖": _frontend_dep_errors,
    }
    ok = True
    for label, checker in checks.items():
        errors = checker()
        if errors:
            ok = False
            for error in errors:
                print(f"[FAIL] {label}：{error}")
        else:
            print(f"[PASS] {label}")
    commands = [
        [sys.executable, "-m", "ruff", "check", "cubby_library", "scripts", "tests"],
        [sys.executable, "-m", "ruff", "format", "--check", "cubby_library", "scripts", "tests"],
        [sys.executable, "-m", "mypy", "--strict", "cubby_library"],
        [sys.executable, "scripts/check_structure.py"],
    ]
    for command in commands:
        if not _run(command):
            ok = False
    return ok


def _coverage_errors(report_path: Path) -> list[str]:
    data = json.loads(report_path.read_text(encoding="utf-8"))
    errors: list[str] = []
    overall = float(data.get("totals", {}).get("percent_covered", 0.0))
    print(f"总分支覆盖率：{overall:.2f}%（门槛 {OVERALL_COVERAGE_MIN:.0f}%）")
    if overall < OVERALL_COVERAGE_MIN:
        errors.append(f"总覆盖率 {overall:.2f}% 低于门槛 {OVERALL_COVERAGE_MIN:.0f}%")
    files = {Path(key).as_posix(): value for key, value in data.get("files", {}).items()}
    for group in CORE_GROUPS:
        prefix = f"cubby_library/{group}/"
        entries = [value for key, value in files.items() if prefix in key]
        if not entries:
            continue
        covered = sum(item["summary"]["covered_lines"] + item["summary"]["covered_branches"] for item in entries)
        total = sum(item["summary"]["num_statements"] + item["summary"]["num_branches"] for item in entries)
        percent = 100.0 * covered / total if total else 100.0
        print(f"核心分组 {group} 覆盖率：{percent:.2f}%（门槛 {CORE_COVERAGE_MIN:.0f}%）")
        if percent < CORE_COVERAGE_MIN:
            errors.append(f"核心分组 {group} 覆盖率 {percent:.2f}% 低于门槛 {CORE_COVERAGE_MIN:.0f}%")
    return errors


def _run_tests() -> bool:
    print("== 测试与覆盖率 ==")
    with tempfile.TemporaryDirectory(prefix="cubby-verify-") as temp_dir:
        report = Path(temp_dir) / "coverage.json"
        command = [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "--cov=cubby_library",
            "--cov-branch",
            "--cov-report=term-missing",
            f"--cov-report=json:{report}",
            "tests",
        ]
        if not _run(command):
            return False
        if not report.is_file():
            print("[FAIL] 未生成覆盖率报告")
            return False
        errors = _coverage_errors(report)
        for error in errors:
            print(f"[FAIL] {error}")
        return not errors


def main(argv: list[str] | None = None) -> int:
    """命令行入口：返回 0 表示全部通过。"""
    parser = argparse.ArgumentParser(description="Cubby 验证门禁")
    parser.add_argument("--quick", action="store_true", help="只做文档/契约/静态质量检查，不跑 pytest")
    args = parser.parse_args(argv)
    if not _run_quick():
        print("verify 未通过（快速检查阶段）")
        return 1
    if args.quick:
        print("verify --quick 通过")
        return 0
    if not _run_tests():
        print("verify 未通过（测试或覆盖率阶段）")
        return 1
    print("verify 全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

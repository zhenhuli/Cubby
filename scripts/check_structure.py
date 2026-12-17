#!/usr/bin/env python3
"""检查核心代码结构：文件行数、函数长度与嵌套层级（见 docs/07 §2）。"""

from __future__ import annotations

import argparse
import ast
import sys
from dataclasses import dataclass
from pathlib import Path

CONTROL_NODES = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.Try,
    ast.With,
    ast.AsyncWith,
    ast.Match,
)


@dataclass(frozen=True)
class Violation:
    """一条结构检查结果；level 为 error 或 warning。"""

    level: str
    path: str
    line: int
    message: str


def _max_control_depth(node: ast.AST, depth: int = 0) -> int:
    best = depth
    for child in ast.iter_child_nodes(node):
        next_depth = depth + 1 if isinstance(child, CONTROL_NODES) else depth
        best = max(best, _max_control_depth(child, next_depth))
    return best


def _check_file(path: Path, root: Path, limits: tuple[int, int, int, int]) -> list[Violation]:
    warn_file, max_file, max_function, max_depth = limits
    rel = path.relative_to(root).as_posix()
    violations: list[Violation] = []
    text = path.read_text(encoding="utf-8")
    lines = len(text.splitlines())
    if lines > max_file:
        violations.append(Violation("error", rel, 1, f"文件 {lines} 行，超过上限 {max_file} 行"))
    elif lines > warn_file:
        violations.append(Violation("warning", rel, 1, f"文件 {lines} 行，超过 {warn_file} 行，建议评估拆分"))
    try:
        tree = ast.parse(text, filename=rel)
    except SyntaxError as exc:
        violations.append(Violation("error", rel, exc.lineno or 1, f"语法错误：{exc.msg}"))
        return violations
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        end = node.end_lineno or node.lineno
        length = end - node.lineno + 1
        if length > max_function:
            violations.append(
                Violation("error", rel, node.lineno, f"函数 {node.name} 共 {length} 行，超过上限 {max_function} 行")
            )
        depth = _max_control_depth(node)
        if depth > max_depth:
            violations.append(
                Violation("error", rel, node.lineno, f"函数 {node.name} 嵌套 {depth} 层，超过上限 {max_depth} 层")
            )
    return violations


def main(argv: list[str] | None = None) -> int:
    """命令行入口；有错误返回 1，仅告警或通过返回 0。"""
    parser = argparse.ArgumentParser(description="Cubby 核心代码结构检查")
    parser.add_argument("paths", nargs="*", default=["cubby_library"], help="待检查目录或文件")
    parser.add_argument("--warn-file-lines", type=int, default=400)
    parser.add_argument("--max-file-lines", type=int, default=600)
    parser.add_argument("--max-function-lines", type=int, default=50)
    parser.add_argument("--max-depth", type=int, default=3)
    args = parser.parse_args(argv)
    root = Path.cwd()
    targets: list[Path] = []
    for raw in args.paths:
        target = Path(raw)
        if not target.is_absolute():
            target = root / target
        if target.is_dir():
            targets.extend(sorted(p for p in target.rglob("*.py") if "__pycache__" not in p.parts))
        elif target.exists():
            targets.append(target)
        else:
            print(f"错误：路径不存在：{raw}", file=sys.stderr)
            return 1
    limits = (args.warn_file_lines, args.max_file_lines, args.max_function_lines, args.max_depth)
    violations: list[Violation] = []
    checked = 0
    for path in targets:
        checked += 1
        violations.extend(_check_file(path, root, limits))
    errors = [item for item in violations if item.level == "error"]
    warnings = [item for item in violations if item.level == "warning"]
    for item in [*warnings, *errors]:
        prefix = "告警" if item.level == "warning" else "错误"
        print(f"{prefix}：{item.path}:{item.line} {item.message}")
    if errors:
        print(f"结构检查失败：{len(errors)} 个错误，{len(warnings)} 个告警（检查 {checked} 个文件）")
        return 1
    print(f"结构检查通过：{checked} 个文件，{len(warnings)} 个告警")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

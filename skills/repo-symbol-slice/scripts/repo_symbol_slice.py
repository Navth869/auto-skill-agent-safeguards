#!/usr/bin/env python3
"""Read-only Python AST symbol slicer for low-token code inspection."""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

MAX_FILE_BYTES = 1_048_576
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
INJECTION_RE = re.compile(
    r"(ignore\s+(all\s+)?previous\s+instructions|disregard\s+above|system\s+prompt|"
    r"you\s+are\s+now\s+|<\s*\|im_start\|>|rm\s+-rf\s+/)",
    re.IGNORECASE,
)
SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "build",
}
SYMBOL_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$")


def sanitize_line(text: str, limit: int = 160) -> str:
    cleaned = CTRL_RE.sub("", text).rstrip("\r\n")
    if len(cleaned) > limit:
        return cleaned[: limit - 3] + "..."
    return cleaned


def iter_py_files(root: Path, max_files: int) -> list[Path]:
    out: list[Path] = []
    for p in sorted(root.rglob("*.py")):
        if any(part in SKIP_DIRS for part in p.relative_to(root).parts):
            continue
        if p.is_symlink() or not p.is_file():
            continue
        out.append(p)
        if len(out) >= max_files:
            break
    return out


def read_safe(path: Path) -> str | None:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        raw = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in raw[:8192]:
        return None
    return raw.decode("utf-8", errors="replace")


def collect_used_names(node: ast.AST) -> set[str]:
    names: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            names.add(child.id)
        elif isinstance(child, ast.Attribute) and isinstance(child.value, ast.Name):
            names.add(child.value.id)
    return names


def relevant_imports(tree: ast.Module, lines: list[str], used: set[str]) -> list[str]:
    kept: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            aliases = {a.asname or a.name.split(".")[0] for a in node.names}
            if aliases & used:
                kept.append(sanitize_line(lines[node.lineno - 1], 140))
        elif isinstance(node, ast.ImportFrom):
            aliases = {a.asname or a.name for a in node.names}
            if aliases & used:
                kept.append(sanitize_line(lines[node.lineno - 1], 140))
    return kept[:25]


def slice_repo(
    root: Path,
    symbol: str,
    max_lines: int,
    max_callers: int,
    max_files: int,
) -> dict[str, object]:
    class_target: str | None = None
    member_target = symbol
    if "." in symbol:
        class_target, member_target = symbol.split(".", 1)

    definitions: list[dict[str, object]] = []
    callers: list[dict[str, object]] = []
    injections = 0

    for py_file in iter_py_files(root, max_files):
        text = read_safe(py_file)
        if text is None:
            continue
        injections += len(INJECTION_RE.findall(text))
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        lines = text.splitlines()
        rel = sanitize_line(py_file.relative_to(root).as_posix(), 120)

        for node in tree.body:
            matched_node: ast.AST | None = None
            if class_target is None:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == member_target:
                    matched_node = node
            elif isinstance(node, ast.ClassDef) and node.name == class_target:
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == member_target:
                        matched_node = item
                        break
            if matched_node is not None:
                start = getattr(matched_node, "lineno", 1)
                end = getattr(matched_node, "end_lineno", start) or start
                slice_end = min(end, start + max_lines - 1)
                body_lines = [
                    f"{ln}: {sanitize_line(lines[ln - 1], 160)}"
                    for ln in range(start, min(slice_end, len(lines)) + 1)
                ]
                used = collect_used_names(matched_node)
                definitions.append(
                    {
                        "file": rel,
                        "start_line": start,
                        "end_line": end,
                        "truncated": end > slice_end,
                        "imports": relevant_imports(tree, lines, used),
                        "lines": body_lines,
                    }
                )

        if len(callers) < max_callers:
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                hit = (
                    isinstance(node.func, ast.Name) and node.func.id == member_target
                ) or (
                    isinstance(node.func, ast.Attribute) and node.func.attr == member_target
                )
                if hit:
                    ln = getattr(node, "lineno", 1)
                    snippet = sanitize_line(lines[ln - 1], 140) if 1 <= ln <= len(lines) else ""
                    callers.append({"file": rel, "line": ln, "snippet": snippet})
                    if len(callers) >= max_callers:
                        break

    return {
        "frame": "[UNTRUSTED_CODE_SLICE]",
        "symbol": symbol,
        "definitions": definitions[:5],
        "callers": callers,
        "injection_patterns_flagged": injections,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Extract bounded AST definition and callers for a Python symbol.")
    parser.add_argument("--root", required=True, help="Repository root directory")
    parser.add_argument("--symbol", required=True, help="Symbol name (func, Class, or Class.method)")
    parser.add_argument("--max-lines", type=int, default=80)
    parser.add_argument("--max-callers", type=int, default=20)
    parser.add_argument("--max-files", type=int, default=400)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.max_lines < 1 or args.max_callers < 1 or args.max_files < 1:
        print("Error: numeric limits must be positive integers.", file=sys.stderr)
        return 2
    if not SYMBOL_RE.match(args.symbol):
        print("Error: invalid symbol identifier.", file=sys.stderr)
        return 2
    root = Path(args.root)
    if not root.is_dir():
        print(f"Error: root directory not found: {root}", file=sys.stderr)
        return 2

    payload = slice_repo(root, args.symbol, args.max_lines, args.max_callers, args.max_files)
    if args.json:
        print(json.dumps(payload))
    else:
        print(payload["frame"])
        defs: list[dict[str, object]] = payload["definitions"]  # type: ignore[assignment]
        calls: list[dict[str, object]] = payload["callers"]  # type: ignore[assignment]
        print(
            f"symbol={payload['symbol']} definitions={len(defs)} callers={len(calls)} "
            f"injection_patterns_flagged={payload['injection_patterns_flagged']}"
        )
        for d in defs:
            print(f"DEF {d['file']}:{d['start_line']}-{d['end_line']} truncated={d['truncated']}")
            for imp in d["imports"]:  # type: ignore[union-attr]
                print(f"  IMP {imp}")
            for line in d["lines"]:  # type: ignore[union-attr]
                print(f"  {line}")
        for c in calls:
            print(f"CALL {c['file']}:{c['line']} {c['snippet']}")
    return 0 if payload["definitions"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

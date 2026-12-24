#!/usr/bin/env python3
"""Read-only diff blast-radius mapper for Python repositories."""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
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
DIFF_HEADER_RE = re.compile(r"^\+\+\+ b/(.+)$")
REF_RE = re.compile(r"^[A-Za-z0-9._/@~^-]{1,120}$")


def sanitize(text: str, limit: int = 160) -> str:
    cleaned = CTRL_RE.sub("", text).replace("\r", " ").replace("\n", " ").strip()
    if len(cleaned) > limit:
        return cleaned[: limit - 3] + "..."
    return cleaned


def count_injections(text: str) -> int:
    return len(INJECTION_RE.findall(text))


def is_binary(data: bytes) -> bool:
    return b"\x00" in data[:8192]


def read_text_safe(path: Path) -> tuple[str | None, str | None]:
    try:
        size = path.stat().st_size
    except OSError as exc:
        return None, f"stat failed: {exc}"
    if size > MAX_FILE_BYTES:
        return None, f"exceeds {MAX_FILE_BYTES} bytes"
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return None, f"read failed: {exc}"
    if is_binary(raw):
        return None, "binary file"
    return raw.decode("utf-8", errors="replace"), None


def extract_signatures(source: str) -> dict[str, str]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    sigs: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            sigs[node.name] = format_args(node.args)
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    sigs[f"{node.name}.{item.name}"] = format_args(item.args)
    return sigs


def format_args(args: ast.arguments) -> str:
    parts: list[str] = [a.arg for a in args.posonlyargs]
    if args.posonlyargs:
        parts.append("/")
    parts.extend(a.arg for a in args.args)
    if args.vararg:
        parts.append("*" + args.vararg.arg)
    elif args.kwonlyargs:
        parts.append("*")
    parts.extend(a.arg for a in args.kwonlyargs)
    if args.kwarg:
        parts.append("**" + args.kwarg.arg)
    return f"({', '.join(parts)})"


def parse_changed_files(diff_text: str) -> list[str]:
    files: list[str] = []
    seen: set[str] = set()
    for line in diff_text.splitlines():
        m = DIFF_HEADER_RE.match(line)
        if m:
            rel = m.group(1).strip()
            if rel != "/dev/null" and rel not in seen:
                seen.add(rel)
                files.append(rel)
    return files


def get_git_diff(repo: Path, base: str, staged: bool) -> tuple[str | None, str | None]:
    if not REF_RE.match(base) or base.startswith("-"):
        return None, f"invalid git ref: {sanitize(base, 40)}"
    cmd = ["git", "-C", str(repo), "diff", "--no-ext-diff", "--unified=0"]
    if staged:
        cmd.append("--cached")
    else:
        cmd.append(base)
    proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace", check=False)
    if proc.returncode != 0:
        return None, sanitize(proc.stderr or "git diff failed", 180)
    return proc.stdout, None


def get_git_file_at_ref(repo: Path, ref: str, rel_path: str) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(repo), "show", f"{ref}:{rel_path}"],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout


def iter_py_files(root: Path, max_files: int) -> list[Path]:
    found: list[Path] = []
    for path in sorted(root.rglob("*.py")):
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        found.append(path)
        if len(found) >= max_files:
            break
    return found


def is_test_path(rel: str) -> bool:
    p = Path(rel)
    name = p.name.lower()
    parts = {part.lower() for part in p.parts}
    return "tests" in parts or "test" in parts or name.startswith("test_") or name.endswith("_test.py")


def find_external_callers(
    repo: Path,
    changed_set: set[str],
    target_names: set[str],
    max_files: int,
    max_callers: int,
) -> tuple[list[dict[str, object]], int]:
    callers: list[dict[str, object]] = []
    injections = 0
    if not target_names:
        return callers, 0
    short_names = {n.split(".")[-1] for n in target_names}
    for py_path in iter_py_files(repo, max_files):
        rel = py_path.relative_to(repo).as_posix()
        if rel in changed_set:
            continue
        text, err = read_text_safe(py_path)
        if err or text is None:
            continue
        injections += count_injections(text)
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        lines = text.splitlines()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            called = None
            if isinstance(node.func, ast.Name) and node.func.id in short_names:
                called = node.func.id
            elif isinstance(node.func, ast.Attribute) and node.func.attr in short_names:
                called = node.func.attr
            if called is not None:
                lineno = getattr(node, "lineno", 1)
                snippet = lines[lineno - 1] if 1 <= lineno <= len(lines) else ""
                callers.append(
                    {
                        "symbol": sanitize(called, 80),
                        "file": sanitize(rel, 120),
                        "line": lineno,
                        "snippet": sanitize(snippet, 120),
                    }
                )
                if len(callers) >= max_callers:
                    return callers, injections
    return callers, injections


def analyze_repo(
    repo: Path,
    base: str,
    staged: bool,
    diff_file: Path | None,
    max_files: int,
    max_callers: int,
) -> tuple[dict[str, object] | None, str | None]:
    if diff_file is not None:
        diff_text, err = read_text_safe(diff_file)
        if err or diff_text is None:
            return None, f"diff-file error: {err}"
    else:
        diff_text, err = get_git_diff(repo, base, staged)
        if err or diff_text is None:
            return None, err

    injections = count_injections(diff_text)
    changed_files = parse_changed_files(diff_text)
    changed_set = set(changed_files)
    sig_changes: list[dict[str, str]] = []
    changed_symbols: set[str] = set()

    for rel in changed_files:
        if not rel.endswith(".py"):
            continue
        full = (repo / rel).resolve()
        try:
            full.relative_to(repo.resolve())
        except ValueError:
            continue
        if not full.is_file() or full.is_symlink():
            continue
        new_src, err = read_text_safe(full)
        if err or new_src is None:
            continue
        injections += count_injections(new_src)
        old_src = get_git_file_at_ref(repo, base, rel) if diff_file is None else None
        new_sigs = extract_signatures(new_src)
        old_sigs = extract_signatures(old_src) if old_src else {}
        if old_src is not None:
            for sym, old_sig in old_sigs.items():
                if sym not in new_sigs:
                    sig_changes.append({"file": sanitize(rel, 120), "symbol": sanitize(sym, 80), "change": "removed", "before": old_sig, "after": ""})
                    changed_symbols.add(sym)
                elif new_sigs[sym] != old_sig:
                    sig_changes.append({"file": sanitize(rel, 120), "symbol": sanitize(sym, 80), "change": "modified", "before": old_sig, "after": new_sigs[sym]})
                    changed_symbols.add(sym)
        else:
            for sym in new_sigs:
                if f"def {sym.split('.')[-1]}(" in diff_text:
                    sig_changes.append({"file": sanitize(rel, 120), "symbol": sanitize(sym, 80), "change": "diff_touched", "before": "", "after": new_sigs[sym]})
                    changed_symbols.add(sym)

    callers, caller_inj = find_external_callers(repo, changed_set, changed_symbols, max_files, max_callers)
    injections += caller_inj

    changed_tests = [f for f in changed_files if is_test_path(f)]
    changed_test_stems = {Path(f).stem.lower() for f in changed_tests}
    untested: list[str] = []
    for rel in changed_files:
        if not rel.endswith(".py") or is_test_path(rel):
            continue
        stem = Path(rel).stem.lower()
        if stem == "__init__":
            continue
        matched = any(stem in tstem for tstem in changed_test_stems)
        if not matched:
            untested.append(sanitize(rel, 120))

    return (
        {
            "frame": "[UNTRUSTED_REPO_DATA]",
            "changed_files_count": len(changed_files),
            "signature_changes": sig_changes[:40],
            "external_callers": callers,
            "untested_changed_files": untested[:40],
            "injection_patterns_flagged": injections,
        },
        None,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Map blast radius of a git diff or patch.")
    parser.add_argument("--repo", required=True, help="Repository root directory")
    parser.add_argument("--base", default="HEAD", help="Git ref to diff against (default: HEAD)")
    parser.add_argument("--staged", action="store_true", help="Inspect staged changes")
    parser.add_argument("--diff-file", help="Optional unified diff file (skips git diff)")
    parser.add_argument("--max-files", type=int, default=400)
    parser.add_argument("--max-callers", type=int, default=40)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.max_files < 1 or args.max_callers < 1:
        print("Error: --max-files and --max-callers must be positive integers.", file=sys.stderr)
        return 2
    repo = Path(args.repo)
    if not repo.is_dir():
        print(f"Error: repo directory not found: {repo}", file=sys.stderr)
        return 2
    diff_file = Path(args.diff_file) if args.diff_file else None
    if diff_file is not None and not diff_file.is_file():
        print(f"Error: diff file not found: {diff_file}", file=sys.stderr)
        return 2

    result, err = analyze_repo(repo, args.base, args.staged, diff_file, args.max_files, args.max_callers)
    if err or result is None:
        print(f"Error: {err}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result))
    else:
        print(result["frame"])
        print(
            f"changed_files={result['changed_files_count']} "
            f"sig_changes={len(result['signature_changes'])} "
            f"external_callers={len(result['external_callers'])} "
            f"untested={len(result['untested_changed_files'])} "
            f"injection_patterns_flagged={result['injection_patterns_flagged']}"
        )
        for sc in result["signature_changes"]:  # type: ignore[union-attr]
            print(f"  SIG {sc['change']} {sc['file']}::{sc['symbol']} {sc['before']} -> {sc['after']}")
        for c in result["external_callers"]:  # type: ignore[union-attr]
            print(f"  CALLER {c['file']}:{c['line']} ({c['symbol']}): {c['snippet']}")
        for u in result["untested_changed_files"]:  # type: ignore[union-attr]
            print(f"  UNTESTED {u}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

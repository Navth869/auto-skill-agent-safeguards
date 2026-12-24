#!/usr/bin/env python3
"""Static AST circular-import and broken-relative-import detector for Python."""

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


def sanitize(text: str, limit: int = 120) -> str:
    cleaned = CTRL_RE.sub("", text).replace("\r", " ").replace("\n", " ").strip()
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


def module_name_for(root: Path, py_path: Path) -> str:
    rel = py_path.relative_to(root).with_suffix("")
    parts = list(rel.parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) if parts else "__root__"


def is_type_checking_guard(test: ast.expr) -> bool:
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    return isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"


def collect_top_level_imports(
    stmts: list[ast.stmt],
    in_tc: bool = False,
) -> list[tuple[str | None, int, list[str], int, bool]]:
    """Return list of (module, level, imported_names, lineno, is_type_checking)."""
    found: list[tuple[str | None, int, list[str], int, bool]] = []
    for node in stmts:
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append((alias.name, 0, [], node.lineno, in_tc))
        elif isinstance(node, ast.ImportFrom):
            names = [a.name for a in node.names]
            found.append((node.module, node.level, names, node.lineno, in_tc))
        elif isinstance(node, ast.If):
            tc_branch = in_tc or is_type_checking_guard(node.test)
            found.extend(collect_top_level_imports(node.body, tc_branch))
            found.extend(collect_top_level_imports(node.orelse, in_tc))
        elif isinstance(node, (ast.Try, ast.With)):
            found.extend(collect_top_level_imports(node.body, in_tc))
            if isinstance(node, ast.Try):
                for h in node.handlers:
                    found.extend(collect_top_level_imports(h.body, in_tc))
                found.extend(collect_top_level_imports(node.orelse, in_tc))
                found.extend(collect_top_level_imports(node.finalbody, in_tc))
    return found


def resolve_relative(cur_mod: str, is_pkg_init: bool, level: int, target: str | None) -> str | None:
    parts = cur_mod.split(".") if cur_mod != "__root__" else []
    base = parts if is_pkg_init else parts[:-1]
    up = level - 1
    if up > len(base):
        return None
    prefix = base[: len(base) - up] if up > 0 else base
    if target:
        return ".".join([*prefix, *target.split(".")])
    return ".".join(prefix) if prefix else None


def find_cycles(graph: dict[str, set[str]]) -> list[list[str]]:
    """Deterministic Tarjan SCC + canonical cycle extraction."""
    index = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    sccs: list[list[str]] = []

    def strongconnect(v: str) -> None:
        nonlocal index
        indices[v] = index
        lowlink[v] = index
        index += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(graph.get(v, set())):
            if w not in indices:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], indices[w])
        if lowlink[v] == indices[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1 or (len(comp) == 1 and comp[0] in graph.get(comp[0], set())):
                sccs.append(sorted(comp))

    for node in sorted(graph):
        if node not in indices:
            strongconnect(node)
    return sorted(sccs)


def analyze(root: Path, max_files: int) -> dict[str, object]:
    py_files = iter_py_files(root, max_files)
    mod_to_path: dict[str, Path] = {}
    for p in py_files:
        mod_to_path[module_name_for(root, p)] = p

    known_mods = set(mod_to_path)
    runtime_graph: dict[str, set[str]] = {m: set() for m in known_mods}
    full_graph: dict[str, set[str]] = {m: set() for m in known_mods}
    broken_rel: list[dict[str, object]] = []
    injections = 0

    for mod, py_path in sorted(mod_to_path.items()):
        try:
            if py_path.stat().st_size > MAX_FILE_BYTES:
                continue
            raw = py_path.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:8192]:
            continue
        text = raw.decode("utf-8", errors="replace")
        injections += len(INJECTION_RE.findall(text))
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        is_init = py_path.name == "__init__.py"
        rel_file = sanitize(py_path.relative_to(root).as_posix(), 120)

        for target, level, names, lineno, in_tc in collect_top_level_imports(tree.body):
            resolved_targets: list[str] = []
            if level > 0:
                res = resolve_relative(mod, is_init, level, target)
                if res is None:
                    broken_rel.append({"file": rel_file, "line": lineno, "import": sanitize("." * level + (target or ""), 80)})
                    continue
                matched_sub = False
                for nm in names:
                    cand = f"{res}.{nm}"
                    if cand in known_mods:
                        resolved_targets.append(cand)
                        matched_sub = True
                if not matched_sub:
                    if res in known_mods:
                        resolved_targets.append(res)
                    elif not any(k.startswith(res + ".") for k in known_mods):
                        broken_rel.append({"file": rel_file, "line": lineno, "import": sanitize("." * level + (target or ""), 80)})
            elif target:
                if target in known_mods:
                    resolved_targets.append(target)
                else:
                    for nm in names:
                        cand = f"{target}.{nm}"
                        if cand in known_mods:
                            resolved_targets.append(cand)

            for dst in resolved_targets:
                full_graph[mod].add(dst)
                if not in_tc:
                    runtime_graph[mod].add(dst)

    runtime_cycles = find_cycles(runtime_graph)
    all_cycles = find_cycles(full_graph)
    rt_set = {tuple(c) for c in runtime_cycles}
    tc_only = [c for c in all_cycles if tuple(c) not in rt_set]

    return {
        "frame": "[UNTRUSTED_IMPORT_GRAPH]",
        "modules_scanned": len(mod_to_path),
        "runtime_cycles": runtime_cycles[:30],
        "type_checking_cycles": tc_only[:30],
        "broken_relative_imports": broken_rel[:30],
        "injection_patterns_flagged": injections,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Detect circular and broken relative Python imports via AST.")
    parser.add_argument("--root", required=True, help="Python source or repository root directory")
    parser.add_argument("--fail-on-cycle", action="store_true", help="Exit 1 if runtime cycles or broken relative imports exist")
    parser.add_argument("--max-files", type=int, default=500)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.max_files < 1:
        print("Error: --max-files must be a positive integer.", file=sys.stderr)
        return 2
    root = Path(args.root)
    if not root.is_dir():
        print(f"Error: root directory not found: {root}", file=sys.stderr)
        return 2

    payload = analyze(root, args.max_files)
    if args.json:
        print(json.dumps(payload))
    else:
        print(payload["frame"])
        rt: list[list[str]] = payload["runtime_cycles"]  # type: ignore[assignment]
        tc: list[list[str]] = payload["type_checking_cycles"]  # type: ignore[assignment]
        br: list[dict[str, object]] = payload["broken_relative_imports"]  # type: ignore[assignment]
        print(
            f"modules={payload['modules_scanned']} runtime_cycles={len(rt)} "
            f"type_checking_cycles={len(tc)} broken_relative={len(br)} "
            f"injection_patterns_flagged={payload['injection_patterns_flagged']}"
        )
        for cyc in rt:
            print(f"  RUNTIME_CYCLE {' <-> '.join(cyc)}")
        for cyc in tc:
            print(f"  TYPE_CHECKING_CYCLE {' <-> '.join(cyc)}")
        for item in br:
            print(f"  BROKEN_RELATIVE {item['file']}:{item['line']} ({item['import']})")

    has_issue = bool(payload["runtime_cycles"] or payload["broken_relative_imports"])
    return 1 if (args.fail_on_cycle and has_issue) else 0


if __name__ == "__main__":
    raise SystemExit(main())

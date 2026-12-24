#!/usr/bin/env python3
"""Offline dependency pinning, duplicate, and conflict auditor."""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from collections import defaultdict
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
    "dist",
    "build",
}
PY_REQ_RE = re.compile(r"^\s*([A-Za-z0-9_.-]+)(?:\[[^\]]+\])?\s*(.*)$")
EXACT_PY_RE = re.compile(r"^==\s*[A-Za-z0-9._+-]+$")
EXACT_NPM_RE = re.compile(r"^v?\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?(?:\+[A-Za-z0-9.-]+)?$")
HEX_SHA_RE = re.compile(r"@[0-9a-fA-F]{40}\b")


def sanitize(text: str, limit: int = 120) -> str:
    cleaned = CTRL_RE.sub("", text).replace("\r", " ").replace("\n", " ").strip()
    if len(cleaned) > limit:
        return cleaned[: limit - 3] + "..."
    return cleaned


def norm_pkg(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip().lower())


def classify_py_spec(spec: str) -> str | None:
    clean = spec.split(";", 1)[0].strip()
    if not clean:
        return "UNPINNED"
    if clean.startswith("@"):
        return None if HEX_SHA_RE.search(clean) else "FLOATING_SPEC"
    if EXACT_PY_RE.match(clean):
        return None
    if "*" in clean:
        return "UNPINNED"
    return "FLOATING_SPEC"


def classify_npm_spec(spec: str) -> str | None:
    clean = spec.strip()
    if not clean or clean in {"*", "latest", "next"}:
        return "UNPINNED"
    if EXACT_NPM_RE.match(clean):
        return None
    return "FLOATING_SPEC"


def read_manifest(path: Path) -> tuple[str | None, str | None]:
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
    if b"\x00" in raw[:8192]:
        return None, "binary file rejected"
    return raw.decode("utf-8", errors="replace"), None


def collect_manifests(root: Path, max_files: int) -> list[Path]:
    found: list[Path] = []
    for p in sorted(root.rglob("*")):
        if any(part in SKIP_DIRS for part in p.relative_to(root).parts):
            continue
        if p.is_symlink() or not p.is_file():
            continue
        name = p.name
        if name == "pyproject.toml" or name == "package.json" or (name.startswith("requirements") and name.endswith(".txt")):
            found.append(p)
            if len(found) >= max_files:
                break
    return found


def parse_requirements_txt(rel: str, text: str) -> list[tuple[str, str, str, int]]:
    entries: list[tuple[str, str, str, int]] = []
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.split("#", 1)[0].strip()
        if not line or line.startswith(("-", "git+", "http://", "https://")):
            if line.startswith(("git+", "http://", "https://")) and not HEX_SHA_RE.search(line):
                entries.append(("py", sanitize(line, 60), "VCS_UNPINNED", lineno))
            continue
        m = PY_REQ_RE.match(line)
        if not m:
            continue
        entries.append(("py", norm_pkg(m.group(1)), m.group(2).strip(), lineno))
    return entries


def parse_pyproject(text: str) -> tuple[list[tuple[str, str, str, int]] | None, str | None]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return None, f"malformed TOML: {sanitize(str(exc), 100)}"
    entries: list[tuple[str, str, str, int]] = []
    proj = data.get("project", {})
    if isinstance(proj, dict):
        raw_deps: list[str] = []
        deps = proj.get("dependencies", [])
        if isinstance(deps, list):
            raw_deps.extend(d for d in deps if isinstance(d, str))
        opt = proj.get("optional-dependencies", {})
        if isinstance(opt, dict):
            for grp in opt.values():
                if isinstance(grp, list):
                    raw_deps.extend(d for d in grp if isinstance(d, str))
        for item in raw_deps:
            m = PY_REQ_RE.match(item.strip())
            if m:
                entries.append(("py", norm_pkg(m.group(1)), m.group(2).strip(), 0))
    return entries, None


def parse_package_json(text: str) -> tuple[list[tuple[str, str, str, int]] | None, str | None]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, f"malformed JSON: {sanitize(str(exc), 100)}"
    if not isinstance(data, dict):
        return None, "package.json root must be a JSON object"
    entries: list[tuple[str, str, str, int]] = []
    for section in ("dependencies", "devDependencies"):
        sec = data.get(section, {})
        if isinstance(sec, dict):
            for k, v in sec.items():
                if isinstance(k, str) and isinstance(v, str):
                    entries.append(("npm", norm_pkg(k), v.strip(), 0))
    return entries, None


def audit_root(root: Path, max_files: int) -> tuple[dict[str, object] | None, str | None]:
    manifests = collect_manifests(root, max_files)
    findings: list[dict[str, object]] = []
    injections = 0
    cross_map: dict[tuple[str, str], dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))

    for mpath in manifests:
        rel = sanitize(mpath.relative_to(root).as_posix(), 120)
        text, err = read_manifest(mpath)
        if err or text is None:
            return None, f"{rel}: {err}"
        injections += len(INJECTION_RE.findall(text))

        if mpath.name == "pyproject.toml":
            entries, perr = parse_pyproject(text)
            if perr or entries is None:
                return None, f"{rel}: {perr}"
        elif mpath.name == "package.json":
            entries, perr = parse_package_json(text)
            if perr or entries is None:
                return None, f"{rel}: {perr}"
        else:
            entries = parse_requirements_txt(rel, text)

        seen_in_file: set[str] = set()
        for eco, pkg, spec, lineno in entries:
            if pkg in seen_in_file:
                findings.append({"file": rel, "line": lineno, "rule": "DUPLICATE_DEP", "package": pkg, "spec": sanitize(spec, 60)})
            seen_in_file.add(pkg)
            cross_map[(eco, pkg)][spec].add(rel)

            if spec == "VCS_UNPINNED":
                findings.append({"file": rel, "line": lineno, "rule": "FLOATING_SPEC", "package": pkg, "spec": "unpinned-vcs"})
                continue
            issue = classify_py_spec(spec) if eco == "py" else classify_npm_spec(spec)
            if issue:
                findings.append({"file": rel, "line": lineno, "rule": issue, "package": pkg, "spec": sanitize(spec or "(none)", 60)})

    for (_eco, pkg), spec_files in sorted(cross_map.items()):
        if len(spec_files) > 1:
            detail = ", ".join(f"{sanitize(s or '(none)', 30)} ({','.join(sorted(fs))})" for s, fs in sorted(spec_files.items()))
            findings.append({"file": "multiple", "line": 0, "rule": "CROSS_FILE_CONFLICT", "package": pkg, "spec": sanitize(detail, 120)})

    return (
        {
            "frame": "[UNTRUSTED_MANIFEST_DATA]",
            "manifests_scanned": len(manifests),
            "issue_count": len(findings),
            "findings": findings[:80],
            "injection_patterns_flagged": injections,
        },
        None,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit dependency pinning and cross-file conflicts.")
    parser.add_argument("--root", required=True, help="Repository root directory")
    parser.add_argument("--fail-on-issue", action="store_true", help="Exit 1 if any issue is found")
    parser.add_argument("--max-files", type=int, default=100)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.max_files < 1:
        print("Error: --max-files must be a positive integer.", file=sys.stderr)
        return 2
    root = Path(args.root)
    if not root.is_dir():
        print(f"Error: root directory not found: {root}", file=sys.stderr)
        return 2

    payload, err = audit_root(root, args.max_files)
    if err or payload is None:
        print(f"Error: {err}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(payload))
    else:
        print(payload["frame"])
        print(
            f"manifests={payload['manifests_scanned']} issues={payload['issue_count']} "
            f"injection_patterns_flagged={payload['injection_patterns_flagged']}"
        )
        for item in payload["findings"]:  # type: ignore[union-attr]
            print(f"  [{item['rule']}] {item['file']}:{item['line']} {item['package']} {item['spec']}")
    return 1 if (args.fail_on_issue and int(payload["issue_count"]) > 0) else 0  # type: ignore[arg-type]


if __name__ == "__main__":
    raise SystemExit(main())

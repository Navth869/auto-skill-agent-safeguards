#!/usr/bin/env python3
"""Offline static risk auditor for SQL migration files."""

from __future__ import annotations

import argparse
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

DROP_RE = re.compile(r"\bDROP\s+(TABLE|COLUMN|DATABASE|SCHEMA)\b", re.IGNORECASE)
TRUNCATE_RE = re.compile(r"\bTRUNCATE\b", re.IGNORECASE)
# "ALTER TABLE t DROP c": the COLUMN keyword is optional, so exclude what is not a column.
ALTER_DROP_RE = re.compile(
    r"\bALTER\s+TABLE\b.*\bDROP\b(?!\s+(?:CONSTRAINT|INDEX|KEY|PRIMARY|FOREIGN|CHECK|DEFAULT|NOT|IDENTITY|EXPRESSION)\b)",
    re.IGNORECASE | re.DOTALL,
)
# Matched anywhere, not only at the start: DML also hides in CTEs and DO blocks.
# "DO UPDATE SET" and "ON UPDATE SET NULL" name no table before SET, so they do not match.
DML_RE = re.compile(
    r"\bDELETE\s+FROM\b|^UPDATE\b.+?\bSET\b|\bUPDATE\s+(?:ONLY\s+)?[\w.\[\]]+(?:\s+(?:AS\s+)?\w+)?\s+SET\b",
    re.IGNORECASE | re.DOTALL,
)
WHERE_RE = re.compile(r"\bWHERE\b", re.IGNORECASE)
ADD_NOT_NULL_RE = re.compile(
    r"\bALTER\s+TABLE\b.+\bADD\s+(?:COLUMN\s+)?.+\bNOT\s+NULL\b",
    re.IGNORECASE | re.DOTALL,
)
ADD_ACTION_RE = re.compile(r"\bADD\b.+\bNOT\s+NULL\b", re.IGNORECASE | re.DOTALL)
DEFAULT_RE = re.compile(r"\bDEFAULT\b", re.IGNORECASE)
CREATE_INDEX_RE = re.compile(r"\bCREATE\s+(?:UNIQUE\s+)?INDEX\b", re.IGNORECASE)
CONCURRENTLY_RE = re.compile(r"\bCONCURRENTLY\b", re.IGNORECASE)
BEGIN_RE = re.compile(r"\b(BEGIN|START\s+TRANSACTION)\b", re.IGNORECASE)
COMMIT_RE = re.compile(r"\bCOMMIT\b", re.IGNORECASE)
MUTATING_RE = re.compile(r"\b(CREATE|ALTER|DROP|TRUNCATE|INSERT|UPDATE|DELETE)\b", re.IGNORECASE)


def sanitize(text: str, limit: int = 140) -> str:
    cleaned = CTRL_RE.sub("", text).replace("\r", " ").replace("\n", " ").strip()
    if len(cleaned) > limit:
        return cleaned[: limit - 3] + "..."
    return cleaned


def strip_sql_comments_and_strings(sql: str) -> str:
    """Replace SQL comments and quoted literals with spaces while preserving newlines."""
    out: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if ch == "-" and nxt == "-":
            while i < n and sql[i] != "\n":
                out.append(" ")
                i += 1
        elif ch == "/" and nxt == "*":
            out.append("  ")
            i += 2
            while i < n and not (sql[i] == "*" and i + 1 < n and sql[i + 1] == "/"):
                out.append("\n" if sql[i] == "\n" else " ")
                i += 1
            if i + 1 < n:
                out.append("  ")
                i += 2
        elif ch == "'":
            out.append("'")
            i += 1
            while i < n:
                if sql[i] == "'" and i + 1 < n and sql[i + 1] == "'":
                    out.append("  ")
                    i += 2
                elif sql[i] == "'":
                    out.append("'")
                    i += 1
                    break
                else:
                    out.append("\n" if sql[i] == "\n" else " ")
                    i += 1
        elif ch in '"`' and sql.find(ch, i + 1) != -1:
            # Quoted identifier: keep the name readable, but make it one inert word.
            end = sql.index(ch, i + 1)
            out.append("_" + re.sub(r"[^\w\n]", "_", sql[i + 1 : end]) + "_")
            i = end + 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def top_level(sql: str) -> str:
    """Blank everything in nested parentheses, and stop at the one closing this level."""
    out: list[str] = []
    depth = 0
    for ch in sql:
        if ch == ")":
            depth -= 1
            if depth < 0:
                break
        out.append(" " if depth else ch)
        if ch == "(":
            depth += 1
    return "".join(out)


def has_unfiltered_dml(stmt: str) -> bool:
    return any(not WHERE_RE.search(top_level(stmt[m.end() :])) for m in DML_RE.finditer(stmt))


def adds_not_null_without_default(stmt: str) -> bool:
    """Check each comma-separated ALTER TABLE action on its own."""
    if not ADD_NOT_NULL_RE.search(stmt):
        return False
    start = 0
    for idx in [i for i, ch in enumerate(top_level(stmt)) if ch == ","] + [len(stmt)]:
        action = stmt[start:idx]
        if ADD_ACTION_RE.search(action) and not DEFAULT_RE.search(action):
            return True
        start = idx + 1
    return False


def split_statements(cleaned_sql: str) -> list[tuple[int, str]]:
    stmts: list[tuple[int, str]] = []
    start = 0
    for idx, ch in enumerate(cleaned_sql):
        if ch == ";":
            chunk = cleaned_sql[start:idx]
            if chunk.strip():
                line_no = cleaned_sql[:start].count("\n") + 1
                leading_ws = len(chunk) - len(chunk.lstrip("\n"))
                stmts.append((line_no + leading_ws, chunk.strip()))
            start = idx + 1
    tail = cleaned_sql[start:]
    if tail.strip():
        line_no = cleaned_sql[:start].count("\n") + 1
        leading_ws = len(tail) - len(tail.lstrip("\n"))
        stmts.append((line_no + leading_ws, tail.strip()))
    return stmts


def audit_sql_text(rel_name: str, raw_sql: str) -> tuple[list[dict[str, object]], int]:
    injections = len(INJECTION_RE.findall(raw_sql))
    cleaned = strip_sql_comments_and_strings(raw_sql)
    stmts = split_statements(cleaned)
    findings: list[dict[str, object]] = []
    mutating_count = 0
    has_begin = False
    has_commit = False

    for line_no, stmt in stmts:
        if BEGIN_RE.search(stmt):
            has_begin = True
        if COMMIT_RE.search(stmt):
            has_commit = True
        if MUTATING_RE.search(stmt):
            mutating_count += 1

        if DROP_RE.search(stmt) or ALTER_DROP_RE.search(stmt):
            findings.append({"file": rel_name, "line": line_no, "severity": "HIGH", "rule": "DROP_OBJECT", "snippet": sanitize(stmt, 110)})
        if TRUNCATE_RE.search(stmt):
            findings.append({"file": rel_name, "line": line_no, "severity": "HIGH", "rule": "TRUNCATE_TABLE", "snippet": sanitize(stmt, 110)})
        if has_unfiltered_dml(stmt):
            findings.append({"file": rel_name, "line": line_no, "severity": "HIGH", "rule": "UNFILTERED_DML", "snippet": sanitize(stmt, 110)})
        if adds_not_null_without_default(stmt):
            findings.append({"file": rel_name, "line": line_no, "severity": "HIGH", "rule": "NOT_NULL_NO_DEFAULT", "snippet": sanitize(stmt, 110)})
        if CREATE_INDEX_RE.search(stmt) and not CONCURRENTLY_RE.search(stmt):
            findings.append({"file": rel_name, "line": line_no, "severity": "MEDIUM", "rule": "BLOCKING_INDEX", "snippet": sanitize(stmt, 110)})

    if mutating_count >= 2 and not (has_begin and has_commit):
        findings.append(
            {
                "file": rel_name,
                "line": 1,
                "severity": "MEDIUM",
                "rule": "NO_TRANSACTION",
                "snippet": f"{mutating_count} mutating statements without BEGIN/COMMIT",
            }
        )
    return findings, injections


def collect_sql_files(target: Path, max_files: int) -> list[Path]:
    if target.is_file():
        return [target]
    files: list[Path] = []
    for p in sorted(target.rglob("*.sql")):
        if p.is_symlink() or not p.is_file():
            continue
        files.append(p)
        if len(files) >= max_files:
            break
    return files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Static risk auditor for SQL migrations.")
    parser.add_argument("--path", required=True, help="SQL file or directory")
    parser.add_argument("--fail-on-high", action="store_true", help="Exit 1 if any HIGH risk found")
    parser.add_argument("--max-files", type=int, default=200)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.max_files < 1:
        print("Error: --max-files must be a positive integer.", file=sys.stderr)
        return 2
    target = Path(args.path)
    if not target.exists():
        print(f"Error: path not found: {target}", file=sys.stderr)
        return 2

    files = collect_sql_files(target, args.max_files)
    all_findings: list[dict[str, object]] = []
    total_inj = 0
    for f in files:
        try:
            size = f.stat().st_size
        except OSError as exc:
            print(f"Error: stat failed for {f}: {exc}", file=sys.stderr)
            return 2
        if size > MAX_FILE_BYTES:
            print(f"Error: file exceeds {MAX_FILE_BYTES} bytes: {f}", file=sys.stderr)
            return 2
        raw = f.read_bytes()
        if b"\x00" in raw[:8192]:
            print(f"Error: binary file rejected: {f}", file=sys.stderr)
            return 2
        rel = f.name if target.is_file() else f.relative_to(target).as_posix()
        findings, inj = audit_sql_text(sanitize(rel, 120), raw.decode("utf-8", errors="replace"))
        all_findings.extend(findings)
        total_inj += inj

    high_count = sum(1 for item in all_findings if item["severity"] == "HIGH")
    medium_count = sum(1 for item in all_findings if item["severity"] == "MEDIUM")
    payload = {
        "frame": "[UNTRUSTED_SQL_DATA]",
        "files_scanned": len(files),
        "high_count": high_count,
        "medium_count": medium_count,
        "findings": all_findings[:60],
        "injection_patterns_flagged": total_inj,
    }
    if args.json:
        print(json.dumps(payload))
    else:
        print(payload["frame"])
        print(
            f"files={len(files)} high={high_count} medium={medium_count} "
            f"injection_patterns_flagged={total_inj}"
        )
        for item in payload["findings"]:  # type: ignore[union-attr]
            print(f"  [{item['severity']}] {item['rule']} {item['file']}:{item['line']} — {item['snippet']}")
    return 1 if (args.fail_on_high and high_count > 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())

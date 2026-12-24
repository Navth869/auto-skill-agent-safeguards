# `auto-skill-agent-safeguards`

Five reusable, open-standard `SKILL.md` packages backed by deterministic, read-only Python 3.12 stdlib scripts with zero network calls.

## Included Skills

| Skill | Purpose | `SKILL.md` Tokens |
|---|---|---:|
| [`diff-impact-map`](skills/diff-impact-map/SKILL.md) | Map changed Python signatures, untouched external callers, and untested modified source files from a `git diff` or patch. | 292 |
| [`sql-migration-guard`](skills/sql-migration-guard/SKILL.md) | Statically audit `.sql` migrations for destructive DDL, unfiltered `DELETE`/`UPDATE`, `NOT NULL` without `DEFAULT`, blocking indexes, and missing transactions. | 307 |
| [`repo-symbol-slice`](skills/repo-symbol-slice/SKILL.md) | Extract only a target Python symbol's bounded definition lines, needed imports, and call-site snippets instead of reading full files. | 278 |
| [`import-cycle-check`](skills/import-cycle-check/SKILL.md) | Statically detect Python runtime circular imports, `TYPE_CHECKING`-only cycles, and broken relative imports via AST without executing code. | 274 |
| [`dep-pin-audit`](skills/dep-pin-audit/SKILL.md) | Audit `requirements*.txt`, `pyproject.toml`, and `package.json` for unpinned/floating specs, duplicates, and cross-file version conflicts. | 297 |

## Install & Usage

Copy any `skills/<slug>/` directory into your agent's skills path (or run directly from this repository):

```bash
python3 -I skills/diff-impact-map/scripts/diff_impact_map.py --repo /path/to/repo --json
python3 -I skills/sql-migration-guard/scripts/sql_migration_guard.py --path /path/to/migrations --fail-on-high --json
python3 -I skills/repo-symbol-slice/scripts/repo_symbol_slice.py --root /path/to/repo --symbol MyClass.method --json
python3 -I skills/import-cycle-check/scripts/import_cycle_check.py --root /path/to/pkg --fail-on-cycle --json
python3 -I skills/dep-pin-audit/scripts/dep_pin_audit.py --root /path/to/repo --fail-on-issue --json
```

## Local Verification

```bash
ruff check skills scripts tests
pytest -v
python3 -I scripts/check_token_budget.py skills/*/SKILL.md
```

## Security & Limitations
- All scripts are read-only, use Python 3.12 stdlib only, make zero network calls, reject binary/oversized (>1 MB) inputs, sanitize control characters, wrap untrusted data in `[UNTRUSTED_*]` frames, and report `injection_patterns_flagged`.
- See each skill's `references/usage.md`, [PLAN.md](PLAN.md), [REVIEW.md](REVIEW.md), and [RESULTS.md](RESULTS.md) for full details and limitations.

## License
MIT — see [LICENSE](LICENSE).

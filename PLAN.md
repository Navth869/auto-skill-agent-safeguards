# Plan — `auto-skill-agent-safeguards`

## 1. Discovery & Gap Verification (GitHub Search, 2026-12-23)

All queries were run against the GitHub REST Search API (`gh api search/repositories`). Prior skills (`test-log-triage`, `dataset-profile`, `installed-api-probe`, `reuse-radar`, `thrash-loop-guard`, `fake-green-audit`, `json-skeleton`) and already-covered areas (over-engineering / `DietrichGebert/ponytail`, test-tampering / `SHU0744/ai-dev-skills`, destructive-command guard / `Vikyek/destructive-action-guard`, SKILL.md auditing / `zhangsanfeng368-art/skill-audit-cli`) were excluded up front.

### Verified Gaps (5 Selected — 0 Dedicated `SKILL.md` Packages Each)

| # | Slug | Exact `SKILL.md` Query | `SKILL.md` Hits | Broad Query & Competing Non-`SKILL.md` Repos Inspected |
|---|---|---|---|---|
| 1 | `diff-impact-map` | `SKILL.md diff impact OR blast radius` | **0** | `git diff blast radius OR diff impact map` (1 hit): `XiaoYuTianTian/ripplelens` (MIT, 1★, 2026-11-24, LSP-backed Claude Code plugin, not a stdlib `SKILL.md`). |
| 2 | `sql-migration-guard` | `SKILL.md sql migration OR destructive ddl` | **0** | `sql migration linter destructive ddl` (2 hits): `abubakarsiddique360/SQL-Migration-Linter` (MIT, 1★, 2026-10-28), `hix-pro/migration-guard` (MIT, 0★, 2026-12-15) — standalone CLIs, no `SKILL.md`. |
| 3 | `repo-symbol-slice` | `SKILL.md symbol slice OR ast context` | **0** | `ast symbol slicer context window` (1 hit): `natureco-official/verdandi` (MIT, 1★, 2026-09-05, TypeScript-only context compiler, no `SKILL.md`). |
| 4 | `import-cycle-check` | `SKILL.md circular import OR import cycle` | **0** | `python circular import checker` (3 hits): `yuannuo233/pybound` (NOASSERTION, 1★, 2026-12-14), `gradence100/modcheck-py` (MIT, 0★, 2026-06-02), `gradence100/modcheck` (MIT, 0★, 2026-06-02) — standalone CLIs, no `SKILL.md`. |
| 5 | `dep-pin-audit` | `SKILL.md requirements.txt pyproject.toml unpinned` | **0** | `"SKILL.md" "unpinned" dependency` (2 hits): `lejeprince/skillpin` (MIT, 0★, 2026-12-23 — pins CLI invocations inside `SKILL.md` files, not project manifests); `Shah-Limon/vscode-mcp-guard` (MCP security). |

### Rejected Candidates (Overlap Found During Search)
- **`env-config-drift`**: Rejected because `"SKILL.md" ".env.example"` returned `regret-1029/env-doctor` (MIT, 2026-12-15, "Zero-dependency .env doctor... Ships with an Agent SKILL.md").
- **`docs-link-audit`**: Rejected because `SKILL.md markdown link OR broken links` returned `oh79/agent-context-check` (MIT, 2026-10-21) and `shahvatsalofficial/DocSutra-AI` (Apache-2.0, 2026-11-23).

## 2. File Layout

```text
auto-skill-agent-safeguards/
├── .github/
│   ├── ISSUE_TEMPLATE/bug_report.md
│   └── workflows/ci.yml
├── scripts/check_token_budget.py
├── skills/
│   ├── diff-impact-map/{SKILL.md, scripts/diff_impact_map.py, references/usage.md}
│   ├── sql-migration-guard/{SKILL.md, scripts/sql_migration_guard.py, references/usage.md}
│   ├── repo-symbol-slice/{SKILL.md, scripts/repo_symbol_slice.py, references/usage.md}
│   ├── import-cycle-check/{SKILL.md, scripts/import_cycle_check.py, references/usage.md}
│   └── dep-pin-audit/{SKILL.md, scripts/dep_pin_audit.py, references/usage.md}
├── tests/test_all_skills.py
├── LICENSE
├── PLAN.md
├── REVIEW.md
├── RESULTS.md
└── README.md
```

## 3. Acceptance Criteria & Cost
- **Token budget**: Every `SKILL.md` ≤ 500 total tokens and ≤ 150 body words; typical task added context < 3,000 tokens.
- **Security & hygiene**: Python 3.12 stdlib only, zero network calls, read-only scripts, strict arg validation, binary/oversized rejection, control-char sanitization, `[UNTRUSTED_*]` framing, `injection_patterns_flagged`.
- **Verification**: `ruff check`, `pytest -v` (running scripts via `python3 -I`), token-budget gate, A/B sandbox benchmarks, and 0/3 false activations on negative triggers.
- **Cost**: Hard limit `$0`.

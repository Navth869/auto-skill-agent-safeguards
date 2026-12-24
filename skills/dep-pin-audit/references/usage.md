# dep-pin-audit Usage & Limitations

## Command

```bash
python3 -I skills/dep-pin-audit/scripts/dep_pin_audit.py \
  --root <dir> [--fail-on-issue] [--max-files 100] [--json]
```

## Rules Checked
- `UNPINNED`: Bare package name with no version specifier (e.g., `requests`) or `*` / `latest`.
- `FLOATING_SPEC`: Non-exact range (`>=`, `>`, `~=`, `^`, `~`, `!=`, `<` without `==`) or VCS ref without commit hash.
- `DUPLICATE_DEP`: Same normalized package declared more than once in the same manifest.
- `CROSS_FILE_CONFLICT`: Same normalized package declared with different specifiers across manifests.

## Exit Codes
- `0`: Completed (and zero issues if `--fail-on-issue` is set).
- `1`: One or more issues found when `--fail-on-issue` is set.
- `2`: Invalid arguments, missing root directory, or malformed/binary/oversized manifest.

## Limitations
- Offline manifest syntax check only; does not query PyPI/npm or audit lockfile hashes.
- Covers `requirements*.txt`, `pyproject.toml` (PEP 621 `dependencies` + `optional-dependencies`), and `package.json` (`dependencies` + `devDependencies`).
- Read-only; never installs or upgrades packages.

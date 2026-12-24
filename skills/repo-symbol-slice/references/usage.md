# repo-symbol-slice Usage & Limitations

## Command

```bash
python3 -I skills/repo-symbol-slice/scripts/repo_symbol_slice.py \
  --root <dir> --symbol <name> [--max-lines 80] [--max-callers 20] \
  [--max-files 400] [--json]
```

## Flags
- `--root`: Repository root directory (required).
- `--symbol`: Function name, class name, or `ClassName.method` (required).
- `--max-lines`: Maximum lines returned per definition slice (default: `80`).
- `--max-callers`: Maximum call-site references returned (default: `20`).
- `--max-files`: Maximum `.py` files scanned (default: `400`).
- `--json`: Emit compact JSON instead of concise text.

## Exit Codes
- `0`: Symbol found and sliced.
- `1`: Symbol not found in scanned files.
- `2`: Invalid arguments or missing root directory.

## Limitations
- Python `.py` files only (uses stdlib `ast`).
- Skips binary files, symlinks, files >1 MB, and common cache/venv directories.
- Read-only; never imports or executes target code.

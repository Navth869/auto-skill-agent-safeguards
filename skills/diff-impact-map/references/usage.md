# diff-impact-map Usage & Limitations

## Command

```bash
python3 -I skills/diff-impact-map/scripts/diff_impact_map.py \
  --repo <path> [--base HEAD] [--staged] [--diff-file <patch>] \
  [--max-files 400] [--max-callers 40] [--json]
```

## Flags
- `--repo`: Target repository root directory (required).
- `--base`: Git ref to diff against (default: `HEAD`). Ignored if `--diff-file` is set.
- `--staged`: Diff staged index changes (`git diff --cached`) instead of working tree.
- `--diff-file`: Analyze an existing unified diff file without invoking `git`.
- `--max-files`: Maximum Python files scanned for external callers (default: `400`).
- `--max-callers`: Maximum external caller hits reported (default: `40`).
- `--json`: Emit compact JSON instead of concise text.

## Exit Codes
- `0`: Analysis succeeded.
- `2`: Invalid arguments, missing path, binary/oversized input, or git error.

## Limitations
- Signature comparison uses Python's `ast` module and covers `.py` files only.
- Dynamic attribute dispatch (`getattr`, monkey-patching, `*args` forwarding) is not statically resolved.
- Read-only; never modifies files or runs repository code.

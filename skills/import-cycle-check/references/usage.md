# import-cycle-check Usage & Limitations

## Command

```bash
python3 -I skills/import-cycle-check/scripts/import_cycle_check.py \
  --root <dir> [--fail-on-cycle] [--max-files 500] [--json]
```

## Output Fields
- `runtime_cycles`: Top-level circular import chains (excluding imports inside functions/methods or `if TYPE_CHECKING:` blocks).
- `type_checking_cycles`: Cycles that only exist when `TYPE_CHECKING`-guarded imports are included.
- `broken_relative_imports`: Relative imports (`from .foo import bar`) whose resolved module path does not exist under `--root`.

## Exit Codes
- `0`: Completed (and no runtime cycles or broken relative imports if `--fail-on-cycle` is set).
- `1`: Runtime cycles or broken relative imports found when `--fail-on-cycle` is set.
- `2`: Invalid arguments or missing root directory.

## Limitations
- Static AST analysis only; dynamic `importlib.import_module()` calls and `sys.path` mutations are not resolved.
- Read-only; never executes target Python modules.

# sql-migration-guard Usage & Limitations

## Command

```bash
python3 -I skills/sql-migration-guard/scripts/sql_migration_guard.py \
  --path <file_or_dir> [--fail-on-high] [--max-files 200] [--json]
```

## Rules Checked
- **HIGH `DROP_OBJECT`**: `DROP TABLE`, `DROP COLUMN` (also `ALTER TABLE t DROP c`), `DROP DATABASE`, `DROP SCHEMA`.
- **HIGH `TRUNCATE_TABLE`**: `TRUNCATE [TABLE]`.
- **HIGH `UNFILTERED_DML`**: `DELETE FROM` or `UPDATE ... SET` without its own `WHERE` clause; one in a subquery or outer query does not count. Includes CTEs and `DO` blocks.
- **HIGH `NOT_NULL_NO_DEFAULT`**: `ALTER TABLE ... ADD [COLUMN] ... NOT NULL` without `DEFAULT` in the same action.
- **MEDIUM `BLOCKING_INDEX`**: `CREATE [UNIQUE] INDEX` without `CONCURRENTLY`.
- **MEDIUM `NO_TRANSACTION`**: Multiple DDL/DML statements in a file without `BEGIN`/`START TRANSACTION` and `COMMIT`.

## Exit Codes
- `0`: Completed (and no `HIGH` findings if `--fail-on-high` is set).
- `1`: One or more `HIGH` findings when `--fail-on-high` is set.
- `2`: Invalid arguments, missing path, binary/oversized input.

## Limitations
- Regex/lexer-based SQL scanner; strips comments and string literals before rule matching. Quoted identifiers appear as `_name_` in snippets.
- Not parsed: backslash escapes in strings (`'it\'s'`), and an unpaired quote inside a `$$` body, which can hide later statements.
- Dialect-specific lock nuances (e.g., Postgres `ADD CONSTRAINT ... NOT VALID`) are not exhaustively modeled.
- Read-only; never connects to any database.

# sql-migration-guard Usage & Limitations

## Command

```bash
python3 -I skills/sql-migration-guard/scripts/sql_migration_guard.py \
  --path <file_or_dir> [--fail-on-high] [--max-files 200] [--json]
```

## Rules Checked
- **HIGH `DROP_OBJECT`**: `DROP TABLE`, `DROP COLUMN`, `DROP DATABASE`, `DROP SCHEMA`.
- **HIGH `TRUNCATE_TABLE`**: `TRUNCATE [TABLE]`.
- **HIGH `UNFILTERED_DML`**: `DELETE FROM` or `UPDATE ... SET` without a `WHERE` clause in the same statement.
- **HIGH `NOT_NULL_NO_DEFAULT`**: `ALTER TABLE ... ADD [COLUMN] ... NOT NULL` without `DEFAULT`.
- **MEDIUM `BLOCKING_INDEX`**: `CREATE [UNIQUE] INDEX` without `CONCURRENTLY`.
- **MEDIUM `NO_TRANSACTION`**: Multiple DDL/DML statements in a file without `BEGIN`/`START TRANSACTION` and `COMMIT`.

## Exit Codes
- `0`: Completed (and no `HIGH` findings if `--fail-on-high` is set).
- `1`: One or more `HIGH` findings when `--fail-on-high` is set.
- `2`: Invalid arguments, missing path, binary/oversized input.

## Limitations
- Regex/lexer-based SQL scanner; strips comments and string literals before rule matching.
- Dialect-specific lock nuances (e.g., Postgres `ADD CONSTRAINT ... NOT VALID`) are not exhaustively modeled.
- Read-only; never connects to any database.

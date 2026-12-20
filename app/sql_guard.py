"""Checks that a query is a single, read-only SELECT over known tables before it ever reaches the database.

Generated SQL is never trusted: whether it came from the model, the rule engine or a person editing it, it passes through validate().
"""

from __future__ import annotations

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from app.db import TABLES

MAX_LIMIT = 500

# Statement types that change data or the database itself.
_FORBIDDEN = tuple(
    t
    for t in (
        getattr(exp, n, None)
        for n in ("Insert", "Update", "Delete", "Drop", "Create", "Alter", "Merge", "Command", "Pragma", "Attach", "Detach", "Transaction", "Commit", "Rollback", "Set", "Use", "Copy", "Into")
    )
    if t is not None
)
# SQLite functions that touch the file system or load code.
_FORBIDDEN_FUNCTIONS = {"load_extension", "readfile", "writefile", "edit", "fts3_tokenizer"}


class UnsafeSQL(ValueError):
    """Raised with a message that is safe to show to the user."""


def validate(sql: str, tables: set[str] | frozenset[str] = frozenset(TABLES)) -> str:
    """Return a normalised, limited SELECT, or raise UnsafeSQL explaining why it was refused."""
    sql = (sql or "").strip().rstrip(";").strip()
    if not sql:
        raise UnsafeSQL("The query is empty.")
    if len(sql) > 4000:
        raise UnsafeSQL("The query is too long.")
    try:
        statements = [s for s in sqlglot.parse(sql, read="sqlite") if s is not None]
    except ParseError as e:
        raise UnsafeSQL(f"The query could not be parsed: {str(e).splitlines()[0]}") from None
    if len(statements) != 1:
        raise UnsafeSQL("Only one statement is allowed.")
    root = statements[0]
    if not isinstance(root, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        raise UnsafeSQL("Only SELECT queries are allowed.")

    for node in root.walk():
        if isinstance(node, _FORBIDDEN):
            raise UnsafeSQL(f"{type(node).__name__.upper()} is not allowed: this tool only reads data.")
        if isinstance(node, exp.Func):
            name = (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()
            if name in _FORBIDDEN_FUNCTIONS:
                raise UnsafeSQL(f"The function {name}() is not allowed.")

    cte_names = {cte.alias_or_name.lower() for cte in root.find_all(exp.CTE)}
    for table in root.find_all(exp.Table):
        name = table.name.lower()
        if table.args.get("db") or table.args.get("catalog"):
            raise UnsafeSQL("Schema-qualified table names are not allowed.")
        if name not in tables and name not in cte_names:
            raise UnsafeSQL(f"Unknown table '{table.name}'. Available tables: {', '.join(sorted(tables))}.")

    limit = root.args.get("limit")
    if limit is None:
        root = root.limit(MAX_LIMIT)
    else:
        value = limit.expression if isinstance(limit, exp.Limit) else None
        if not isinstance(value, exp.Literal) or not value.is_int:
            raise UnsafeSQL("LIMIT must be a whole number.")
        if int(value.this) > MAX_LIMIT:
            root = root.limit(MAX_LIMIT)
    return root.sql(dialect="sqlite")

"""Apply numbered SQL migrations once each. Works with any connection that has `execute`."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path


def statements(sql: str) -> list[str]:
    """Split a migration file. Migration files must not contain ';' inside text or comments."""
    without_comments = re.sub(r"--[^\n]*", "", sql)
    return [s.strip() for s in without_comments.split(";") if s.strip()]


def migrate(connection, folder: Path) -> list[str]:
    """Run new migrations in order. Refuse to continue if an applied one was edited."""
    connection.execute("CREATE TABLE IF NOT EXISTS schema_migrations "
                       "(name TEXT PRIMARY KEY, sha256 TEXT NOT NULL)")
    done = dict(connection.execute("SELECT name, sha256 FROM schema_migrations").fetchall())
    applied = []
    for path in sorted(folder.glob("[0-9]*.sql")):
        text = path.read_text(encoding="utf-8")
        digest = hashlib.sha256(text.encode()).hexdigest()
        if path.name in done:
            if done[path.name] != digest:
                raise RuntimeError(f"{path.name} was changed after it was applied. Add a new migration instead.")
            continue
        connection.execute("BEGIN")
        try:
            for statement in statements(text):
                connection.execute(statement)
            connection.execute("INSERT INTO schema_migrations VALUES (?, ?)", (path.name, digest))
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise
        applied.append(path.name)
    return applied

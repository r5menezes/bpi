"""Aplica as migrações SQL em ordem (idempotente).

Uso:  python -m bpi.migrate
"""
from __future__ import annotations

from pathlib import Path

import psycopg

from bpi.db import connect

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


def migrate(conn: psycopg.Connection, directory: Path = MIGRATIONS_DIR) -> list[str]:
    conn.execute(
        "create table if not exists schema_migrations ("
        " version text primary key, applied_at timestamptz not null default now())"
    )
    done = {r["version"] for r in conn.execute("select version from schema_migrations")}
    applied: list[str] = []
    for path in sorted(directory.glob("*.sql")):
        if path.name in done:
            continue
        with conn.transaction():
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute("insert into schema_migrations (version) values (%s)", (path.name,))
        applied.append(path.name)
    return applied


if __name__ == "__main__":
    with connect() as c:
        names = migrate(c)
        print("Migrações aplicadas:", ", ".join(names) if names else "nenhuma (já atualizado)")

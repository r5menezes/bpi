"""Conexão com o Postgres e contexto de workspace (RLS)."""
from __future__ import annotations

import json
import os
import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

_ROLE_RE = re.compile(r"^[a-z_][a-z0-9_]*$")


def database_url() -> str:
    return os.environ.get("BPI_DATABASE_URL", "postgresql://postgres@localhost:5432/bpi")


def connect(url: str | None = None) -> psycopg.Connection:
    """Conexão em autocommit: todo trabalho transacional acontece em blocos explícitos."""
    return psycopg.connect(url or database_url(), row_factory=dict_row, autocommit=True)


def worker_database_url() -> str:
    """URL do worker: papel com BYPASSRLS e acesso a `job` (bpi_worker em produção)."""
    return os.environ.get("BPI_WORKER_DATABASE_URL") or database_url()


def worker_connect(url: str | None = None) -> psycopg.Connection:
    return psycopg.connect(url or worker_database_url(), row_factory=dict_row, autocommit=True)


def _app_role() -> str | None:
    role = os.environ.get("BPI_DB_ROLE", "bpi_app").strip()
    if not role:
        return None
    if not _ROLE_RE.match(role):
        raise ValueError(f"BPI_DB_ROLE inválido: {role!r}")
    return role


@contextmanager
def workspace_tx(conn: psycopg.Connection, workspace_id: uuid.UUID | str) -> Iterator[psycopg.Connection]:
    """Abre uma transação no contexto de um workspace.

    - SET LOCAL ROLE bpi_app: garante que o RLS seja aplicado mesmo se a conexão
      for de um usuário dono das tabelas.
    - app.workspace_id: valor usado pelas políticas de isolamento.
    Ambos valem só até o fim da transação.
    """
    with conn.transaction():
        role = _app_role()
        if role:
            conn.execute(f"set local role {role}")
        conn.execute("select set_config('app.workspace_id', %s, true)", (str(workspace_id),))
        yield conn


def J(obj: Any) -> Jsonb:
    """Adapta objetos Python (com datas/UUIDs) para jsonb."""
    return Jsonb(obj, dumps=lambda o: json.dumps(o, default=str, ensure_ascii=False))

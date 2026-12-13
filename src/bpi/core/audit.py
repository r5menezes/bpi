"""Trilha de auditoria (append-only; UPDATE/DELETE bloqueados no banco)."""
from __future__ import annotations

import uuid
from typing import Any

import psycopg

from bpi.db import J


def log(
    conn: psycopg.Connection,
    workspace_id: uuid.UUID | str,
    actor: str,
    action: str,
    resource: str,
    *,
    before: Any = None,
    after: Any = None,
    ip: str | None = None,
) -> None:
    """Registra um evento. Deve ser chamado dentro de workspace_tx."""
    conn.execute(
        "insert into audit_log (workspace_id, actor, action, resource, before, after, ip)"
        " values (%s, %s, %s, %s, %s, %s, %s)",
        (
            workspace_id,
            actor,
            action,
            resource,
            J(before) if before is not None else None,
            J(after) if after is not None else None,
            ip,
        ),
    )

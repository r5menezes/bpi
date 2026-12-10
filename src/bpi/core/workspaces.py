"""Workspaces, membros e configuração versionada de blueprints."""
from __future__ import annotations

import uuid
from typing import Any

import psycopg

from bpi.core import audit
from bpi.db import J, workspace_tx

ROLES = ("admin", "gestor", "operador", "visualizador")


class Forbidden(Exception):
    """Ação não permitida para o papel do usuário."""


def create_workspace(conn: psycopg.Connection, name: str, timezone: str = "America/Sao_Paulo") -> uuid.UUID:
    ws_id = uuid.uuid4()
    with workspace_tx(conn, ws_id):
        conn.execute("insert into workspace (id, name, timezone) values (%s, %s, %s)", (ws_id, name, timezone))
        audit.log(conn, ws_id, "system", "workspace.created", f"workspace:{ws_id}", after={"name": name})
    return ws_id


def add_member(conn: psycopg.Connection, workspace_id: uuid.UUID, email: str, name: str, role: str) -> uuid.UUID:
    if role not in ROLES:
        raise ValueError(f"Papel inválido: {role}")
    email = email.strip().lower()
    with workspace_tx(conn, workspace_id):
        user_id = conn.execute(
            "select upsert_user(%s, %s) as id", (email, name)
        ).fetchone()["id"]
        conn.execute(
            "insert into membership (workspace_id, user_id, role) values (%s, %s, %s)"
            " on conflict (workspace_id, user_id) do update set role = excluded.role, status = 'ativo'",
            (workspace_id, user_id, role),
        )
        audit.log(conn, workspace_id, "system", "member.upserted", f"user:{user_id}", after={"email": email, "role": role})
    return user_id


def member_role(conn: psycopg.Connection, email: str) -> tuple[uuid.UUID, str] | None:
    """Papel ativo do usuário no workspace do contexto (chamar dentro de workspace_tx).

    A função SQL `member_role` (SECURITY DEFINER) filtra pelo workspace do
    contexto e evita expor `app_user`/`membership` fora da RLS.
    """
    row = conn.execute(
        "select user_id, role from member_role(%s)", (email.strip().lower(),)
    ).fetchone()
    return (row["user_id"], row["role"]) if row else None


def has_role(
    conn: psycopg.Connection, workspace_id: uuid.UUID | str, email: str, allowed: set[str]
) -> bool:
    """True se o usuário tem papel ativo permitido neste workspace."""
    with workspace_tx(conn, workspace_id):
        found = member_role(conn, email)
    return found is not None and found[1] in allowed


def save_config(
    conn: psycopg.Connection,
    workspace_id: uuid.UUID,
    blueprint_id: str,
    params: dict[str, Any],
    *,
    approver_roles: list[str] | None = None,
    actor: str = "system",
) -> uuid.UUID:
    """Cria uma NOVA versão da configuração (versões antigas ficam para auditoria)."""
    policy = {"required": True, "approver_roles": approver_roles or ["admin", "gestor"]}
    with workspace_tx(conn, workspace_id):
        conn.execute(
            "select pg_advisory_xact_lock(hashtext(%s))",
            (f"{workspace_id}|{blueprint_id}",),
        )
        version = conn.execute(
            "select coalesce(max(version), 0) + 1 as v from blueprint_config where blueprint_id = %s",
            (blueprint_id,),
        ).fetchone()["v"]
        cfg_id = conn.execute(
            "insert into blueprint_config (workspace_id, blueprint_id, version, params, approval_policy)"
            " values (%s, %s, %s, %s, %s) returning id",
            (workspace_id, blueprint_id, version, J(params), J(policy)),
        ).fetchone()["id"]
        audit.log(
            conn, workspace_id, actor, "blueprint_config.saved", f"blueprint_config:{cfg_id}",
            after={"blueprint": blueprint_id, "version": version},
        )
    return cfg_id

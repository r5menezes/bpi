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
            "insert into app_user (email, name) values (%s, %s)"
            " on conflict (email) do update set name = excluded.name returning id",
            (email, name),
        ).fetchone()["id"]
        conn.execute(
            "insert into membership (workspace_id, user_id, role) values (%s, %s, %s)"
            " on conflict (workspace_id, user_id) do update set role = excluded.role, status = 'ativo'",
            (workspace_id, user_id, role),
        )
        audit.log(conn, workspace_id, "system", "member.upserted", f"user:{user_id}", after={"email": email, "role": role})
    return user_id


def member_role(conn: psycopg.Connection, email: str) -> tuple[uuid.UUID, str] | None:
    """Papel ativo do usuário no workspace do contexto (chamar dentro de workspace_tx)."""
    row = conn.execute(
        "select u.id, m.role from membership m join app_user u on u.id = m.user_id"
        " where u.email = %s and m.status = 'ativo'",
        (email.strip().lower(),),
    ).fetchone()
    return (row["id"], row["role"]) if row else None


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

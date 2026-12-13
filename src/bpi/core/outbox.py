"""Outbox de mensagens: tudo que sai da plataforma passa por aqui.

No MVP o envio real (provedor transacional) é feito por um despachante separado,
que lê mensagens 'queued'. Assim nenhuma regra de negócio dispara envio direto.
"""
from __future__ import annotations

import uuid

import psycopg


def queue_message(
    conn: psycopg.Connection,
    workspace_id: uuid.UUID | str,
    recipient: str,
    subject: str,
    body: str,
    *,
    channel: str = "email",
    related_run: uuid.UUID | str | None = None,
    attachment: tuple[str, str] | None = None,   # (nome do arquivo, HTML)
) -> uuid.UUID:
    name, html = attachment or (None, None)
    row = conn.execute(
        "insert into outbox_message (workspace_id, channel, recipient, subject, body, related_run,"
        " attachment_name, attachment_html) values (%s, %s, %s, %s, %s, %s, %s, %s) returning id",
        (workspace_id, channel, recipient, subject, body, related_run, name, html),
    ).fetchone()
    return row["id"]

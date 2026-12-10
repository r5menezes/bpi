"""Despachante do outbox: entrega as mensagens pelos conectores de cada canal.

- Roda no worker (papel com BYPASSRLS): atende todos os workspaces.
- Reivindica em lote com SKIP LOCKED (vários workers não pegam a mesma mensagem) e
  envia FORA de transação; o resultado é gravado depois.
- Entrega "pelo menos uma vez": se o processo morrer entre enviar e gravar, a mensagem
  volta para a fila após `STALE_SENDING` e pode sair duplicada (o Message-ID é estável).
- Falha temporária: nova tentativa com backoff (1, 2, 4, 8, 16 min...). Falha
  definitiva (`PermanentError`) ou tentativas esgotadas: 'failed'.
- Só canais com conector configurado são reivindicados; mensagens que ficam velhas na
  fila (ex.: canal sem conector) expiram, para não chegar um lembrete de semanas atrás.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta
from typing import Any

import psycopg

from bpi.channels import Connector, OutboundMessage, PermanentError

log = logging.getLogger("bpi.dispatcher")

MAX_ATTEMPTS = 6
STALE_SENDING = timedelta(minutes=10)


def max_age() -> timedelta:
    return timedelta(hours=float(os.environ.get("BPI_OUTBOX_MAX_AGE_HOURS", "72")))


def claim(conn: psycopg.Connection, channels: list[str], now: datetime, limit: int = 20) -> list[dict[str, Any]]:
    if not channels:
        return []
    with conn.transaction():
        return conn.execute(
            """
            update outbox_message
               set status = 'sending', locked_at = %(now)s, attempts = attempts + 1
             where id in (
                   select id from outbox_message
                    where status = 'queued' and next_attempt_at <= %(now)s and channel = any(%(ch)s)
                    order by next_attempt_at, created_at
                    for update skip locked
                    limit %(n)s)
            returning *
            """,
            {"now": now, "ch": channels, "n": limit},
        ).fetchall()


def _mark_sent(conn: psycopg.Connection, msg_id: Any, now: datetime, ref: str | None) -> None:
    conn.execute(
        "update outbox_message set status = 'sent', sent_at = %s, locked_at = null, last_error = null,"
        " provider_ref = %s where id = %s",
        (now, ref, msg_id),
    )


def _mark_failed(conn: psycopg.Connection, row: dict[str, Any], error: str, now: datetime, permanent: bool) -> str:
    if permanent or row["attempts"] >= MAX_ATTEMPTS:
        conn.execute(
            "update outbox_message set status = 'failed', locked_at = null, last_error = %s where id = %s",
            (error[:2000], row["id"]),
        )
        return "failed"
    retry_at = now + timedelta(minutes=2 ** (row["attempts"] - 1))
    conn.execute(
        "update outbox_message set status = 'queued', locked_at = null, last_error = %s, next_attempt_at = %s"
        " where id = %s",
        (error[:2000], retry_at, row["id"]),
    )
    return "queued"


def housekeeping(conn: psycopg.Connection, now: datetime) -> dict[str, int]:
    """Devolve à fila envios travados e expira mensagens velhas demais."""
    stale = conn.execute(
        "update outbox_message set status = 'queued', locked_at = null"
        " where status = 'sending' and locked_at < %s",
        (now - STALE_SENDING,),
    ).rowcount
    expired = conn.execute(
        "update outbox_message set status = 'failed', last_error = 'expirada: ficou na fila por tempo demais'"
        " where status = 'queued' and created_at < %s",
        (now - max_age(),),
    ).rowcount
    return {"stale": stale, "expired": expired}


def dispatch_once(
    conn: psycopg.Connection, connectors: dict[str, Connector], now: datetime, limit: int = 20
) -> dict[str, int]:
    """Envia um lote. Devolve contagens {'sent', 'retry', 'failed'}."""
    counts = {"sent": 0, "retry": 0, "failed": 0}
    for row in claim(conn, list(connectors), now, limit):
        msg = OutboundMessage(
            id=str(row["id"]), workspace_id=str(row["workspace_id"]), channel=row["channel"],
            recipient=row["recipient"], subject=row["subject"], body=row["body"],
            attachment_name=row["attachment_name"], attachment_html=row["attachment_html"],
        )
        try:
            ref = connectors[row["channel"]].send(msg)
        except PermanentError as exc:
            _mark_failed(conn, row, f"definitivo: {exc}", now, permanent=True)
            counts["failed"] += 1
            log.warning("mensagem %s (%s) falhou de vez: %s", row["id"], row["channel"], exc)
        except Exception as exc:  # noqa: BLE001 — qualquer outra falha é temporária
            status = _mark_failed(conn, row, f"{type(exc).__name__}: {exc}", now, permanent=False)
            counts["retry" if status == "queued" else "failed"] += 1
            log.warning("mensagem %s (%s) falhou -> %s: %s", row["id"], row["channel"], status, exc)
        else:
            _mark_sent(conn, row["id"], now, ref)
            counts["sent"] += 1
    return counts

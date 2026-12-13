"""Fila de jobs no Postgres (FOR UPDATE SKIP LOCKED), com retry exponencial e dead-letter."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

import psycopg

from bpi.db import J


def enqueue(
    conn: psycopg.Connection,
    workspace_id: uuid.UUID | str | None,
    kind: str,
    payload: dict[str, Any],
    run_at: datetime,
    *,
    dedupe_key: str | None = None,
    max_attempts: int = 5,
) -> int | None:
    """Agenda um job. Com dedupe_key repetida, não cria duplicata (retorna None).

    Usa `enqueue_job` (SECURITY DEFINER): a aplicação não recebe acesso direto à
    tabela `job`; o worker é o único papel que a lê.
    """
    row = conn.execute(
        "select enqueue_job(%s, %s, %s, %s, %s, %s) as id",
        (workspace_id, kind, J(payload), run_at, dedupe_key, max_attempts),
    ).fetchone()
    return row["id"] if row else None


def claim(conn: psycopg.Connection, worker_id: str, now: datetime) -> dict[str, Any] | None:
    """Reivindica o próximo job pronto. Workers concorrentes nunca pegam o mesmo job."""
    with conn.transaction():
        return conn.execute(
            """
            update job
               set status = 'running', locked_at = %(now)s, locked_by = %(w)s, attempts = attempts + 1
             where id = (
                   select id from job
                    where status = 'queued' and run_at <= %(now)s
                    order by run_at, id
                    for update skip locked
                    limit 1)
            returning *
            """,
            {"now": now, "w": worker_id},
        ).fetchone()


def complete(conn: psycopg.Connection, job_id: int) -> None:
    conn.execute("update job set status = 'done', locked_at = null, last_error = null where id = %s", (job_id,))


def fail(conn: psycopg.Connection, job: dict[str, Any], error: str, now: datetime) -> str:
    """Reagenda com backoff (2^tentativas minutos) ou move para 'dead'. Retorna o novo status."""
    if job["attempts"] >= job["max_attempts"]:
        conn.execute(
            "update job set status = 'dead', locked_at = null, last_error = %s where id = %s",
            (error[:2000], job["id"]),
        )
        return "dead"
    retry_at = now + timedelta(minutes=2 ** job["attempts"])
    conn.execute(
        "update job set status = 'queued', run_at = %s, locked_at = null, last_error = %s where id = %s",
        (retry_at, error[:2000], job["id"]),
    )
    return "queued"


def recover_stale(conn: psycopg.Connection, now: datetime, timeout: timedelta = timedelta(minutes=15)) -> int:
    """Devolve à fila jobs travados por um worker que morreu."""
    cur = conn.execute(
        "update job set status = 'queued', locked_at = null, locked_by = null"
        " where status = 'running' and locked_at < %s",
        (now - timeout,),
    )
    return cur.rowcount

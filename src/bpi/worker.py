"""Worker: agenda rodadas semanais e executa jobs da fila.

Uso:  python -m bpi.worker
Observação: o worker lê configurações de todos os workspaces (operação de sistema).
Em produção, conecte com um papel que tenha BYPASSRLS apenas para essas consultas,
ou com o dono das tabelas; o trabalho de cada job roda sempre em workspace_tx (RLS).
"""
from __future__ import annotations

import logging
import os
import socket
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import psycopg

from bpi.blueprints.weekly_report import logic as WL
from bpi.blueprints.weekly_report import service as weekly
from bpi.core import queue
from bpi.db import connect

log = logging.getLogger("bpi.worker")

HANDLERS = {**weekly.JOB_HANDLERS}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def tick_schedules(conn: psycopg.Connection, now: datetime) -> int:
    """Abre a rodada da semana corrente de cada workspace com o blueprint ativo (idempotente).

    Se o prazo desta semana já passou (ex.: workspace criado no sábado), espera a próxima semana.
    """
    rows = conn.execute(
        """
        select c.workspace_id, c.params, w.timezone
          from blueprint_config c join workspace w on w.id = c.workspace_id
         where c.blueprint_id = %s and c.enabled
           and c.version = (select max(version) from blueprint_config c2
                             where c2.workspace_id = c.workspace_id and c2.blueprint_id = c.blueprint_id)
        """,
        (WL.BLUEPRINT_ID,),
    ).fetchall()
    started = 0
    for r in rows:
        local_now = now.astimezone(ZoneInfo(r["timezone"]))
        week_start = WL.week_start_of(local_now.date())
        params = WL.WeeklyParams.model_validate(r["params"])
        if now >= WL.build_schedule(week_start, r["timezone"], params).deadline_at:
            continue
        weekly.start_cycle(conn, r["workspace_id"], week_start)
        started += 1
    return started


def run_once(conn: psycopg.Connection, now: datetime, worker_id: str = "worker") -> bool:
    """Executa um job pronto. Retorna False se a fila estiver vazia."""
    job = queue.claim(conn, worker_id, now)
    if job is None:
        return False
    handler = HANDLERS.get(job["kind"])
    try:
        if handler is None:
            raise RuntimeError(f"Tipo de job desconhecido: {job['kind']}")
        handler(conn, job["workspace_id"], job["payload"], now)
        queue.complete(conn, job["id"])
    except Exception as exc:  # noqa: BLE001 — qualquer falha vai para retry/DLQ
        status = queue.fail(conn, job, f"{type(exc).__name__}: {exc}", now)
        log.warning("job %s (%s) falhou -> %s: %s", job["id"], job["kind"], status, exc)
    return True


def main() -> None:
    logging.basicConfig(level=os.environ.get("BPI_LOG_LEVEL", "INFO"))
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    with connect() as conn:
        last_tick = 0.0
        while True:
            now = utcnow()
            if time.monotonic() - last_tick > 60:
                queue.recover_stale(conn, now)
                tick_schedules(conn, now)
                last_tick = time.monotonic()
            while run_once(conn, utcnow(), worker_id):
                pass
            time.sleep(5)


if __name__ == "__main__":
    main()

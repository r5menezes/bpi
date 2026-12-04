"""Worker: agenda rodadas semanais e executa jobs da fila.

Uso:  python -m bpi.worker
Também despacha o outbox pelos conectores configurados em BPI_CHANNELS.
Observação: o worker lê configurações de todos os workspaces (operação de sistema).
Em produção, use `BPI_WORKER_DATABASE_URL` com o papel `bpi_worker` (BYPASSRLS e
acesso a `job`); o trabalho de cada job roda sempre em workspace_tx (SET ROLE bpi_app).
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
from bpi.channels import connectors_from_env
from bpi.core import dispatcher, queue
from bpi.db import worker_connect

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
        # Um workspace com configuração inválida não pode derrubar o agendador.
        try:
            local_now = now.astimezone(ZoneInfo(r["timezone"]))
            week_start = WL.week_start_of(local_now.date())
            params = WL.WeeklyParams.model_validate(r["params"])
            if now >= WL.build_schedule(week_start, r["timezone"], params).deadline_at:
                continue
            weekly.start_cycle(conn, r["workspace_id"], week_start)
            started += 1
        except Exception:  # noqa: BLE001
            log.exception("falha ao agendar workspace %s", r["workspace_id"])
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
    with worker_connect() as conn:
        priv = conn.execute(
            "select rolsuper or rolbypassrls as ok from pg_roles where rolname = current_user"
        ).fetchone()
        if not priv or not priv["ok"]:
            raise SystemExit(
                "O worker precisa de um papel com BYPASSRLS (ex.: bpi_worker como LOGIN). "
                "Configure BPI_WORKER_DATABASE_URL."
            )
        connectors = connectors_from_env()
        log.info("canais com conector: %s", ", ".join(f"{c}={k.name}" for c, k in connectors.items()) or "nenhum")
        last_tick = 0.0
        while True:
            now = utcnow()
            if time.monotonic() - last_tick > 60:
                try:
                    queue.recover_stale(conn, now)
                    dispatcher.housekeeping(conn, now)
                    tick_schedules(conn, now)
                except Exception:  # noqa: BLE001 — o loop do worker não pode morrer
                    log.exception("falha no tick do worker")
                last_tick = time.monotonic()
            while run_once(conn, utcnow(), worker_id):
                pass
            try:
                while sum(dispatcher.dispatch_once(conn, connectors, utcnow()).values()):
                    pass
            except Exception:  # noqa: BLE001
                log.exception("falha no despachante")
            time.sleep(5)


if __name__ == "__main__":
    main()

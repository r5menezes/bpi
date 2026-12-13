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

from bpi.blueprints.contracts import service as contracts
from bpi.blueprints.campaign import service as campaign
from bpi.blueprints.weekly_report import logic as WL
from bpi.blueprints.weekly_report import service as weekly
from bpi.channels import connectors_from_env
from bpi.core import dispatcher, queue
from bpi.db import worker_connect
from bpi.web import auth

log = logging.getLogger("bpi.worker")

HANDLERS = {**weekly.JOB_HANDLERS, **contracts.JOB_HANDLERS, **campaign.JOB_HANDLERS}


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
    try:
        started += contracts.tick_schedules(conn, now)
    except Exception:  # noqa: BLE001
        log.exception("falha ao agendar contratos e pagamentos")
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


RECONNECT_DELAY = 10  # segundos entre tentativas de reconectar ao banco
TICK_INTERVAL = 60    # segundos entre ticks (agendador + manutenção)


def _guard(conn: psycopg.Connection, what: str) -> None:
    """Chamado dentro de `except`: registra a falha; conexão quebrada sobe para reconectar."""
    if conn.broken or conn.closed:
        raise
    log.exception("falha no %s", what)


def housekeeping(conn: psycopg.Connection, now: datetime) -> None:
    """Manutenção periódica: jobs travados, outbox, sessões e tentativas de login antigas."""
    queue.recover_stale(conn, now)
    dispatcher.housekeeping(conn, now)
    auth.purge_expired_sessions(conn)
    auth.purge_old_login_attempts(conn)


def cycle(
    conn: psycopg.Connection, connectors: dict, worker_id: str, last_tick: float, now: datetime
) -> float:
    """Uma volta do laço do worker. Devolve o instante (monotônico) do último tick.

    Falha de um job, do tick ou do despachante é registrada e o laço segue; conexão
    quebrada (banco reiniciou, rede caiu) sobe como `psycopg.OperationalError`.
    """
    if time.monotonic() - last_tick > TICK_INTERVAL:
        try:
            housekeeping(conn, now)
            tick_schedules(conn, now)
        except Exception:  # noqa: BLE001
            _guard(conn, "tick do worker")
        last_tick = time.monotonic()
    try:
        while run_once(conn, utcnow(), worker_id):
            pass
    except Exception:  # noqa: BLE001
        _guard(conn, "executor de jobs")
    try:
        while sum(dispatcher.dispatch_once(conn, connectors, utcnow()).values()):
            pass
    except Exception:  # noqa: BLE001
        _guard(conn, "despachante")
    return last_tick


def _check_privileges(conn: psycopg.Connection) -> None:
    priv = conn.execute(
        "select rolsuper or rolbypassrls as ok from pg_roles where rolname = current_user"
    ).fetchone()
    if not priv or not priv["ok"]:
        raise SystemExit(
            "O worker precisa de um papel com BYPASSRLS (ex.: bpi_worker como LOGIN). "
            "Configure BPI_WORKER_DATABASE_URL."
        )


def main() -> None:
    logging.basicConfig(level=os.environ.get("BPI_LOG_LEVEL", "INFO"))
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    connectors = connectors_from_env()
    log.info("canais com conector: %s", ", ".join(f"{c}={k.name}" for c, k in connectors.items()) or "nenhum")
    last_tick = 0.0
    while True:  # reconecta se o banco cair; só um papel sem BYPASSRLS encerra o worker
        try:
            with worker_connect() as conn:
                _check_privileges(conn)
                while True:
                    last_tick = cycle(conn, connectors, worker_id, last_tick, utcnow())
                    time.sleep(5)
        except (psycopg.OperationalError, psycopg.InterfaceError):
            log.exception("conexão com o banco perdida; nova tentativa em %ss", RECONNECT_DELAY)
            time.sleep(RECONNECT_DELAY)


if __name__ == "__main__":
    main()

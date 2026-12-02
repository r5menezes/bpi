"""Isolamento por workspace (RLS), auditoria imutável e fila de jobs."""
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from bpi.core import audit, queue
from bpi.core.workspaces import create_workspace
from bpi.db import workspace_tx

T0 = datetime(2026, 11, 27, 11, 0, tzinfo=timezone.utc)


def test_workspace_nao_enxerga_outro(conn):
    a = create_workspace(conn, "A")
    b = create_workspace(conn, "B")
    with workspace_tx(conn, a):
        assert [r["name"] for r in conn.execute("select name from workspace")] == ["A"]
        assert all(r["workspace_id"] == a for r in conn.execute("select workspace_id from audit_log"))
    with workspace_tx(conn, b):
        assert conn.execute("select count(*) as n from audit_log").fetchone()["n"] == 1


def test_nao_grava_em_outro_workspace(conn):
    a = create_workspace(conn, "A")
    b = create_workspace(conn, "B")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with workspace_tx(conn, a):
            audit.log(conn, b, "intruso", "x", "y")


def test_sem_contexto_nao_ve_nada(conn):
    create_workspace(conn, "A")
    with conn.transaction():
        conn.execute("set local role bpi_app")
        assert conn.execute("select count(*) as n from workspace").fetchone()["n"] == 0


def test_auditoria_imutavel(conn):
    a = create_workspace(conn, "A")
    # Camada 1: o papel da aplicação não tem UPDATE/DELETE na auditoria.
    for sql in ("update audit_log set actor = 'x'", "delete from audit_log"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with workspace_tx(conn, a):
                conn.execute(sql)
    # Camada 2: nem o dono das tabelas altera (gatilho), salvo expurgo controlado.
    for sql in ("update audit_log set actor = 'x'", "delete from audit_log"):
        with pytest.raises(psycopg.errors.RaiseException):
            with conn.transaction():
                conn.execute(sql)
    with conn.transaction():
        conn.execute("set local bpi.allow_purge = 'on'")
        assert conn.execute("delete from audit_log").rowcount == 1


def test_fila_ordem_dedupe_backoff_e_dlq(conn):
    a = create_workspace(conn, "A")
    with workspace_tx(conn, a):
        assert queue.enqueue(conn, a, "k", {"n": 1}, T0, dedupe_key="j1", max_attempts=2)
        assert queue.enqueue(conn, a, "k", {"n": 1}, T0, dedupe_key="j1") is None  # duplicado
        queue.enqueue(conn, a, "k", {"n": 2}, T0 + timedelta(minutes=1), dedupe_key="j2")

    assert queue.claim(conn, "w", T0 - timedelta(seconds=1)) is None       # nada pronto ainda
    j1 = queue.claim(conn, "w1", T0 + timedelta(minutes=5))
    j2 = queue.claim(conn, "w2", T0 + timedelta(minutes=5))                # outro worker pega o próximo
    assert (j1["payload"]["n"], j2["payload"]["n"]) == (1, 2)
    assert queue.claim(conn, "w3", T0 + timedelta(minutes=5)) is None

    assert queue.fail(conn, j1, "erro 1", T0) == "queued"                   # 1ª falha: retry em 2 min
    assert queue.claim(conn, "w1", T0 + timedelta(minutes=1)) is None
    j1 = queue.claim(conn, "w1", T0 + timedelta(minutes=2))
    assert queue.fail(conn, j1, "erro 2", T0) == "dead"                     # max_attempts=2 -> DLQ

    queue.complete(conn, j2["id"])
    states = {r["dedupe_key"]: r["status"] for r in conn.execute("select dedupe_key, status from job")}
    assert states == {"j1": "dead", "j2": "done"}


def test_recupera_job_travado(conn):
    a = create_workspace(conn, "A")
    with workspace_tx(conn, a):
        queue.enqueue(conn, a, "k", {}, T0, dedupe_key="x")
    assert queue.claim(conn, "morto", T0)
    assert queue.recover_stale(conn, T0 + timedelta(minutes=16)) == 1
    assert queue.claim(conn, "vivo", T0 + timedelta(minutes=16))

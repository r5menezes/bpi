"""Laço do worker: falhas não o derrubam; conexão quebrada sobe para reconectar."""

import psycopg
import pytest

from bpi import worker
from bpi.db import connect
from bpi.web import auth
from conftest import sp

NOW = sp(11, 9)


def test_falha_no_tick_nao_derruba_o_laco(conn, monkeypatch):
    def boom(*a):
        raise RuntimeError("config quebrada")

    monkeypatch.setattr(worker, "tick_schedules", boom)
    last = worker.cycle(conn, {}, "w", 0.0, NOW)  # não levanta
    assert last > 0


def test_conexao_quebrada_sobe_para_reconectar(conn):
    dsn = conn.info.dsn
    other = connect(dsn)
    pid = other.info.backend_pid
    conn.execute("select pg_terminate_backend(%s)", (pid,))  # simula o banco derrubando a conexão
    with pytest.raises(psycopg.OperationalError):
        worker.cycle(other, {}, "w", 0.0, NOW)
    other.close()


def test_housekeeping_limpa_sessoes_e_tentativas_antigas(conn, workspace):
    uid = conn.execute("select id from app_user where email = 'luiza@exemplo.com.br'").fetchone()["id"]
    auth.create_session(conn, uid)
    conn.execute("update user_session set expires_at = now() - interval '1 minute'")
    auth.record_login_attempt(conn, "luiza@exemplo.com.br", "10.0.0.1", False)
    auth.record_login_attempt(conn, "maria@exemplo.com.br", "10.0.0.1", False)
    conn.execute("update login_attempt set at = now() - interval '2 days'"
                 " where email = 'maria@exemplo.com.br'")

    worker.housekeeping(conn, NOW)

    assert conn.execute("select count(*) as n from user_session").fetchone()["n"] == 0
    left = [r["email"] for r in conn.execute("select email from login_attempt")]
    assert left == ["luiza@exemplo.com.br"]

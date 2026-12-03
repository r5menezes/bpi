"""Rotas web: check-in pelo link, painel e aprovação."""
import pytest
from fastapi.testclient import TestClient

from bpi import worker
from bpi.blueprints.weekly_report import service as weekly
from bpi.web import app as web
from conftest import sp


@pytest.fixture
def client(conn, workspace, monkeypatch):
    monkeypatch.setenv("BPI_DEV_AUTH", "1")
    web.app.dependency_overrides[web.get_conn] = lambda: conn
    yield TestClient(web.app)
    web.app.dependency_overrides.clear()


def test_fluxo_web(client, conn, workspace):
    worker.tick_schedules(conn, sp(23, 10))
    token = conn.execute("select token from checkin_request where participant_name = 'Priya'").fetchone()["token"]

    r = client.get(f"/c/{token}")
    assert r.status_code == 200 and "O que você entregou nesta semana?" in r.text

    r = client.post(f"/c/{token}", data={"answer_0": "Fechei 2 contratos.", "answer_1": "Renovação X.",
                                         "answer_2": "", "attention_item": "Termos da renovação"})
    assert r.status_code == 200 and "Recebido" in r.text
    assert client.get("/c/token-invalido").status_code == 404

    assert "Nenhuma semana aprovada" in client.get(f"/w/{workspace}/board", headers={"X-User-Email": "gestor@exemplo.com.br"}).text
    r = client.get(f"/w/{workspace}/approvals", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/login?next=/w/{workspace}/approvals"

    weekly.compile_cycle(conn, workspace, conn.execute("select id from workflow_run").fetchone()["id"], sp(30, 8))
    page = client.get(f"/w/{workspace}/approvals", headers={"X-User-Email": "gestor@exemplo.com.br"})
    assert "Termos da renovação" in page.text or "1 precisam de decisão" in page.text
    appr_id = weekly.pending_approvals(conn, workspace)[0]["id"]

    r = client.post(f"/w/{workspace}/approvals/{appr_id}", data={"decision": "approve"},
                    headers={"X-User-Email": "operador@exemplo.com.br"}, follow_redirects=False)
    assert r.status_code == 403

    r = client.post(f"/w/{workspace}/approvals/{appr_id}", data={"decision": "approve"},
                    headers={"X-User-Email": "gestor@exemplo.com.br"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("/board")

    board = client.get(f"/w/{workspace}/board", headers={"X-User-Email": "gestor@exemplo.com.br"}).text
    assert "Fechei 2 contratos." in board and "Precisa de decisão" in board and "1 de 4" in board


def test_sem_dev_auth_aprovacao_bloqueada(client, workspace, monkeypatch):
    monkeypatch.delenv("BPI_DEV_AUTH")
    r = client.get(f"/w/{workspace}/approvals", headers={"X-User-Email": "gestor@exemplo.com.br"},
                   follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login?next=")
    assert client.get("/dev/login", params={"email": "x@y.com"}).status_code == 404

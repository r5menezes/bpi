"""Login local, sessão, CSRF e isolamento entre workspaces."""
import re

import pytest
from fastapi.testclient import TestClient

from bpi.core.workspaces import add_member, create_workspace
from bpi.db import workspace_tx
from bpi.web import app as web
from bpi.web import auth
from conftest import sp

PASSWORD = "senha-forte-123"


@pytest.fixture
def client(conn):
    web.app.dependency_overrides[web.get_conn] = lambda: conn
    yield TestClient(web.app)
    web.app.dependency_overrides.clear()


def _csrf(html: str) -> str:
    found = re.search(r'name="_csrf" value="([^"]+)"', html)
    assert found, "formulário sem token CSRF"
    return found.group(1)


def test_login_sessao_csrf_e_logout(client, conn, workspace):
    auth.set_password(conn, "gestor@exemplo.com.br", PASSWORD)

    assert client.get("/login").status_code == 200
    bad = client.post("/login", data={"email": "gestor@exemplo.com.br", "password": "errada"})
    assert bad.status_code == 401 and "inválidos" in bad.text

    ok = client.post(
        "/login",
        data={"email": "gestor@exemplo.com.br", "password": PASSWORD, "next": "/w/x"},
        follow_redirects=False,
    )
    assert ok.status_code == 303 and ok.headers["location"] == "/w/x"
    assert auth.SESSION_COOKIE in ok.cookies

    page = client.get(f"/w/{workspace}/approvals")
    assert page.status_code == 200
    csrf = _csrf(page.text)

    # Sem CSRF (ou com token errado) a decisão é recusada antes de qualquer escrita.
    denied = client.post(
        f"/w/{workspace}/approvals/{'0' * 8}-0000-0000-0000-{'0' * 12}",
        data={"decision": "approve"},
    )
    assert denied.status_code == 403
    denied = client.post(
        f"/w/{workspace}/approvals/{'0' * 8}-0000-0000-0000-{'0' * 12}",
        data={"decision": "approve", "_csrf": "errado"},
    )
    assert denied.status_code == 403

    # Com CSRF válido, chega na regra de negócio (aprovação inexistente).
    passed = client.post(
        f"/w/{workspace}/approvals/{'0' * 8}-0000-0000-0000-{'0' * 12}",
        data={"decision": "approve", "_csrf": csrf},
    )
    assert passed.status_code == 404

    out = client.post("/logout", data={"_csrf": csrf}, follow_redirects=False)
    assert out.status_code == 303
    assert client.get(f"/w/{workspace}/approvals").status_code == 401


def test_next_nao_permite_redirect_externo():
    assert web._safe_next("//evil.com") == "/health"
    assert web._safe_next("https://evil.com") == "/health"
    assert web._safe_next("/w/123/approvals") == "/w/123/approvals"


def test_usuario_de_outro_workspace_recebe_403(client, conn, workspace):
    auth.set_password(conn, "gestor@exemplo.com.br", PASSWORD)
    outro = create_workspace(conn, "Outra Empresa")
    add_member(conn, outro, "outra@exemplo.com.br", "Outra", "gestor")
    auth.set_password(conn, "outra@exemplo.com.br", PASSWORD)

    client.post("/login", data={"email": "gestor@exemplo.com.br", "password": PASSWORD})
    assert client.get(f"/w/{workspace}/approvals").status_code == 200
    assert client.get(f"/w/{outro}/approvals").status_code == 403


def test_bpi_app_nao_le_app_user_nem_job(conn, workspace):
    import psycopg

    for sql in ("select * from app_user", "select * from job"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with workspace_tx(conn, workspace):
                conn.execute(sql)


def test_worker_enxerga_job_mas_app_nao(conn, workspace):
    from bpi.core import queue

    with workspace_tx(conn, workspace):
        queue.enqueue(conn, workspace, "k", {}, sp(23, 9), dedupe_key="auth-test")
    with conn.transaction():
        conn.execute("set local role bpi_worker")
        assert conn.execute("select count(*) as n from job").fetchone()["n"] == 1

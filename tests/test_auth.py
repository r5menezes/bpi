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
    auth.set_password(conn, "luiza@exemplo.com.br", PASSWORD)

    assert client.get("/login").status_code == 200
    bad = client.post("/login", data={"email": "luiza@exemplo.com.br", "password": "errada"})
    assert bad.status_code == 401 and "inválidos" in bad.text

    ok = client.post(
        "/login",
        data={"email": "luiza@exemplo.com.br", "password": PASSWORD, "next": "/w/x"},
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
    r = client.get(f"/w/{workspace}/approvals", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login?next=")


def test_next_nao_permite_redirect_externo():
    assert web._safe_next("//evil.com") == "/"
    assert web._safe_next("https://evil.com") == "/"
    assert web._safe_next("/\\evil.com") == "/"
    assert web._safe_next("/w/123/approvals") == "/w/123/approvals"


def test_usuario_de_outro_workspace_recebe_403(client, conn, workspace):
    auth.set_password(conn, "luiza@exemplo.com.br", PASSWORD)
    outro = create_workspace(conn, "Outra Empresa")
    add_member(conn, outro, "francisca@exemplo.com.br", "Francisca", "gestor")
    auth.set_password(conn, "francisca@exemplo.com.br", PASSWORD)

    client.post("/login", data={"email": "luiza@exemplo.com.br", "password": PASSWORD})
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
        queue.enqueue(conn, workspace, "k", {}, sp(7, 9), dedupe_key="auth-test")
    with conn.transaction():
        conn.execute("set local role bpi_worker")
        assert conn.execute("select count(*) as n from job").fetchone()["n"] == 1


def test_painel_exige_login_e_vinculo(client, conn, workspace):
    r = client.get(f"/w/{workspace}/board?week=2026-12-07", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == f"/login?next=/w/{workspace}/board%3Fweek%3D2026-12-07"

    outro = create_workspace(conn, "Outra Empresa")
    add_member(conn, outro, "francisca@exemplo.com.br", "Francisca", "visualizador")
    auth.set_password(conn, "francisca@exemplo.com.br", PASSWORD)
    client.post("/login", data={"email": "francisca@exemplo.com.br", "password": PASSWORD})
    assert client.get(f"/w/{workspace}/board").status_code == 403
    assert client.get(f"/w/{outro}/board").status_code == 200


def test_inicio_leva_ao_workspace_ou_lista(client, conn, workspace):
    auth.set_password(conn, "luiza@exemplo.com.br", PASSWORD)
    r = client.post("/login", data={"email": "luiza@exemplo.com.br", "password": PASSWORD},
                    follow_redirects=False)
    assert r.headers["location"] == "/"
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/w/{workspace}/board"

    outro = create_workspace(conn, "Outra Empresa")
    add_member(conn, outro, "luiza@exemplo.com.br", "Luiza", "visualizador")
    page = client.get("/")
    assert page.status_code == 200 and "Empresa Demo" in page.text and "Outra Empresa" in page.text


def test_login_bloqueia_apos_falhas_e_libera_apos_sucesso(client, conn, workspace):
    auth.set_password(conn, "luiza@exemplo.com.br", PASSWORD)
    login = lambda pwd: client.post(  # noqa: E731
        "/login", data={"email": "Luiza@exemplo.com.br", "password": pwd}, follow_redirects=False)  # convencao: ok (maiúsculas)

    # Sucesso zera a contagem anterior.
    for _ in range(auth.MAX_FAILS_PER_EMAIL - 1):
        assert login("errada").status_code == 401
    assert login(PASSWORD).status_code == 303
    for _ in range(auth.MAX_FAILS_PER_EMAIL):
        assert login("errada").status_code == 401
    # Bloqueado: nem a senha certa entra; a resposta não revela se a conta existe.
    assert login(PASSWORD).status_code == 429
    r = client.post("/login", data={"email": "pedro@exemplo.com.br", "password": "x"})
    assert r.status_code == 401
    # Passada a janela, volta a aceitar.
    conn.execute("update login_attempt set at = at - interval '16 minutes'")
    assert login(PASSWORD).status_code == 303


def test_limite_por_ip_nao_e_zerado_por_sucesso(conn, workspace, monkeypatch):
    monkeypatch.setattr(auth, "MAX_FAILS_PER_IP", 3)
    for nome in ("maria", "jose", "ana"):
        auth.record_login_attempt(conn, f"{nome}@exemplo.com.br", "10.0.0.1", False)
    assert auth.login_blocked(conn, "antonio@exemplo.com.br", "10.0.0.1")
    assert not auth.login_blocked(conn, "antonio@exemplo.com.br", "10.0.0.2")
    # Sucesso de outra conta no mesmo IP não apaga o histórico do IP: senão
    # bastaria intercalar um login válido para testar senhas indefinidamente.
    auth.record_login_attempt(conn, "francisco@exemplo.com.br", "10.0.0.1", True)
    assert auth.login_blocked(conn, "antonio@exemplo.com.br", "10.0.0.1")
    # O sucesso continua zerando o contador do próprio e-mail.
    assert not auth.login_blocked(conn, "francisco@exemplo.com.br", "10.0.0.2")


def test_attempt_login_registra_antes_de_verificar(conn, workspace):
    auth.set_password(conn, "luiza@exemplo.com.br", PASSWORD)

    user, blocked = auth.attempt_login(conn, "luiza@exemplo.com.br", "errada", "10.0.0.9")
    assert user is None and blocked is False
    row = conn.execute("select success from login_attempt order by id desc limit 1").fetchone()
    assert row["success"] is False

    user, blocked = auth.attempt_login(conn, "luiza@exemplo.com.br", PASSWORD, "10.0.0.9")
    assert user is not None and blocked is False
    row = conn.execute("select success from login_attempt order by id desc limit 1").fetchone()
    assert row["success"] is True


def test_login_concorrente_respeita_o_limite(conn, workspace):
    """30 tentativas simultâneas não podem furar o limite de 5 por e-mail."""
    import os
    from concurrent.futures import ThreadPoolExecutor

    import psycopg
    from psycopg.rows import dict_row

    dsn = os.environ["BPI_TEST_DATABASE_URL"]
    auth.set_password(conn, "luiza@exemplo.com.br", PASSWORD)

    def attempt(_):
        c = psycopg.connect(dsn, row_factory=dict_row, autocommit=True)
        try:
            _, blocked = auth.attempt_login(c, "luiza@exemplo.com.br", "errada", "10.9.9.9")
            return blocked
        finally:
            c.close()

    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(attempt, range(30)))

    assert results.count(False) == auth.MAX_FAILS_PER_EMAIL
    assert results.count(True) == 30 - auth.MAX_FAILS_PER_EMAIL


def test_tentativa_bloqueada_nao_conta_como_falha(conn, workspace):
    auth.set_password(conn, "luiza@exemplo.com.br", PASSWORD)
    for _ in range(auth.MAX_FAILS_PER_EMAIL):
        assert auth.attempt_login(conn, "luiza@exemplo.com.br", "errada", "10.0.0.5")[1] is False
    # Insistir durante o bloqueio não prolonga nem infla o contador do IP.
    for _ in range(10):
        assert auth.attempt_login(conn, "luiza@exemplo.com.br", PASSWORD, "10.0.0.5")[1] is True
    fails = conn.execute("select count(*) as n from login_attempt where not success").fetchone()["n"]
    assert fails == auth.MAX_FAILS_PER_EMAIL
    conn.execute("update login_attempt set at = at - interval '16 minutes'")
    user, blocked = auth.attempt_login(conn, "luiza@exemplo.com.br", PASSWORD, "10.0.0.5")
    assert user is not None and not blocked

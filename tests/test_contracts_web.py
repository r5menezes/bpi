"""Rotas web do blueprint 3.3: importar CSV, gerar book, aprovar e ver o painel."""
import pytest
from fastapi.testclient import TestClient

from bpi.blueprints.contracts import logic as L
from bpi.blueprints.contracts import service as S
from bpi.core.workspaces import add_member, create_workspace, save_config
from bpi.web import app as web
from conftest import sp

RECEBIVEIS = (
    "Fatura;Sacado;Vencimento;Valor;Pago;Data de pagamento\n"
    "1042;Maria Silva;05/12/2026;1.500,00;;\n"
    "1043;José Santos;12/12/2026;2.000,50;500,00;10/12/2026\n"
    "1044;Ana Oliveira;20/12/2026;900,00;;\n"
    "1045;Maria Silva;18/12/2026;700,00;700,00;10/12/2026\n"
    "1046;Pedro Costa;21/12/2026;1.234;;\n"
)

GESTOR = {"X-User-Email": "luiza@exemplo.com.br"}
OPERADOR = {"X-User-Email": "carlos@exemplo.com.br"}


@pytest.fixture
def deals_client(conn, workspace, monkeypatch):
    monkeypatch.setenv("BPI_DEV_AUTH", "1")
    monkeypatch.setattr(web, "now_utc", lambda: sp(13, 10))
    save_config(conn, workspace, L.BLUEPRINT_ID, {
        "recipients": ["diretoria@exemplo.com.br"],
        "approver_emails": ["luiza@exemplo.com.br"],
        "debtors": [{"name": "Maria Silva", "email": "maria@exemplo.com.br"},
                    {"name": "José Santos", "email": "jose@exemplo.com.br"}],
    })
    web.app.dependency_overrides[web.get_conn] = lambda: conn
    yield TestClient(web.app)
    web.app.dependency_overrides.clear()


def upload(client, workspace, kind, name, body, headers=GESTOR):
    return client.post(
        f"/w/{workspace}/receivables/import",
        data={"kind": kind},
        files={"file": (name, body.encode(), "text/csv")},
        headers=headers, follow_redirects=False)


def test_fluxo_web_de_contratos_e_pagamentos(deals_client, conn, workspace):
    client = deals_client
    page = client.get(f"/w/{workspace}/receivables", headers=GESTOR).text
    assert "Contratos e pagamentos" in page and "Enviar arquivo" in page
    assert "Nenhuma posição aprovada ainda" in page

    r = upload(client, workspace, "receivables", "recebiveis.csv", RECEBIVEIS)
    assert r.status_code == 303
    page = client.get(r.headers["location"], headers=GESTOR).text
    assert "4 linha(s) importada(s)" in page and "1 recusada(s)" in page
    assert "recebiveis.csv" in page and "faturas" in page

    # Reenviar o mesmo arquivo não duplica.
    r = upload(client, workspace, "receivables", "recebiveis.csv", RECEBIVEIS)
    page = client.get(r.headers["location"], headers=GESTOR).text
    assert "já foi importado" in page
    assert conn.execute("select count(*) as n from receivable").fetchone()["n"] == 4

    # Arquivo sem as colunas obrigatórias volta como erro na própria página.
    r = upload(client, workspace, "receivables", "ruim.csv", "Fatura;Valor\n1;10,00\n")
    page = client.get(r.headers["location"], headers=GESTOR).text
    assert "obrigatórias" in page

    assert "Contratos e pagamentos" not in client.get(f"/w/{workspace}/approvals", headers=GESTOR).text
    r = client.post(f"/w/{workspace}/receivables/run", headers=GESTOR, follow_redirects=False)
    assert r.status_code == 303 and "Posi" in r.headers["location"]
    assert len(S.pending_approvals(conn, workspace)) == 1

    approvals = client.get(f"/w/{workspace}/approvals", headers=GESTOR).text
    assert "Contratos e pagamentos" in approvals and "cobrança(s) pronta(s)" in approvals
    assert "Maria Silva" in approvals and "R$" in approvals

    # Antes do "sim" o painel fica como estava.
    assert "Nenhuma posição aprovada ainda" in client.get(f"/w/{workspace}/receivables", headers=GESTOR).text

    appr = S.pending_approvals(conn, workspace)[0]["id"]
    r = client.post(f"/w/{workspace}/approvals/{appr}", data={"decision": "approve"},
                    headers=OPERADOR, follow_redirects=False)
    assert r.status_code == 403

    r = client.post(f"/w/{workspace}/approvals/{appr}", data={"decision": "approve"},
                    headers=GESTOR, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("/receivables")

    book = client.get(f"/w/{workspace}/receivables", headers=GESTOR).text
    assert "Vencido" in book and "Cobranças" in book
    recipients = [m["recipient"] for m in conn.execute(
        "select recipient from outbox_message where channel = 'email'").fetchall()]
    assert "maria@exemplo.com.br" in recipients and "jose@exemplo.com.br" in recipients

    # A home aponta para a nova área (com 2+ workspaces ela não redireciona).
    other = create_workspace(conn, "Outra Empresa")
    add_member(conn, other, "luiza@exemplo.com.br", "Luiza", "gestor")
    assert f"/w/{workspace}/receivables" in client.get("/", headers=GESTOR).text


def test_receivables_exige_vinculo_e_login(deals_client, workspace, monkeypatch):
    client = deals_client
    assert client.get(f"/w/{workspace}/receivables", headers={"X-User-Email": "francisca@exemplo.com.br"}).status_code == 403
    monkeypatch.delenv("BPI_DEV_AUTH")
    r = client.get(f"/w/{workspace}/receivables", headers=GESTOR, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login?next=")

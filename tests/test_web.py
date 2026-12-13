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
    # Relógio fixo na semana de teste (qui 10/12), para não depender da data real.
    monkeypatch.setattr(web, "now_utc", lambda: sp(10, 10))
    web.app.dependency_overrides[web.get_conn] = lambda: conn
    yield TestClient(web.app)
    web.app.dependency_overrides.clear()


def test_fluxo_web(client, conn, workspace):
    worker.tick_schedules(conn, sp(7, 10))
    token = conn.execute("select token from checkin_request where participant_name = 'Maria'").fetchone()["token"]

    r = client.get(f"/c/{token}")
    assert r.status_code == 200 and "O que você entregou nesta semana?" in r.text

    r = client.post(f"/c/{token}", data={"answer_0": "Fechei 2 contratos.", "answer_1": "Renovação X.",
                                         "answer_2": "", "attention_item": "Termos da renovação"})
    assert r.status_code == 200 and "Recebido" in r.text
    assert client.get("/c/token-invalido").status_code == 404

    assert "Nenhuma semana aprovada" in client.get(f"/w/{workspace}/board", headers={"X-User-Email": "luiza@exemplo.com.br"}).text
    r = client.get(f"/w/{workspace}/approvals", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/login?next=/w/{workspace}/approvals"

    weekly.compile_cycle(conn, workspace, conn.execute("select id from workflow_run").fetchone()["id"], sp(14, 8))
    page = client.get(f"/w/{workspace}/approvals", headers={"X-User-Email": "luiza@exemplo.com.br"})
    assert "Termos da renovação" in page.text or "1 precisam de decisão" in page.text
    appr_id = weekly.pending_approvals(conn, workspace)[0]["id"]

    r = client.post(f"/w/{workspace}/approvals/{appr_id}", data={"decision": "approve"},
                    headers={"X-User-Email": "carlos@exemplo.com.br"}, follow_redirects=False)
    assert r.status_code == 403

    # Aprovada depois do horário de entrega (seg 14/12 08:00): publica na hora e vai ao painel.
    web.now_utc = lambda: sp(14, 9)
    r = client.post(f"/w/{workspace}/approvals/{appr_id}", data={"decision": "approve"},
                    headers={"X-User-Email": "luiza@exemplo.com.br"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("/board")

    board = client.get(f"/w/{workspace}/board", headers={"X-User-Email": "luiza@exemplo.com.br"}).text
    assert "Fechei 2 contratos." in board and "Precisa de decisão" in board and "1 de 4" in board
    # Seletor de semana sem JS inline (o CSP bloquearia onchange): botão "Ver" sempre visível.
    assert "onchange=" not in board and "<noscript>" not in board and ">Ver</button>" in board


def test_sem_dev_auth_aprovacao_bloqueada(client, workspace, monkeypatch):
    monkeypatch.delenv("BPI_DEV_AUTH")
    r = client.get(f"/w/{workspace}/approvals", headers={"X-User-Email": "luiza@exemplo.com.br"},
                   follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login?next=")
    assert client.get("/dev/login", params={"email": "maria@exemplo.com.br"}).status_code == 404


def test_devolver_pela_web(client, conn, workspace):
    worker.tick_schedules(conn, sp(7, 10))
    tokens = {r["participant_name"]: r["token"] for r in conn.execute("select participant_name, token from checkin_request")}
    run_id = conn.execute("select id from workflow_run").fetchone()["id"]
    weekly.compile_cycle(conn, workspace, run_id, sp(11, 18))
    appr_id = weekly.pending_approvals(conn, workspace)[0]["id"]
    g = {"X-User-Email": "luiza@exemplo.com.br"}

    page = client.get(f"/w/{workspace}/approvals", headers=g).text
    assert 'name="return_to" value="João Pedro"' in page

    r = client.post(f"/w/{workspace}/approvals/{appr_id}", data={"decision": "reject"}, headers=g,
                    follow_redirects=False)
    assert r.status_code == 400                               # devolver sem comentário

    r = client.post(f"/w/{workspace}/approvals/{appr_id}",
                    data={"decision": "reject", "comment": "Incluir números de Operações.",
                          "return_to": ["João Pedro", "José"]},
                    headers=g, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("/approvals")

    page = client.get(f"/w/{workspace}/approvals", headers=g).text
    # A ordem vem da collation do Postgres (pt_BR aqui, C no laptop): não fixe a string.
    assert "Devolvidos para correção" in page and "José" in page and "João Pedro" in page

    form = client.get(f"/c/{tokens['João Pedro']}").text
    assert "O gestor pediu um ajuste" in form and "Incluir números de Operações." in form
    assert "O gestor pediu um ajuste" not in client.get(f"/c/{tokens['Ana']}").text


def test_checkin_na_carencia_avisa_que_entra_com_atraso(client, conn, workspace, monkeypatch):
    worker.tick_schedules(conn, sp(7, 10))
    token = conn.execute("select token from checkin_request where participant_name = 'João Pedro'").fetchone()["token"]
    monkeypatch.setattr(web, "now_utc", lambda: sp(11, 17))
    assert "Entregue com atraso" not in client.get(f"/c/{token}").text
    monkeypatch.setattr(web, "now_utc", lambda: sp(12, 10))
    page = client.get(f"/c/{token}").text
    assert "O prazo terminou" in page and "13/12 23:59" in page


def test_checkin_grava_fora_do_event_loop(client, conn, workspace, monkeypatch):
    """record_response usa psycopg síncrono (e pode esperar lock): não pode rodar no event loop."""
    import asyncio

    worker.tick_schedules(conn, sp(7, 10))
    token = conn.execute("select token from checkin_request where participant_name = 'Ana'").fetchone()["token"]
    seen = {}
    original = weekly.record_response

    def spy(*args, **kwargs):
        try:
            asyncio.get_running_loop()
            seen["no_loop"] = False
        except RuntimeError:
            seen["no_loop"] = True
        return original(*args, **kwargs)

    monkeypatch.setattr(weekly, "record_response", spy)
    r = client.post(f"/c/{token}", data={"answer_0": "Campanha no ar.", "answer_1": "", "answer_2": ""})
    assert r.status_code == 200 and seen == {"no_loop": True}


def test_formulario_vem_com_a_ultima_resposta(client, conn, workspace):
    worker.tick_schedules(conn, sp(7, 10))
    token = conn.execute("select token from checkin_request where participant_name = 'Maria'").fetchone()["token"]
    weekly.record_response(conn, token, ["Fechei 2 contratos.", "Renovação X.", ""], "Termos da renovação", sp(10, 9))
    page = client.get(f"/c/{token}").text
    assert ">Fechei 2 contratos.</textarea>" in page and ">Renovação X.</textarea>" in page
    assert 'value="Termos da renovação"' in page


def test_erro_no_envio_preserva_o_que_foi_digitado(client, conn, workspace):
    worker.tick_schedules(conn, sp(7, 10))
    token = conn.execute("select token from checkin_request where participant_name = 'José'").fetchone()["token"]
    r = client.post(f"/c/{token}", data={"answer_0": "Conciliação 90%.", "answer_1": "", "answer_2": "",
                                         "attention_item": "a" * 501})
    assert r.status_code == 400 and ">Conciliação 90%.</textarea>" in r.text


def test_quem_nao_foi_chamado_ve_a_rodada_em_revisao(client, conn, workspace, monkeypatch):
    worker.tick_schedules(conn, sp(7, 10))
    tokens = {r["participant_name"]: r["token"] for r in conn.execute("select participant_name, token from checkin_request")}
    run_id = conn.execute("select id from workflow_run").fetchone()["id"]
    weekly.compile_cycle(conn, workspace, run_id, sp(14, 0))
    appr_id = weekly.pending_approvals(conn, workspace)[0]["id"]
    weekly.decide(conn, workspace, appr_id, "luiza@exemplo.com.br", False, sp(14, 1), "Detalhar",
                  return_to=["João Pedro"])
    monkeypatch.setattr(web, "now_utc", lambda: sp(14, 2))
    ana = client.get(f"/c/{tokens['Ana']}").text
    assert "só quem foi chamado para corrigir" in ana and "<textarea" not in ana
    assert "<textarea" in client.get(f"/c/{tokens['João Pedro']}").text


def test_devolver_pela_web_sem_marcar_ninguem(client, conn, workspace):
    worker.tick_schedules(conn, sp(7, 10))
    run_id = conn.execute("select id from workflow_run").fetchone()["id"]
    weekly.compile_cycle(conn, workspace, run_id, sp(14, 0))
    appr_id = weekly.pending_approvals(conn, workspace)[0]["id"]
    r = client.post(f"/w/{workspace}/approvals/{appr_id}",
                    data={"decision": "reject", "comment": "Ajustar"},
                    headers={"X-User-Email": "luiza@exemplo.com.br"}, follow_redirects=False)
    assert r.status_code == 400 and "marque quem deve corrigir" in r.text

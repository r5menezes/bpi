"""Fluxo ponta a ponta do blueprint 3.1 com banco, worker e relógio controlado."""
from datetime import timedelta

import psycopg
import pytest

from bpi import worker
from bpi.blueprints.weekly_report import service as weekly
from bpi.core.workspaces import Forbidden
from conftest import sp


def drain(conn, now):
    n = 0
    while worker.run_once(conn, now, "test"):
        n += 1
    return n


def tokens(conn):
    return {r["participant_name"]: r["token"] for r in conn.execute("select participant_name, token from checkin_request")}


def outbox(conn):
    return conn.execute("select recipient, subject, channel from outbox_message order by created_at").fetchall()


def answer(text):
    return [text, "Seguir com o plano.", ""]


def test_semana_completa(conn, workspace):
    ws = workspace
    # Segunda: agendador abre a rodada; repetir não duplica.
    assert worker.tick_schedules(conn, sp(23, 10)) == 1
    worker.tick_schedules(conn, sp(23, 11))
    assert conn.execute("select count(*) as n from workflow_run").fetchone()["n"] == 1
    assert drain(conn, sp(26, 12)) == 0                       # nada antes de sexta 08:00

    # Sexta 08:00: pedido privado para cada pessoa.
    assert drain(conn, sp(27, 8)) == 4
    assert len(outbox(conn)) == 4
    tk = tokens(conn)

    weekly.record_response(conn, tk["Priya"], answer("Renovação do cliente X em negociação."),
                           "Termos da renovação precisam de sim/não até quinta", sp(27, 11, 5))

    # 15:00: lembrete só para quem ainda não respondeu.
    assert drain(conn, sp(27, 15)) == 1
    reminders = [m for m in outbox(conn) if m["subject"].startswith("Lembrete")]
    assert sorted(m["recipient"] for m in reminders) == [
        "ana@exemplo.com.br", "jonas@exemplo.com.br", "mia@exemplo.com.br"]

    weekly.record_response(conn, tk["Ana"], answer("Campanha no ar."), None, sp(27, 16))
    weekly.record_response(conn, tk["Jonas"], answer("Conciliação 90%."), "", sp(27, 18, 40))  # atrasado

    # Segunda 08:00: compila na ordem fixa e pede aprovação.
    assert drain(conn, sp(30, 8)) == 1
    with pytest.raises(weekly.CycleClosed):
        weekly.record_response(conn, tk["Mia"], answer("Tarde demais."), None, sp(30, 9))

    pend = weekly.pending_approvals(conn, ws)
    assert len(pend) == 1
    c = pend[0]["content"]
    assert c["kpis"] == {"submitted": 3, "total": 4, "needs_decision": 1, "workstreams": 4, "late": 1, "pending": 1}
    assert [e["name"] for e in c["entries"]] == ["Priya", "Jonas", "Mia", "Ana"]
    assert [e["status"] for e in c["entries"]] == ["submitted", "late", "pending", "submitted"]
    assert c["executive"]["decisions"][0]["raised_by"] == "Priya"
    assert weekly.board(conn, ws) == []                      # nada publicado antes da aprovação
    assert conn.execute("select count(*) as n from evidence").fetchone()["n"] == 3

    # Operador não aprova; tentativa fica auditada.
    with pytest.raises(Forbidden):
        weekly.decide(conn, ws, pend[0]["id"], "operador@exemplo.com.br", True, sp(30, 8, 10))
    assert conn.execute("select count(*) as n from audit_log where action = 'approval.denied'").fetchone()["n"] == 1

    # Gestora aprova -> painel + aviso aos destinatários.
    assert weekly.decide(conn, ws, pend[0]["id"], "gestor@exemplo.com.br", True, sp(30, 8, 20)) == "approved"
    with pytest.raises(weekly.InvalidState):
        weekly.decide(conn, ws, pend[0]["id"], "gestor@exemplo.com.br", True, sp(30, 8, 21))
    b = weekly.board(conn, ws)
    assert len(b) == 1 and b[0]["run_number"] == 1
    assert any(m["recipient"] == "diretoria@exemplo.com.br" for m in outbox(conn))
    assert conn.execute("select status from workflow_run").fetchone()["status"] == "published"

    # Recompilar a mesma execução é idempotente.
    run_id = conn.execute("select id from workflow_run").fetchone()["id"]
    assert weekly.compile_cycle(conn, ws, run_id, sp(30, 9)) == b[0]["id"]


def test_devolver_nao_publica(conn, workspace):
    worker.tick_schedules(conn, sp(23, 10))
    drain(conn, sp(27, 8))
    drain(conn, sp(30, 8))
    pend = weekly.pending_approvals(conn, workspace)
    assert weekly.decide(conn, workspace, pend[0]["id"], "gestor@exemplo.com.br", False, sp(30, 9), "Faltou Mia") == "rejected"
    assert weekly.board(conn, workspace) == []


def test_agendador_espera_proxima_semana_se_prazo_passou(conn, workspace):
    assert worker.tick_schedules(conn, sp(28, 10)) == 0       # sábado: prazo de sexta já passou
    assert worker.tick_schedules(conn, sp(30, 10)) == 1       # segunda seguinte abre nova rodada


def test_aprovador_precisa_estar_na_lista_do_relatorio(conn, workspace):
    from bpi.core.workspaces import add_member

    add_member(conn, workspace, "outro-gestor@exemplo.com.br", "Outro Gestor", "gestor")
    worker.tick_schedules(conn, sp(23, 10))
    drain(conn, sp(30, 8))
    appr = weekly.pending_approvals(conn, workspace)[0]
    with pytest.raises(Forbidden):
        weekly.decide(conn, workspace, appr["id"], "outro-gestor@exemplo.com.br", True, sp(30, 9))
    assert weekly.decide(conn, workspace, appr["id"], "gestor@exemplo.com.br", True, sp(30, 9)) == "approved"


def test_token_invalido_e_resposta_vazia(conn, workspace):
    worker.tick_schedules(conn, sp(23, 10))
    with pytest.raises(weekly.NotFound):
        weekly.record_response(conn, "nao-existe", ["a", "b", "c"], None, sp(27, 9))
    tk = tokens(conn)
    with pytest.raises(ValueError):
        weekly.record_response(conn, tk["Mia"], ["", " ", ""], None, sp(27, 9))
    with pytest.raises(ValueError):
        weekly.record_response(conn, tk["Mia"], ["só uma"], None, sp(27, 9))
    with pytest.raises(ValueError):
        weekly.record_response(conn, tk["Mia"], ["x" * 3001, "", ""], None, sp(27, 9))
    with pytest.raises(ValueError):
        weekly.record_response(conn, tk["Mia"], answer("ok"), "a" * 501, sp(27, 9))


def test_ultima_resposta_prevalece(conn, workspace):
    worker.tick_schedules(conn, sp(23, 10))
    tk = tokens(conn)
    weekly.record_response(conn, tk["Mia"], answer("Versão 1"), None, sp(27, 9))
    weekly.record_response(conn, tk["Mia"], answer("Versão 2 corrigida"), None, sp(27, 10))
    drain(conn, sp(30, 8))
    mia = next(e for e in weekly.pending_approvals(conn, workspace)[0]["content"]["entries"] if e["name"] == "Mia")
    assert "Versão 2 corrigida" in mia["text"] and mia["status"] == "submitted"


def test_llm_roda_fora_da_transacao_e_descarta_texto_desatualizado(conn, workspace, monkeypatch):
    """A chamada ao LLM não segura lock; se uma resposta chega durante ela, vale a versão por regras."""
    from bpi import llm
    from psycopg.pq import TransactionStatus

    worker.tick_schedules(conn, sp(23, 10))
    drain(conn, sp(27, 8))
    token = conn.execute("select token from checkin_request where participant_name = 'Priya'").fetchone()["token"]
    run_id = conn.execute("select id from workflow_run").fetchone()["id"]
    seen = {}

    class Provider:
        name = "fake:model"

        def rewrite_summary(self, payload):
            seen["tx"] = conn.info.transaction_status
            # Check-in enviado durante a chamada: não pode bloquear (não há lock aberto).
            weekly.record_response(conn, token, ["Fechei 2 contratos.", "", ""], None, sp(27, 9))
            return "Texto do modelo, sem números."

    monkeypatch.setattr(llm, "provider_from_env", lambda: Provider())
    weekly.compile_cycle(conn, workspace, run_id, sp(27, 19))
    assert seen["tx"] == TransactionStatus.IDLE

    c = weekly.pending_approvals(conn, workspace)[0]["content"]
    assert c["kpis"]["submitted"] == 1                    # a resposta tardia entrou no relatório
    assert c["executive"]["generated_by"] == "regras"     # e o texto do LLM (desatualizado) não
    assert c["executive"]["summary"].startswith("1 de 4")


def test_llm_aplicado_quando_dados_nao_mudam(conn, workspace, monkeypatch):
    from bpi import llm

    worker.tick_schedules(conn, sp(23, 10))
    drain(conn, sp(27, 8))
    run_id = conn.execute("select id from workflow_run").fetchone()["id"]

    class Provider:
        name = "fake:model"

        def rewrite_summary(self, payload):
            return "Nenhuma das áreas respondeu ainda; não há decisões pendentes."

    monkeypatch.setattr(llm, "provider_from_env", lambda: Provider())
    weekly.compile_cycle(conn, workspace, run_id, sp(27, 19))
    c = weekly.pending_approvals(conn, workspace)[0]["content"]
    assert c["executive"]["generated_by"] == "fake:model"


def test_llm_descartado_quando_resposta_e_corrigida_sem_mudar_kpis(conn, workspace, monkeypatch):
    """Correção de texto muda o fingerprint dos dados, mesmo com a mesma contagem."""
    from bpi import llm

    worker.tick_schedules(conn, sp(23, 10))
    drain(conn, sp(27, 8))
    token = conn.execute("select token from checkin_request where participant_name = 'Priya'").fetchone()["token"]
    weekly.record_response(conn, token, ["Fechei 1 contrato.", "", ""], None, sp(27, 8))
    run_id = conn.execute("select id from workflow_run").fetchone()["id"]

    class Provider:
        name = "fake:model"

        def rewrite_summary(self, payload):
            weekly.record_response(conn, token, ["Fechei 3 contratos.", "", ""], None, sp(27, 9))
            return "Texto do modelo, sem números."

    monkeypatch.setattr(llm, "provider_from_env", lambda: Provider())
    weekly.compile_cycle(conn, workspace, run_id, sp(27, 19))
    c = weekly.pending_approvals(conn, workspace)[0]["content"]
    assert c["kpis"]["submitted"] == 1
    assert c["executive"]["generated_by"] == "regras"
    priya = next(e for e in c["entries"] if e["name"] == "Priya")
    assert "3 contratos" in priya["text"]


def test_run_number_sequencial_entre_semanas(conn, workspace):
    from datetime import date

    a = weekly.start_cycle(conn, workspace, date(2026, 11, 23))
    b = weekly.start_cycle(conn, workspace, date(2026, 11, 30))
    assert weekly.start_cycle(conn, workspace, date(2026, 11, 23)) == a   # idempotente
    nums = {r["id"]: r["run_number"] for r in conn.execute("select id, run_number from workflow_run")}
    assert (nums[a], nums[b]) == (1, 2)

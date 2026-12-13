"""Fluxo ponta a ponta do blueprint 3.1 com banco, worker e relógio controlado."""
from datetime import timedelta

import psycopg
import pytest

from bpi import worker
from bpi.blueprints.weekly_report import service as weekly
from bpi.core.workspaces import Forbidden
from conftest import sp, weekly_params


@pytest.fixture
def sem_carencia(conn, workspace):
    """Workspace com compilação no prazo (sem carência), para testar revisão/publicação."""
    from bpi.blueprints.weekly_report import logic as L
    from bpi.core.workspaces import save_config

    save_config(conn, workspace, L.BLUEPRINT_ID, weekly_params(late_until_weekday=None))
    return workspace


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
    assert worker.tick_schedules(conn, sp(7, 10)) == 1
    worker.tick_schedules(conn, sp(7, 11))
    assert conn.execute("select count(*) as n from workflow_run").fetchone()["n"] == 1
    assert drain(conn, sp(10, 12)) == 0                       # nada antes de sexta 08:00

    # Sexta 08:00: pedido privado para cada pessoa.
    assert drain(conn, sp(11, 8)) == 4
    assert len(outbox(conn)) == 4
    tk = tokens(conn)

    weekly.record_response(conn, tk["Maria"], answer("Renovação do cliente X em negociação."),
                           "Termos da renovação precisam de sim/não até quinta", sp(11, 11, 5))

    # 15:00: lembrete só para quem ainda não respondeu.
    assert drain(conn, sp(11, 15)) == 1
    reminders = [m for m in outbox(conn) if m["subject"].startswith("Lembrete")]
    assert sorted(m["recipient"] for m in reminders) == [
        "ana@exemplo.com.br", "joao.pedro@exemplo.com.br", "jose@exemplo.com.br"]

    weekly.record_response(conn, tk["Ana"], answer("Campanha no ar."), None, sp(11, 16))
    weekly.record_response(conn, tk["José"], answer("Conciliação 90%."), "", sp(11, 17, 50))

    # Sexta 18:00 é o prazo, mas a carência vai até domingo 23:59: ainda não compila.
    assert drain(conn, sp(11, 18)) == 0
    weekly.record_response(conn, tk["João Pedro"], answer("Expedição normalizada."), None, sp(12, 10))  # com atraso
    assert drain(conn, sp(13, 23, 58)) == 0
    assert drain(conn, sp(13, 23, 59)) == 1                 # fim da carência: compila
    with pytest.raises(weekly.CycleClosed):
        weekly.record_response(conn, tk["João Pedro"], answer("Tarde demais."), None, sp(14, 0, 5))

    pend = weekly.pending_approvals(conn, ws)
    assert len(pend) == 1
    c = pend[0]["content"]
    assert c["kpis"] == {"submitted": 4, "total": 4, "needs_decision": 1, "workstreams": 4, "late": 1, "pending": 0}
    assert [e["name"] for e in c["entries"]] == ["Maria", "José", "João Pedro", "Ana"]
    assert [e["status"] for e in c["entries"]] == ["submitted", "submitted", "late", "submitted"]
    assert c["executive"]["decisions"][0]["raised_by"] == "Maria"
    assert weekly.board(conn, ws) == []                      # nada publicado antes da aprovação
    assert conn.execute("select count(*) as n from evidence").fetchone()["n"] == 4

    # Operador não aprova; tentativa fica auditada.
    with pytest.raises(Forbidden):
        weekly.decide(conn, ws, pend[0]["id"], "carlos@exemplo.com.br", True, sp(14, 7))
    assert conn.execute("select count(*) as n from audit_log where action = 'approval.denied'").fetchone()["n"] == 1

    # A gestora (Luiza) aprova segunda 07:00: publicação fica agendada para 08:00 (deliver_at).
    assert weekly.decide(conn, ws, pend[0]["id"], "luiza@exemplo.com.br", True, sp(14, 7, 10)) == weekly.SCHEDULED
    with pytest.raises(weekly.InvalidState):
        weekly.decide(conn, ws, pend[0]["id"], "luiza@exemplo.com.br", True, sp(14, 7, 11))
    assert weekly.board(conn, ws) == []
    assert not any(m["recipient"] == "diretoria@exemplo.com.br" for m in outbox(conn))
    assert [r["run_number"] for r in weekly.scheduled_publications(conn, ws)] == [1]

    # Segunda 08:00: publica e avisa os destinatários.
    assert drain(conn, sp(14, 7, 59)) == 0
    assert drain(conn, sp(14, 8)) == 1
    b = weekly.board(conn, ws)
    assert len(b) == 1 and b[0]["run_number"] == 1
    assert any(m["recipient"] == "diretoria@exemplo.com.br" for m in outbox(conn))
    assert conn.execute("select status from workflow_run").fetchone()["status"] == "published"
    assert weekly.scheduled_publications(conn, ws) == []

    # Recompilar a mesma execução é idempotente.
    run_id = conn.execute("select id from workflow_run").fetchone()["id"]
    assert weekly.compile_cycle(conn, ws, run_id, sp(14, 9)) == b[0]["id"]


def test_aprovar_depois_do_horario_de_entrega_publica_na_hora(conn, sem_carencia):
    workspace = sem_carencia
    worker.tick_schedules(conn, sp(7, 10))
    drain(conn, sp(11, 18))
    appr = weekly.pending_approvals(conn, workspace)[0]
    assert weekly.decide(conn, workspace, appr["id"], "luiza@exemplo.com.br", True, sp(14, 9)) == weekly.PUBLISHED
    assert len(weekly.board(conn, workspace)) == 1
    assert drain(conn, sp(14, 10)) == 0                     # nenhum job de publicação sobrando


def test_devolver_exige_comentario_e_participantes_validos(conn, sem_carencia):
    workspace = sem_carencia
    worker.tick_schedules(conn, sp(7, 10))
    drain(conn, sp(11, 18))
    appr = weekly.pending_approvals(conn, workspace)[0]
    with pytest.raises(ValueError):
        weekly.decide(conn, workspace, appr["id"], "luiza@exemplo.com.br", False, sp(11, 19))
    with pytest.raises(ValueError):
        weekly.decide(conn, workspace, appr["id"], "luiza@exemplo.com.br", False, sp(11, 19), "Ajustar",
                      return_to=["Pedro"])
    # Nada mudou: a aprovação continua pendente.
    assert len(weekly.pending_approvals(conn, workspace)) == 1


def test_devolver_reabre_para_correcao_e_recompila(conn, sem_carencia):
    workspace = sem_carencia
    ws = workspace
    worker.tick_schedules(conn, sp(7, 10))
    drain(conn, sp(11, 8))
    tk = tokens(conn)
    weekly.record_response(conn, tk["Maria"], answer("Renovação em curso."), None, sp(11, 10))
    drain(conn, sp(11, 18))
    appr = weekly.pending_approvals(conn, ws)[0]
    before = len(outbox(conn))

    # Sábado: devolve para Maria (detalhar) e João Pedro (não respondeu).
    out = weekly.decide(conn, ws, appr["id"], "luiza@exemplo.com.br", False, sp(12, 9),
                        "Detalhar a renovação e incluir Operações.", return_to=["Maria", "joão pedro"])
    assert out == weekly.RETURNED
    assert weekly.board(conn, ws) == [] and weekly.pending_approvals(conn, ws) == []
    assert conn.execute("select status from workflow_run").fetchone()["status"] == "collecting"
    asked = [m for m in outbox(conn)[before:] if m["subject"].startswith("Ajuste pedido")]
    assert sorted(m["recipient"] for m in asked) == ["joao.pedro@exemplo.com.br", "maria@exemplo.com.br"]
    rev = weekly.in_revision(conn, ws)
    assert rev[0]["participants"] == ["João Pedro", "Maria"] and rev[0]["revision_comment"].startswith("Detalhar")

    ctx = weekly.checkin_context(conn, tk["Maria"])
    assert ctx["in_revision"] and ctx["revision_comment"].startswith("Detalhar")
    assert not weekly.checkin_context(conn, tk["Ana"])["in_revision"]

    # Só um corrigiu: ainda não recompila (espera o outro ou o prazo de revisão).
    weekly.record_response(conn, tk["Maria"], answer("Renovação: proposta enviada, resposta até quinta."),
                           "Termos da renovação", sp(12, 11))
    assert drain(conn, sp(12, 11, 1)) == 0
    # Os dois corrigiram: recompila na hora, com nova versão do artefato e nova aprovação.
    weekly.record_response(conn, tk["João Pedro"], answer("Expedição normalizada."), None, sp(12, 12))
    assert drain(conn, sp(12, 12, 1)) == 1
    pend = weekly.pending_approvals(conn, ws)
    assert len(pend) == 1 and pend[0]["id"] != appr["id"]
    entries = {e["name"]: e for e in pend[0]["content"]["entries"]}
    assert entries["Maria"]["status"] == "submitted" and entries["Maria"]["revision"] == "done"
    assert "resposta até quinta" in entries["Maria"]["text"]
    assert entries["João Pedro"]["status"] == "late" and entries["João Pedro"]["revision"] == "done"   # 1ª resposta após o prazo
    assert entries["Ana"]["revision"] is None
    versions = [r["version"] for r in conn.execute("select version from artifact order by version")]
    assert versions == [1, 2]

    # O job do prazo da revisão (domingo 09:00) não recompila nada: a rodada já foi compilada.
    assert drain(conn, sp(13, 9, 1)) == 1
    assert len(weekly.pending_approvals(conn, ws)) == 1
    assert conn.execute("select count(*) as n from artifact").fetchone()["n"] == 2

    # Aprovada a versão corrigida, segue o fluxo normal: publica segunda 08:00.
    assert weekly.decide(conn, ws, pend[0]["id"], "luiza@exemplo.com.br", True, sp(13, 10)) == weekly.SCHEDULED
    drain(conn, sp(14, 8))
    b = weekly.board(conn, ws)
    assert len(b) == 1 and "Renovação: proposta enviada" in b[0]["content"]["markdown"]
    assert "Corrigido" in b[0]["content"]["markdown"]


def test_prazo_da_revisao_recompila_sem_todas_as_correcoes(conn, sem_carencia):
    workspace = sem_carencia
    worker.tick_schedules(conn, sp(7, 10))
    drain(conn, sp(11, 18))
    appr = weekly.pending_approvals(conn, workspace)[0]
    weekly.decide(conn, workspace, appr["id"], "luiza@exemplo.com.br", False, sp(12, 9), "Faltou João Pedro",
                  return_to=["João Pedro"])
    assert drain(conn, sp(13, 8, 59)) == 0
    assert drain(conn, sp(13, 9)) == 1                      # 24h depois (revision_hours padrão)
    joao_pedro = next(e for e in weekly.pending_approvals(conn, workspace)[0]["content"]["entries"] if e["name"] == "João Pedro")
    assert joao_pedro["status"] == "pending" and joao_pedro["revision"] == "requested"


def test_job_de_rodada_antiga_nao_compila_rodada_nova(conn, sem_carencia):
    workspace = sem_carencia
    """Devolver de novo antes do prazo da 1ª revisão: o job antigo não pode fechar a 2ª."""
    ws = workspace
    worker.tick_schedules(conn, sp(7, 10))
    drain(conn, sp(11, 8))
    tk = tokens(conn)
    drain(conn, sp(11, 18))
    a1 = weekly.pending_approvals(conn, ws)[0]
    weekly.decide(conn, ws, a1["id"], "luiza@exemplo.com.br", False, sp(12, 9), "Rodada 1", return_to=["João Pedro"])
    weekly.record_response(conn, tk["João Pedro"], answer("Corrigido."), None, sp(12, 10))
    drain(conn, sp(12, 10, 1))                              # recompila cedo (rodada 1)
    a2 = weekly.pending_approvals(conn, ws)[0]
    weekly.decide(conn, ws, a2["id"], "luiza@exemplo.com.br", False, sp(12, 11), "Rodada 2", return_to=["Ana"])

    # Prazo da rodada 1 (domingo 09:00) chega com a rodada 2 aberta: não compila.
    drain(conn, sp(13, 9, 1))
    assert weekly.pending_approvals(conn, ws) == []
    assert conn.execute("select status from workflow_run").fetchone()["status"] == "collecting"
    # Prazo da rodada 2 (domingo 11:00): compila.
    drain(conn, sp(13, 11, 1))
    assert len(weekly.pending_approvals(conn, ws)) == 1


def test_agendador_espera_proxima_semana_se_prazo_passou(conn, workspace):
    assert worker.tick_schedules(conn, sp(12, 10)) == 0       # sábado: prazo de sexta já passou
    assert worker.tick_schedules(conn, sp(14, 10)) == 1       # segunda seguinte abre nova rodada


def test_aprovador_precisa_estar_na_lista_do_relatorio(conn, workspace):
    from bpi.core.workspaces import add_member

    add_member(conn, workspace, "antonio@exemplo.com.br", "Antônio", "gestor")
    worker.tick_schedules(conn, sp(7, 10))
    drain(conn, sp(14, 8))
    appr = weekly.pending_approvals(conn, workspace)[0]
    with pytest.raises(Forbidden):
        weekly.decide(conn, workspace, appr["id"], "antonio@exemplo.com.br", True, sp(14, 9))
    assert weekly.decide(conn, workspace, appr["id"], "luiza@exemplo.com.br", True, sp(14, 9)) == weekly.PUBLISHED


def test_token_invalido_e_resposta_vazia(conn, workspace):
    worker.tick_schedules(conn, sp(7, 10))
    with pytest.raises(weekly.NotFound):
        weekly.record_response(conn, "nao-existe", ["a", "b", "c"], None, sp(11, 9))
    tk = tokens(conn)
    with pytest.raises(ValueError):
        weekly.record_response(conn, tk["João Pedro"], ["", " ", ""], None, sp(11, 9))
    with pytest.raises(ValueError):
        weekly.record_response(conn, tk["João Pedro"], ["só uma"], None, sp(11, 9))
    with pytest.raises(ValueError):
        weekly.record_response(conn, tk["João Pedro"], ["x" * 3001, "", ""], None, sp(11, 9))
    with pytest.raises(ValueError):
        weekly.record_response(conn, tk["João Pedro"], answer("ok"), "a" * 501, sp(11, 9))


def test_ultima_resposta_prevalece(conn, workspace):
    worker.tick_schedules(conn, sp(7, 10))
    tk = tokens(conn)
    weekly.record_response(conn, tk["João Pedro"], answer("Versão 1"), None, sp(11, 9))
    weekly.record_response(conn, tk["João Pedro"], answer("Versão 2 corrigida"), None, sp(11, 10))
    drain(conn, sp(14, 8))
    joao_pedro = next(e for e in weekly.pending_approvals(conn, workspace)[0]["content"]["entries"] if e["name"] == "João Pedro")
    assert "Versão 2 corrigida" in joao_pedro["text"] and joao_pedro["status"] == "submitted"


def test_llm_roda_fora_da_transacao_e_descarta_texto_desatualizado(conn, workspace, monkeypatch):
    """A chamada ao LLM não segura lock; se uma resposta chega durante ela, vale a versão por regras."""
    from bpi import llm
    from psycopg.pq import TransactionStatus

    worker.tick_schedules(conn, sp(7, 10))
    drain(conn, sp(11, 8))
    token = conn.execute("select token from checkin_request where participant_name = 'Maria'").fetchone()["token"]
    run_id = conn.execute("select id from workflow_run").fetchone()["id"]
    seen = {}

    class Provider:
        name = "fake:model"

        def rewrite_summary(self, payload):
            seen["tx"] = conn.info.transaction_status
            # Check-in enviado durante a chamada: não pode bloquear (não há lock aberto).
            weekly.record_response(conn, token, ["Fechei 2 contratos.", "", ""], None, sp(11, 9))
            return "Texto do modelo, sem números."

    monkeypatch.setattr(llm, "provider_from_env", lambda: Provider())
    weekly.compile_cycle(conn, workspace, run_id, sp(11, 19))
    assert seen["tx"] == TransactionStatus.IDLE

    c = weekly.pending_approvals(conn, workspace)[0]["content"]
    assert c["kpis"]["submitted"] == 1                    # a resposta tardia entrou no relatório
    assert c["executive"]["generated_by"] == "regras"     # e o texto do LLM (desatualizado) não
    assert c["executive"]["summary"].startswith("1 de 4")


def test_llm_aplicado_quando_dados_nao_mudam(conn, workspace, monkeypatch):
    from bpi import llm

    worker.tick_schedules(conn, sp(7, 10))
    drain(conn, sp(11, 8))
    run_id = conn.execute("select id from workflow_run").fetchone()["id"]

    class Provider:
        name = "fake:model"

        def rewrite_summary(self, payload):
            return "Nenhuma das áreas respondeu ainda; não há decisões pendentes."

    monkeypatch.setattr(llm, "provider_from_env", lambda: Provider())
    weekly.compile_cycle(conn, workspace, run_id, sp(11, 19))
    c = weekly.pending_approvals(conn, workspace)[0]["content"]
    assert c["executive"]["generated_by"] == "fake:model"


def test_llm_descartado_quando_resposta_e_corrigida_sem_mudar_kpis(conn, workspace, monkeypatch):
    """Correção de texto muda o fingerprint dos dados, mesmo com a mesma contagem."""
    from bpi import llm

    worker.tick_schedules(conn, sp(7, 10))
    drain(conn, sp(11, 8))
    token = conn.execute("select token from checkin_request where participant_name = 'Maria'").fetchone()["token"]
    weekly.record_response(conn, token, ["Fechei 1 contrato.", "", ""], None, sp(11, 8))
    run_id = conn.execute("select id from workflow_run").fetchone()["id"]

    class Provider:
        name = "fake:model"

        def rewrite_summary(self, payload):
            weekly.record_response(conn, token, ["Fechei 3 contratos.", "", ""], None, sp(11, 9))
            return "Texto do modelo, sem números."

    monkeypatch.setattr(llm, "provider_from_env", lambda: Provider())
    weekly.compile_cycle(conn, workspace, run_id, sp(11, 19))
    c = weekly.pending_approvals(conn, workspace)[0]["content"]
    assert c["kpis"]["submitted"] == 1
    assert c["executive"]["generated_by"] == "regras"
    maria = next(e for e in c["entries"] if e["name"] == "Maria")
    assert "3 contratos" in maria["text"]


def test_run_number_sequencial_entre_semanas(conn, workspace):
    from datetime import date

    a = weekly.start_cycle(conn, workspace, date(2026, 12, 7))
    b = weekly.start_cycle(conn, workspace, date(2026, 12, 14))
    assert weekly.start_cycle(conn, workspace, date(2026, 12, 7)) == a   # idempotente
    nums = {r["id"]: r["run_number"] for r in conn.execute("select id, run_number from workflow_run")}
    assert (nums[a], nums[b]) == (1, 2)


# ----------------------------------------------------------------------------
# Janela de resposta (itens 5 e 8) e devolução (item 6)
# ----------------------------------------------------------------------------
def _devolvido_para_joao_pedro(conn, ws):
    """Rodada sem carência, compilada e devolvida só para João Pedro (sáb 12/12 09:00, prazo dom 09:00)."""
    worker.tick_schedules(conn, sp(7, 10))
    drain(conn, sp(11, 8))
    tk = tokens(conn)
    weekly.record_response(conn, tk["Ana"], answer("Campanha no ar."), None, sp(11, 10))
    drain(conn, sp(11, 18))
    appr = weekly.pending_approvals(conn, ws)[0]
    weekly.decide(conn, ws, appr["id"], "luiza@exemplo.com.br", False, sp(12, 9), "Faltou Operações",
                  return_to=["João Pedro"])
    return tk


def test_na_revisao_so_quem_foi_chamado_pode_enviar(conn, sem_carencia):
    tk = _devolvido_para_joao_pedro(conn, sem_carencia)
    for nome in ("Ana", "Maria"):   # Ana já respondeu; Maria nunca respondeu
        with pytest.raises(weekly.CycleClosed, match="só quem foi chamado"):
            weekly.record_response(conn, tk[nome], answer("Mudei de ideia."), None, sp(12, 10))
    weekly.record_response(conn, tk["João Pedro"], answer("Expedição normalizada."), None, sp(12, 10))
    assert conn.execute("select count(*) as n from checkin_response").fetchone()["n"] == 2


def test_correcao_depois_do_prazo_da_revisao_e_recusada(conn, sem_carencia):
    tk = _devolvido_para_joao_pedro(conn, sem_carencia)
    # Domingo 09:00 passou, mas o worker ainda não compilou: mesmo assim não entra.
    with pytest.raises(weekly.CycleClosed, match="prazo para a correção"):
        weekly.record_response(conn, tk["João Pedro"], answer("Tarde."), None, sp(13, 9, 1))


def test_resposta_depois_da_carencia_e_recusada_antes_da_compilacao(conn, workspace):
    worker.tick_schedules(conn, sp(7, 10))
    drain(conn, sp(11, 8))
    tk = tokens(conn)
    weekly.record_response(conn, tk["Maria"], answer("Na carência."), None, sp(13, 23, 58))
    # Domingo 23:59 passou e a compilação ainda não rodou: a rodada continua 'collecting'.
    assert conn.execute("select status from workflow_run").fetchone()["status"] == "collecting"
    with pytest.raises(weekly.CycleClosed, match="prazo desta rodada"):
        weekly.record_response(conn, tk["José"], answer("Tarde demais."), None, sp(13, 23, 59))


def test_devolver_exige_escolher_quem_corrige(conn, sem_carencia):
    worker.tick_schedules(conn, sp(7, 10))
    drain(conn, sp(11, 18))
    appr = weekly.pending_approvals(conn, sem_carencia)[0]
    for vazio in ([], [" "]):
        with pytest.raises(ValueError, match="marque quem deve corrigir"):
            weekly.decide(conn, sem_carencia, appr["id"], "luiza@exemplo.com.br", False, sp(11, 19),
                          "Ajustar", return_to=vazio)
    assert len(weekly.pending_approvals(conn, sem_carencia)) == 1
    assert not [m for m in outbox(conn) if m["subject"].startswith("Ajuste pedido")]

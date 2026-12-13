"""Fluxo ponta a ponta do blueprint 3.3 com banco: CSV → book → aprovação → cobrança."""
from __future__ import annotations

from datetime import date

import pytest

from bpi import worker
from bpi.blueprints.contracts import logic as L
from bpi.blueprints.contracts import service as S
from bpi.core.workspaces import Forbidden, add_member, create_workspace, save_config
from bpi.db import workspace_tx
from conftest import sp

RECEBIVEIS = """Fatura;Sacado;Vencimento;Valor;Pago;Data de pagamento
1042;Maria Silva;05/12/2026;1.500,00;;
1043;José Santos;12/12/2026;2.000,50;500,00;10/12/2026
1044;Ana Oliveira;20/12/2026;900,00;;
1045;Maria Silva;18/12/2026;700,00;700,00;10/12/2026
1046;Pedro Costa;21/12/2026;1.234;;
"""

CONTRATOS = """Fornecedor;Descrição;Fim;Aviso (dias);Valor;Índice;Índice %;Reajuste em
Locadora Silva;Notebooks;31/01/2027;90;2.500,00;IPCA;4,5;01/02/2027
Nuvem Costa;Hospedagem;31/01/2027;30;450,00;;;
"""


def params() -> dict:
    return L.ContractsParams(
        recipients=["diretoria@exemplo.com.br"],
        approver_emails=["luiza@exemplo.com.br"],
        debtors=[L.Debtor(name="Maria Silva", email="maria@exemplo.com.br"),
                 L.Debtor(name="José Santos", email="jose@exemplo.com.br")],
    ).model_dump(mode="json")


@pytest.fixture
def deals(conn):
    ws = create_workspace(conn, "Empresa Demo")
    add_member(conn, ws, "luiza@exemplo.com.br", "Luiza", "gestor")
    add_member(conn, ws, "carlos@exemplo.com.br", "Carlos", "operador")
    save_config(conn, ws, L.BLUEPRINT_ID, params())
    return ws


def drain(conn, now):
    n = 0
    while worker.run_once(conn, now, "test"):
        n += 1
    return n


def outbox(conn):
    return conn.execute("select recipient, subject, channel from outbox_message order by created_at").fetchall()


def test_fluxo_completo(conn, deals):
    ws = deals
    first = S.ingest(conn, ws, "receivables", "recebiveis.csv", RECEBIVEIS.encode(), "luiza@exemplo.com.br")
    assert first["rows_imported"] == 4 and first["rows_rejected"] == 1
    assert "ambíguo" in first["rejected"][0]["reason"]
    dup = S.ingest(conn, ws, "receivables", "recebiveis.csv", RECEBIVEIS.encode(), "luiza@exemplo.com.br")
    assert dup["duplicate"] is True
    assert conn.execute("select count(*) as n from receivable").fetchone()["n"] == 4
    contracts = S.ingest(conn, ws, "contracts", "contratos.csv", CONTRATOS.encode(), "luiza@exemplo.com.br")
    assert contracts["rows_imported"] == 2

    run_id, created = S.start_run(conn, ws, date(2026, 12, 13), trigger="manual", now=sp(13, 8))
    assert created is True
    same, created_again = S.start_run(conn, ws, date(2026, 12, 13), trigger="manual", now=sp(13, 9))
    assert same == run_id and created_again is False
    assert drain(conn, sp(13, 9)) == 1

    pend = S.pending_approvals(conn, ws)
    assert len(pend) == 1
    c = pend[0]["content"]
    assert c["kpis"]["open_count"] == 3 and c["kpis"]["overdue_count"] == 2
    assert c["kpis"]["overdue_cents"] == 150000 + 150050
    assert c["kpis"]["drafts"] == 2 and c["kpis"]["paid_cents"] == 120000
    assert {d["external_id"] for d in c["drafts"]} == {"1042", "1043"}
    assert any("sem e-mail" in m["detail"] for m in c["missing"])
    assert any("recusada" in m["detail"] for m in c["missing"])
    assert S.board(conn, ws) == []           # nada publicado antes do "sim"
    assert not [m for m in outbox(conn) if m["recipient"] in ("maria@exemplo.com.br", "jose@exemplo.com.br")]

    # Operador não aprova; a tentativa fica auditada.
    with pytest.raises(Forbidden):
        S.decide(conn, ws, pend[0]["id"], "carlos@exemplo.com.br", True, sp(13, 10))
    assert conn.execute("select count(*) as n from audit_log where action = 'approval.denied'").fetchone()["n"] == 1

    assert S.decide(conn, ws, pend[0]["id"], "luiza@exemplo.com.br", True, sp(13, 10, 30)) == S.PUBLISHED
    with pytest.raises(S.InvalidState):
        S.decide(conn, ws, pend[0]["id"], "luiza@exemplo.com.br", True, sp(13, 11))
    assert len(S.board(conn, ws)) == 1

    sent = outbox(conn)
    assert sorted(m["recipient"] for m in sent if "Fatura" in m["subject"]) == [
        "jose@exemplo.com.br", "maria@exemplo.com.br"]
    book_mail = next(m for m in sent if m["recipient"] == "diretoria@exemplo.com.br")
    assert "vencidos" in book_mail["subject"]
    # A fatura paga (1045) não gera cobrança; a vencida (1042) fica marcada como cobrada.
    marks = {r["external_id"]: r["last_dunned_at"] for r in conn.execute(
        "select external_id, last_dunned_at from receivable").fetchall()}
    assert marks["1042"] == date(2026, 12, 13)
    assert marks["1045"] is None and marks["1044"] is None
    assert conn.execute("select status from workflow_run where id = %s", (run_id,)).fetchone()["status"] == "published"
    assert conn.execute("select count(*) as n from evidence where run_id = %s", (run_id,)).fetchone()["n"] == 6

    b = S.board_book(conn, ws, S.board(conn, ws), S.board(conn, ws)[0])
    assert b["kpis"][1][0] == "Vencido" and b["history"][0]["value"] == 300050

    # Segunda rodada no dia seguinte: as cobranças já enviadas não repetem.
    art2 = S.run_now(conn, ws, sp(14, 8))
    assert art2
    c2 = S.pending_approvals(conn, ws)[0]["content"]
    assert c2["kpis"]["drafts"] == 0
    assert len(S.board(conn, ws)) == 1      # a nova rodada ainda não foi aprovada


def test_agendador_roda_em_dia_util_no_horario(conn, deals):
    assert S.tick_schedules(conn, sp(13, 9)) == 0        # domingo
    assert S.tick_schedules(conn, sp(14, 7, 59)) == 0    # antes das 08:00
    assert S.tick_schedules(conn, sp(14, 8)) == 1
    assert S.tick_schedules(conn, sp(14, 8, 1)) == 0     # idempotente no mesmo dia
    runs = conn.execute("select trigger, period_start from workflow_run").fetchall()
    assert [(r["trigger"], r["period_start"]) for r in runs] == [("schedule", date(2026, 12, 14))]


def test_ingestao_respeita_rls_e_recusa_arquivo_ruim(conn, deals):
    other = create_workspace(conn, "Outra Empresa")
    S.ingest(conn, deals, "receivables", "rec.csv", RECEBIVEIS.encode(), "luiza@exemplo.com.br")
    with workspace_tx(conn, other):
        assert conn.execute("select count(*) as n from receivable").fetchone()["n"] == 0
    with pytest.raises(ValueError, match="obrigatórias"):
        S.ingest(conn, deals, "receivables", "ruim.csv", b"Fatura;Valor\n1;10,00\n", "luiza@exemplo.com.br")
    with pytest.raises(ValueError, match="inválido"):
        S.ingest(conn, deals, "outro", "x.csv", b"a,b\n1,2\n", "luiza@exemplo.com.br")

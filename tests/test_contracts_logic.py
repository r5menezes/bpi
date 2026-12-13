"""Regras puras do blueprint 3.3 (sem banco): CSV, dinheiro, prazos, régua e book."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from bpi.blueprints.contracts import logic as L


# ----------------------------------------------------------------------------
# Dinheiro e datas
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("raw,cents", [
    ("1.234,56", 123456),
    ("R$ 2.000,00", 200000),
    ("1234.56", 123456),
    ("1234,5", 123450),
    ("1234", 123400),
    ("0,99", 99),
    ("1000", 100000),
])
def test_valor_aceito(raw, cents):
    assert L.parse_money(raw) == cents


@pytest.mark.parametrize("raw", ["1.234", "1,234", "-10,00", "abc", "", "1.2.3.4", "12,345"])
def test_valor_ambiguo_ou_invalido_e_recusado(raw):
    with pytest.raises(ValueError):
        L.parse_money(raw)


def test_datas_aceitas_e_recusadas():
    assert L.parse_date("05/12/2026") == date(2026, 12, 5)
    assert L.parse_date("2026-12-05") == date(2026, 12, 5)
    assert L.parse_date("05/12/26") == date(2026, 12, 5)
    with pytest.raises(ValueError):
        L.parse_date("31/02/2026")


# ----------------------------------------------------------------------------
# Leitura do CSV
# ----------------------------------------------------------------------------
RECEBIVEIS = """Fatura;Sacado;CNPJ;Vencimento;Valor;Pago;Data de pagamento
1042;Maria Silva;12.345.678/0001-90;05/12/2026;1.500,00;;
1043;José Santos;;12/12/2026;2.000,50;500,00;10/12/2026
1044;Ana Oliveira;;20/12/2026;1.234;;
1045;Maria Silva;;18/12/2026;900,00;900,00;18/12/2026
"""

CONTRATOS = """Fornecedor;Descrição;Fim;Aviso (dias);Valor;Índice;Índice %;Reajuste em
Locadora Silva;Notebooks;30/06/2027;90;2.500,00;IPCA;4,5;01/07/2027
Nuvem Costa;Hospedagem;31/01/2027;30;450,00;;;
"""


def test_le_recebiveis_com_linha_e_motivo():
    r = L.parse_receivables(RECEBIVEIS)
    assert len(r.rows) == 3 and len(r.rejected) == 1
    assert r.rows[0].line == 2 and r.rows[0].data["amount_cents"] == 150000
    assert r.rows[1].data["paid_cents"] == 50000
    assert r.rows[1].data["paid_at"] == date(2026, 12, 10)
    assert r.rows[2].data["debtor_name"] == "Maria Silva"
    assert r.rejected[0].line == 4 and "ambíguo" in r.rejected[0].reason
    assert r.rejected[0].raw.startswith("1044;")


def test_le_contratos_com_aliases_e_percentual():
    r = L.parse_contracts(CONTRATOS)
    assert len(r.rows) == 2
    first = r.rows[0].data
    assert first["supplier_name"] == "Locadora Silva"
    assert first["notice_days"] == 90
    assert first["index_percent"] == Decimal("4.5")
    assert first["readjustment_on"] == date(2027, 7, 1)


def test_cabecalho_sem_coluna_obrigatoria_falha():
    with pytest.raises(ValueError, match="obrigatórias"):
        L.parse_receivables("Fatura;Sacado\n1;Maria Silva\n")


def test_fatura_repetida_e_recusada():
    text = "Fatura;Sacado;Vencimento;Valor\n1;Maria Silva;05/12/2026;10,00\n1;Maria Silva;06/12/2026;10,00\n"
    r = L.parse_receivables(text)
    assert len(r.rows) == 1 and "repetida" in r.rejected[0].reason


# ----------------------------------------------------------------------------
# Atraso, multa, juros, aging e régua
# ----------------------------------------------------------------------------
TERMS = L.Terms()
PARAMS = L.ContractsParams(
    recipients=["diretoria@exemplo.com.br"],
    approver_emails=["luiza@exemplo.com.br"],
    debtors=[L.Debtor(name="Maria Silva", email="maria@exemplo.com.br"),
             L.Debtor(name="José Santos", email="jose@exemplo.com.br")],
)


def rec(**kw):
    base = dict(id="r1", external_id="1042", debtor_name="Maria Silva", due_date=date(2026, 12, 5),
                amount_cents=150000)
    base.update(kw)
    return L.Receivable(**base)


def test_status_e_aging():
    as_of = date(2026, 12, 13)
    rows = [
        rec(id="a", due_date=date(2026, 12, 10), amount_cents=10000),
        rec(id="b", due_date=date(2026, 8, 1), amount_cents=20000),
        rec(id="c", due_date=date(2026, 12, 20), amount_cents=30000),
        rec(id="d", due_date=date(2026, 12, 1), amount_cents=40000, paid_cents=40000,
            paid_at=date(2026, 12, 1)),
    ]
    assert [r.status(as_of) for r in rows] == ["overdue", "overdue", "open", "paid"]
    buckets = {b["label"]: (b["count"], b["amount_cents"]) for b in L.aging(rows, as_of)}
    assert buckets["1–30"] == (1, 10000)
    assert buckets["90+"] == (1, 20000)
    assert buckets["31–60"] == (0, 0)


def test_multa_e_juros_simples_por_dia():
    r = rec(due_date=date(2026, 12, 5), amount_cents=100000)
    # 10 dias: multa 2% (2.000) + juros 1% a.m. pro rata (333,33) = 102.333
    assert L.amount_due(r, L.Terms(fine_percent=Decimal("2"),
                                   monthly_interest_percent=Decimal("1")), date(2026, 12, 15)) == 102333
    assert L.amount_due(r, TERMS, date(2026, 12, 5)) == 100000


def test_regua_d_menos_5_d_zero_e_d_mais_5():
    p = date(2026, 12, 5)
    before = L.draft_for(rec(due_date=p), TERMS, PARAMS.debtors, date(2026, 11, 30))
    assert before and before["kind"] == "reminder" and "vence em 5 dia(s)" in before["subject"]
    due_day = L.draft_for(rec(due_date=p), TERMS, PARAMS.debtors, p)
    assert due_day and due_day["kind"] == "overdue"
    assert L.draft_for(rec(due_date=p, last_dunned_at=p), TERMS, PARAMS.debtors, date(2026, 12, 7)) is None
    later = L.draft_for(rec(due_date=p, last_dunned_at=p), TERMS, PARAMS.debtors, date(2026, 12, 11))
    assert later and later["threshold_days"] == 5
    assert later["amount_cents"] > 150000


def test_sem_email_nao_ha_cobranca():
    assert L.draft_for(rec(debtor_name="Ana Oliveira"), TERMS, PARAMS.debtors, date(2026, 12, 10)) is None


def test_pago_nao_gera_cobranca():
    r = rec(paid_cents=150000, paid_at=date(2026, 12, 4))
    assert L.draft_for(r, TERMS, PARAMS.debtors, date(2026, 12, 10)) is None


# ----------------------------------------------------------------------------
# Contratos e renovação
# ----------------------------------------------------------------------------
def test_reajuste_e_janela_de_aviso():
    c = L.Contract(id="c1", supplier_name="Locadora Silva", ends_on=date(2027, 6, 30),
                   notice_days=90, amount_cents=250000, index_name="IPCA",
                   index_percent=Decimal("4.5"), readjustment_on=date(2027, 7, 1))
    assert L.renewal(c, date(2026, 12, 13), 90) is None
    info = L.renewal(c, date(2027, 1, 5), 90)
    assert info and info["status"] == "upcoming"
    assert info["notice_deadline"] == date(2027, 4, 1)
    assert info["new_amount_cents"] == 261250
    atrasado = L.renewal(c, date(2027, 4, 2), 90)
    assert atrasado and atrasado["status"] == "overdue"
    assert L.renewal(L.Contract(id="x", supplier_name="Nuvem Costa"), date(2027, 1, 1), 90) is None


# ----------------------------------------------------------------------------
# Análise e book
# ----------------------------------------------------------------------------
def test_analise_e_book():
    as_of = date(2026, 12, 13)
    rows = [
        rec(id="1", due_date=date(2026, 12, 5), amount_cents=150000),
        rec(id="2", external_id="1043", debtor_name="José Santos", due_date=date(2026, 12, 12),
            amount_cents=200050, paid_cents=50000, paid_at=date(2026, 12, 10)),
        rec(id="3", external_id="1044", debtor_name="Ana Oliveira", due_date=date(2026, 12, 20),
            amount_cents=90000),
        rec(id="4", external_id="1045", due_date=date(2026, 12, 1), amount_cents=40000,
            paid_cents=40000, paid_at=date(2026, 12, 1)),
    ]
    contracts = [L.Contract(id="c1", supplier_name="Locadora Silva", ends_on=date(2027, 2, 1),
                            notice_days=90, amount_cents=250000)]
    content = L.analyze(rows, contracts, PARAMS, as_of)
    assert content["kpis"]["open_count"] == 3
    assert content["kpis"]["overdue_cents"] == 150000 + 150050
    assert content["kpis"]["drafts"] == 2
    assert any("sem e-mail" in m["detail"] for m in content["missing"])
    assert any("sem percentual" in m["detail"] for m in content["missing"])
    assert "Fatura 1042" in content["markdown"]

    b = L.build_book(content, 1, "2026-12-13T11:00:00+00:00", "America/Sao_Paulo",
                     [{"as_of": "2026-12-06", "overdue_cents": 50000, "open_cents": 200000}])
    assert b["title"] == "Contratos e pagamentos"
    assert b["kpis"][1][0] == "Vencido" and b["kpis"][1][1].startswith("R$")
    assert any(f["tag"] == "Vencido" for f in b["findings"])
    assert any(f["tag"] == "Renovação" for f in b["findings"])
    assert any(o["name"] == "Fatura 1042" for o in b["originals"])
    assert b["history"][0]["value"] == 50000
    assert len(b["flow"]) == 5


def test_book_html_renderiza_sem_login():
    from bpi.core import book as book_core
    content = L.analyze([rec()], [], PARAMS, date(2026, 12, 13))
    html = book_core.render(L.build_book(content, 1, "2026-12-13T11:00:00+00:00",
                                         "America/Sao_Paulo", []))
    assert "Contratos e pagamentos" in html and "Fatura 1042" in html

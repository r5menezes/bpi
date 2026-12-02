"""Regras puras do blueprint 3.1 (não precisam de banco)."""
from datetime import date, datetime, time, timedelta, timezone

import pytest
from pydantic import ValidationError

from bpi.blueprints.weekly_report import logic as L
from conftest import SP, WEEK, sp, weekly_params


def params(**kw):
    return L.WeeklyParams.model_validate(weekly_params(**kw))


def test_calendario_padrao_sexta_e_segunda_no_fuso_sp():
    s = L.build_schedule(WEEK, "America/Sao_Paulo", params())
    assert s.ask_at == sp(27, 8) and s.deadline_at == sp(27, 18)
    assert s.remind_at == sp(27, 15)
    assert s.deliver_at == datetime(2026, 11, 30, 8, tzinfo=SP)


def test_week_start_deve_ser_segunda():
    with pytest.raises(ValueError):
        L.build_schedule(date(2026, 11, 24), "America/Sao_Paulo", params())
    assert L.week_start_of(date(2026, 11, 27)) == WEEK


def test_prazo_antes_do_pedido_e_invalido():
    with pytest.raises(ValidationError):
        params(ask_time="18:00", deadline_time="08:00")


def test_participantes_duplicados_sao_invalidos():
    p = weekly_params()["participants"]
    with pytest.raises(ValidationError):
        L.WeeklyParams.model_validate({"participants": [p[0], {**p[1], "name": "priya"}]})


@pytest.mark.parametrize("received, now, expected", [
    (None, sp(27, 17), L.SubmissionStatus.ASKED),
    (None, sp(27, 18), L.SubmissionStatus.PENDING),
    (sp(27, 18), sp(30, 8), L.SubmissionStatus.SUBMITTED),       # exatamente no prazo
    (sp(27, 18, 40), sp(30, 8), L.SubmissionStatus.LATE),
])
def test_classificacao(received, now, expected):
    assert L.classify(received, sp(27, 18), now) is expected


def _entries():
    E, S = L.Entry, L.SubmissionStatus
    return [
        E("Mia", "Operações", "web", S.PENDING),
        E("Jonas", "Financeiro", "email", S.LATE, "Conciliação 90%.", sp(27, 18, 40)),
        E("Priya", "Comercial", "web", S.SUBMITTED, "Renovação X.", sp(27, 11), "Termos da renovação"),
        E("Zeca", "Jurídico", "email", S.SUBMITTED, "Contrato revisado.", sp(27, 9)),
        E("Ana", "Marketing", "email", S.SUBMITTED, "Campanha no ar.", sp(27, 16)),
    ]


def test_ordem_fixa_frentes_configuradas_primeiro():
    ordered = L.order_entries(_entries(), ["Comercial", "Financeiro", "Operações", "Marketing"])
    assert [e.name for e in ordered] == ["Priya", "Jonas", "Mia", "Ana", "Zeca"]


def test_kpis_e_relatorio():
    entries = _entries()
    k = L.kpis(entries)
    assert k == {"submitted": 4, "total": 5, "needs_decision": 1, "workstreams": 5, "late": 1, "pending": 1}
    md = L.render_markdown(WEEK, 41, L.order_entries(entries, ["Comercial"]))
    assert "Enviados:** 4 de 5" in md and "Termos da renovação" in md
    assert "Sem resposta ao pedido." in md and "[Entregue com atraso]" in md


def test_relatorio_converte_horario_para_o_fuso_do_workspace():
    entries = [L.Entry("Priya", "Comercial", "web", L.SubmissionStatus.SUBMITTED,
                       "Fechei.", sp(27, 11, 5))]
    md = L.render_markdown(WEEK, 1, entries, "America/Sao_Paulo")
    assert "27/11 11:05" in md          # e não 14:05 UTC
    assert "27/11 14:05" not in md


def test_versao_executiva_nao_inventa_numeros():
    ex = L.draft_executive_fallback(_entries())
    assert ex["kpis"]["submitted"] == 4
    assert ex["decisions"] == [{"item": "Termos da renovação", "raised_by": "Priya", "workstream": "Comercial"}]
    assert {g["name"] for g in ex["coverage_gaps"]} == {"Mia", "Jonas"}


def test_idempotencia_estavel():
    a = L.idempotency_key("ws", L.BLUEPRINT_ID, WEEK)
    assert a == L.idempotency_key("ws", L.BLUEPRINT_ID, WEEK)
    assert a != L.idempotency_key("ws", L.BLUEPRINT_ID, WEEK + timedelta(days=7))

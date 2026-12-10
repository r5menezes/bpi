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
    assert s.ask_at == sp(11, 8) and s.deadline_at == sp(11, 18)
    assert s.remind_at == sp(11, 15)
    assert s.deliver_at == datetime(2026, 12, 14, 8, tzinfo=SP)


def test_week_start_deve_ser_segunda():
    with pytest.raises(ValueError):
        L.build_schedule(date(2026, 12, 8), "America/Sao_Paulo", params())
    assert L.week_start_of(date(2026, 12, 11)) == WEEK


def test_prazo_antes_do_pedido_e_invalido():
    with pytest.raises(ValidationError):
        params(ask_time="18:00", deadline_time="08:00")


def test_participantes_duplicados_sao_invalidos():
    p = weekly_params()["participants"]
    with pytest.raises(ValidationError):
        L.WeeklyParams.model_validate({"participants": [p[0], {**p[1], "name": "maria"}]})


@pytest.mark.parametrize("received, now, expected", [
    (None, sp(11, 17), L.SubmissionStatus.ASKED),
    (None, sp(11, 18), L.SubmissionStatus.PENDING),
    (sp(11, 18), sp(14, 8), L.SubmissionStatus.SUBMITTED),       # exatamente no prazo
    (sp(11, 18, 40), sp(14, 8), L.SubmissionStatus.LATE),
])
def test_classificacao(received, now, expected):
    assert L.classify(received, sp(11, 18), now) is expected


def _entries():
    E, S = L.Entry, L.SubmissionStatus
    return [
        E("João Pedro", "Operações", "web", S.PENDING),
        E("José", "Financeiro", "email", S.LATE, "Conciliação 90%.", sp(11, 18, 40)),
        E("Maria", "Comercial", "web", S.SUBMITTED, "Renovação X.", sp(11, 11), "Termos da renovação"),
        E("Pedro", "Jurídico", "email", S.SUBMITTED, "Contrato revisado.", sp(11, 9)),
        E("Ana", "Marketing", "email", S.SUBMITTED, "Campanha no ar.", sp(11, 16)),
    ]


def test_ordem_fixa_frentes_configuradas_primeiro():
    ordered = L.order_entries(_entries(), ["Comercial", "Financeiro", "Operações", "Marketing"])
    assert [e.name for e in ordered] == ["Maria", "José", "João Pedro", "Ana", "Pedro"]


def test_kpis_e_relatorio():
    entries = _entries()
    k = L.kpis(entries)
    assert k == {"submitted": 4, "total": 5, "needs_decision": 1, "workstreams": 5, "late": 1, "pending": 1}
    md = L.render_markdown(WEEK, 41, L.order_entries(entries, ["Comercial"]))
    assert "Enviados:** 4 de 5" in md and "Termos da renovação" in md
    assert "Sem resposta ao pedido." in md and "[Entregue com atraso]" in md


def test_relatorio_converte_horario_para_o_fuso_do_workspace():
    entries = [L.Entry("Maria", "Comercial", "web", L.SubmissionStatus.SUBMITTED,
                       "Fechei.", sp(11, 11, 5))]
    md = L.render_markdown(WEEK, 1, entries, "America/Sao_Paulo")
    assert "11/12 11:05" in md          # e não 14:05 UTC
    assert "11/12 14:05" not in md


def test_versao_executiva_nao_inventa_numeros():
    ex = L.draft_executive_fallback(_entries())
    assert ex["kpis"]["submitted"] == 4
    assert ex["decisions"] == [{"item": "Termos da renovação", "raised_by": "Maria", "workstream": "Comercial"}]
    assert {g["name"] for g in ex["coverage_gaps"]} == {"João Pedro", "José"}


def test_idempotencia_estavel():
    a = L.idempotency_key("ws", L.BLUEPRINT_ID, WEEK)
    assert a == L.idempotency_key("ws", L.BLUEPRINT_ID, WEEK)
    assert a != L.idempotency_key("ws", L.BLUEPRINT_ID, WEEK + timedelta(days=7))


def test_carencia_padrao_ate_domingo_sem_mudar_o_prazo():
    from datetime import date

    from conftest import weekly_params

    p = L.WeeklyParams.model_validate(weekly_params())
    s = L.build_schedule(date(2026, 12, 7), "America/Sao_Paulo", p)
    assert (s.deadline_at.day, s.deadline_at.hour) == (11, 18)          # prazo continua sexta 18:00
    assert (s.close_at.day, s.close_at.hour, s.close_at.minute) == (13, 23, 59)
    sem = L.build_schedule(date(2026, 12, 7), "America/Sao_Paulo",
                           L.WeeklyParams.model_validate(weekly_params(late_until_weekday=None)))
    assert sem.close_at == sem.deadline_at


def test_carencia_antes_do_prazo_e_invalida():
    import pytest
    from pydantic import ValidationError

    from conftest import weekly_params

    with pytest.raises(ValidationError):
        L.WeeklyParams.model_validate(weekly_params(late_until_weekday=4, late_until_time="17:00"))
    with pytest.raises(ValidationError):
        L.WeeklyParams.model_validate(weekly_params(late_until_weekday=2))


def test_email_de_publicacao_leva_o_painel():
    entries = [
        L.Entry("Maria", "Comercial", "web", L.SubmissionStatus.SUBMITTED, text="Fechei 2 contratos.",
                attention_item="Termos da renovação"),
        L.Entry("João Pedro", "Operações", "web", L.SubmissionStatus.PENDING),
    ]
    from datetime import date

    content = {
        "week_start": "2026-12-07", "run_number": 3, "kpis": L.kpis(entries),
        "markdown": L.render_markdown(date(2026, 12, 7), 3, entries),
        "executive": L.draft_executive_fallback(entries),
    }
    subject, body = L.render_publication(content, "http://x/w/1/board")
    assert subject == "Relatório semanal — semana de 07/12 · 1 de 2 enviados"
    assert "RESUMO EXECUTIVO" in body and "Termos da renovação — levantado por Maria (Comercial)" in body
    assert "Sem resposta ou fora do prazo: João Pedro (Pendente)" in body
    assert "Fechei 2 contratos." in body and body.endswith("Painel com o histórico: http://x/w/1/board")

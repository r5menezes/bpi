"""Cria um workspace de demonstração com uma semana completa já aprovada e outra aguardando revisão.

Uso:  python scripts/seed_demo.py      (usa BPI_DATABASE_URL; rode as migrações antes)
"""
from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from bpi import worker
from bpi.blueprints.weekly_report import logic as L
from bpi.blueprints.weekly_report import service as weekly
from bpi.core.workspaces import add_member, create_workspace, save_config
from bpi.db import connect
from bpi.web.auth import set_password

SP = ZoneInfo("America/Sao_Paulo")
DEMO_PASSWORD = os.environ.get("BPI_DEMO_PASSWORD", "demo1234")

PARAMS = {
    "participants": [
        {"name": "Maria", "contact": "maria@demo.com.br", "channel": "web", "workstream": "Comercial"},
        {"name": "José", "contact": "jose@demo.com.br", "channel": "email", "workstream": "Financeiro"},
        {"name": "João Pedro", "contact": "joao.pedro@demo.com.br", "channel": "web", "workstream": "Operações"},
        {"name": "Ana", "contact": "ana@demo.com.br", "channel": "email", "workstream": "Marketing"},
    ],
    "recipients": ["diretoria@demo.com.br"],
    "approver_emails": ["gestor@demo.com.br"],
    "workstream_order": ["Comercial", "Financeiro", "Operações", "Marketing"],
}

ANSWERS = {
    "Maria": (["Fechei 2 contratos novos (R$ 48 mil/ano).", "Negociar renovação do cliente X.", ""],
              "Renovação do cliente X: preciso de sim/não nos termos até quinta", (11, 5)),
    "José": (["Conciliação de novembro 90% concluída.", "Fechar os 2 bancos restantes.", ""], None, (18, 40)),
    "Ana": (["Campanha de fim de ano no ar.", "Relatório de resultados na segunda.", ""], None, (16, 0)),
}


def at(d: date, hm: tuple[int, int]) -> datetime:
    return datetime(d.year, d.month, d.day, hm[0], hm[1], tzinfo=SP)


def simulate_week(conn, ws, week_start: date, approve: bool) -> None:
    friday = week_start + timedelta(days=4)
    weekly.start_cycle(conn, ws, week_start)
    while worker.run_once(conn, at(friday, (8, 0)), "seed"):
        pass
    tokens = {r["participant_name"]: r["token"] for r in conn.execute(
        "select q.participant_name, q.token from checkin_request q join checkin_cycle c on c.id = q.cycle_id"
        " where c.week_start = %s", (week_start,))}
    for name, (answers, attention, hm) in ANSWERS.items():
        weekly.record_response(conn, tokens[name], answers, attention, at(friday, hm))
    while worker.run_once(conn, at(week_start + timedelta(days=7), (8, 0)), "seed"):
        pass
    if approve:
        appr = weekly.pending_approvals(conn, ws)[0]
        weekly.decide(conn, ws, appr["id"], "gestor@demo.com.br", True, at(week_start + timedelta(days=7), (8, 30)))


if __name__ == "__main__":
    with connect() as conn:
        ws = create_workspace(conn, "Empresa Demo")
        add_member(conn, ws, "gestor@demo.com.br", "Gestora Demo", "gestor")
        set_password(conn, "gestor@demo.com.br", DEMO_PASSWORD)
        save_config(conn, ws, L.BLUEPRINT_ID, L.WeeklyParams.model_validate(PARAMS).model_dump(mode="json"))
        last_monday = L.week_start_of(date.today()) - timedelta(days=7)
        simulate_week(conn, ws, last_monday - timedelta(days=7), approve=True)
        simulate_week(conn, ws, last_monday, approve=False)
        print(f"Workspace demo: {ws}")
        print(f"Painel:      /w/{ws}/board")
        print(f"Aprovações:  /login  (gestor@demo.com.br / {DEMO_PASSWORD})")

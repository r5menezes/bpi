"""Fixtures de teste. Testes de banco exigem BPI_TEST_DATABASE_URL (banco descartável!)."""
from __future__ import annotations

import os
from datetime import date, datetime
from zoneinfo import ZoneInfo

import psycopg
import pytest

from bpi.blueprints.weekly_report import logic as L
from bpi.core.workspaces import add_member, create_workspace, save_config
from bpi.db import connect
from bpi.migrate import migrate

SP = ZoneInfo("America/Sao_Paulo")
WEEK = date(2026, 12, 7)  # segunda-feira


def sp(day: int, hour: int, minute: int = 0) -> datetime:
    """Data/hora em São Paulo na semana de teste (dezembro/2026)."""
    return datetime(2026, 12, day, hour, minute, tzinfo=SP)


@pytest.fixture
def conn():
    dsn = os.environ.get("BPI_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("BPI_TEST_DATABASE_URL não definido")
    # Trava de segurança: estes testes DESTROEM o schema public.
    dbname = psycopg.conninfo.conninfo_to_dict(dsn).get("dbname", "")
    if not str(dbname).endswith("_test") and os.environ.get("BPI_TEST_ALLOW_ANY_DB") != "1":
        raise RuntimeError(
            f"Recusando rodar em {dbname!r}: use um banco terminado em '_test' "
            "ou defina BPI_TEST_ALLOW_ANY_DB=1 conscientemente."
        )
    c = connect(dsn)
    # Banco de TESTE: o schema é recriado do zero a cada teste.
    c.execute("drop schema if exists public cascade; create schema public;")
    migrate(c)
    yield c
    c.close()


def weekly_params(**overrides) -> dict:
    params = {
        "participants": [
            {"name": "Maria", "contact": "maria@exemplo.com.br", "channel": "web", "workstream": "Comercial"},
            {"name": "José", "contact": "jose@exemplo.com.br", "channel": "email", "workstream": "Financeiro"},
            {"name": "João Pedro", "contact": "joao.pedro@exemplo.com.br", "channel": "web", "workstream": "Operações"},
            {"name": "Ana", "contact": "ana@exemplo.com.br", "channel": "email", "workstream": "Marketing"},
        ],
        "recipients": ["diretoria@exemplo.com.br"],
        "approver_emails": ["gestor@exemplo.com.br"],
        "workstream_order": ["Comercial", "Financeiro", "Operações", "Marketing"],
    }
    params.update(overrides)
    return L.WeeklyParams.model_validate(params).model_dump(mode="json")


@pytest.fixture
def workspace(conn):
    ws = create_workspace(conn, "Empresa Demo")
    add_member(conn, ws, "gestor@exemplo.com.br", "Luiza", "gestor")
    add_member(conn, ws, "operador@exemplo.com.br", "Carlos", "operador")
    save_config(conn, ws, L.BLUEPRINT_ID, weekly_params())
    return ws

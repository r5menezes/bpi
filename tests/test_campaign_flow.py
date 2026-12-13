from datetime import date

import pytest

from bpi.blueprints.campaign import logic as L
from bpi.blueprints.campaign import service as S
from bpi.core.workspaces import Forbidden, save_config
from conftest import sp


EXPORT = """Canal;Data;ID;Título;Impressões;Cliques;Engajamentos
Instagram;10/12/2026;ig-1;Post de quinta;1000;80;120
Instagram;11/12/2026;ig-2;Post de sexta;500;20;40
"""


@pytest.fixture
def campaign_workspace(conn, workspace):
    save_config(conn, workspace, L.BLUEPRINT_ID, L.CampaignParams(
        channels=["Instagram", "LinkedIn"],
        recipients=["diretoria@exemplo.com.br"],
        approver_emails=["luiza@exemplo.com.br"],
    ).model_dump(mode="json"))
    return workspace


def test_fluxo_campaign_com_aprovacao_e_idempotencia(conn, campaign_workspace):
    ws = campaign_workspace
    result = S.ingest(conn, ws, "Instagram", "instagram.csv", EXPORT.encode(),
                      "luiza@exemplo.com.br")
    assert result["rows_imported"] == 2
    assert S.ingest(conn, ws, "Instagram", "instagram.csv", EXPORT.encode(),
                    "luiza@exemplo.com.br")["duplicate"]

    run_id, created = S.start_run(conn, ws, date(2026, 12, 13), trigger="manual", now=sp(13, 10))
    assert created and S.compile_run(conn, ws, run_id, sp(13, 10))
    assert len(S.pending_approvals(conn, ws)) == 1
    approval = S.pending_approvals(conn, ws)[0]["id"]
    with pytest.raises(Forbidden):
        S.decide(conn, ws, approval, "carlos@exemplo.com.br", True, sp(13, 11))
    assert S.decide(conn, ws, approval, "luiza@exemplo.com.br", True, sp(13, 12)) == S.PUBLISHED
    assert len(S.board(conn, ws)) == 1
    assert conn.execute("select count(*) as n from outbox_message").fetchone()["n"] == 2

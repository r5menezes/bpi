from datetime import date

import pytest

from bpi.blueprints.campaign import logic as L


CSV = """Canal;Data;ID;Título;Impressões;Cliques;Engajamentos
Instagram;10/12/2026;ig-1;Post de quinta;1000;80;120
Instagram;11/12/2026;ig-2;Post de sexta;500;20;40
"""


def test_parse_export_e_calcula_book():
    parsed = L.parse_export(CSV)
    assert len(parsed.rows) == 2
    content = L.analyze(parsed.rows, L.CampaignParams(channels=["Instagram"]), date(2026, 12, 7))
    assert content["kpis"]["impressions"] == 1500
    assert content["kpis"]["engagement_rate"] == 10.67
    assert content["top_posts"][0]["post_id"] == "ig-1"


def test_export_com_coluna_ausente_falha_visivelmente():
    with pytest.raises(ValueError, match="obrigatórias"):
        L.parse_export("Canal;Data;ID\nInstagram;10/12/2026;ig-1\n")


def test_linha_invalida_nao_apaga_as_validas():
    parsed = L.parse_export(CSV + "Instagram;11/12/2026;ig-3;Ruim;ambíguo;2;3\n")
    assert len(parsed.rows) == 2 and len(parsed.rejected) == 1

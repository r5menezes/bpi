"""Adapter de LLM: só reescreve o resumo e nunca inventa números."""
import os

import pytest

from bpi import llm


BASE = {
    "summary": "4 de 5 atualizações recebidas em 4 frentes. 1 item(ns) aguardam decisão.",
    "decisions": [{"item": "Renovação", "raised_by": "Priya", "workstream": "Comercial"}],
    "coverage_gaps": [{"name": "Mia", "workstream": "Operações", "status": "Pendente"}],
    "kpis": {"submitted": 4, "total": 5, "needs_decision": 1},
    "generated_by": "regras",
}


class FakeProvider:
    name = "fake:model"

    def __init__(self, text: str | Exception) -> None:
        self.text = text

    def rewrite_summary(self, payload):
        if isinstance(self.text, Exception):
            raise self.text
        return self.text


def test_reescreve_apenas_o_resumo():
    out = llm.refine_executive(
        BASE, provider=FakeProvider("Quatro de cinco áreas responderam; uma decisão está pendente.")
    )
    assert out["summary"].startswith("Quatro de cinco")
    assert out["generated_by"] == "fake:model"
    assert out["kpis"] == BASE["kpis"]
    assert out["decisions"] == BASE["decisions"]


def test_numero_novo_cai_no_fallback():
    out = llm.refine_executive(BASE, provider=FakeProvider("7 de 9 áreas responderam."))
    assert out == BASE


def test_falha_do_provedor_cai_no_fallback():
    out = llm.refine_executive(BASE, provider=FakeProvider(RuntimeError("fora do ar")))
    assert out == BASE


def test_sem_provedor_mantem_regras(monkeypatch):
    monkeypatch.delenv("BPI_LLM_PROVIDER", raising=False)
    assert llm.provider_from_env() is None
    assert llm.refine_executive(BASE) == BASE


@pytest.mark.skipif(os.environ.get("BPI_OLLAMA_TEST") != "1", reason="Ollama não habilitado")
def test_integracao_ollama():
    provider = llm.OllamaProvider()
    out = llm.refine_executive(BASE, provider=provider)
    assert out["generated_by"].startswith("ollama:")
    assert out["summary"].strip() and out["kpis"] == BASE["kpis"]

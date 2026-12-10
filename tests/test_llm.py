"""Adapter de LLM: só reescreve o resumo e nunca inventa números."""
import os

import pytest

from bpi import llm


BASE = {
    "summary": "4 de 5 atualizações recebidas em 4 frentes. 1 item(ns) aguardam decisão.",
    "decisions": [{"item": "Renovação", "raised_by": "Maria", "workstream": "Comercial"}],
    "coverage_gaps": [{"name": "João Pedro", "workstream": "Operações", "status": "Pendente"}],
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


def test_numero_por_extenso_novo_cai_no_fallback():
    assert llm.refine_executive(BASE, provider=FakeProvider("Três de cinco áreas responderam.")) == BASE
    assert llm.refine_executive(
        BASE, provider=FakeProvider("Vinte e três áreas responderam; uma decisão pendente.")) == BASE


def test_nome_novo_cai_no_fallback():
    ok = "Quatro de cinco áreas responderam; Maria pede uma decisão e falta a área de Operações."
    assert llm.refine_executive(BASE, provider=FakeProvider(ok))["summary"] == ok
    bad = "Quatro de cinco áreas responderam; Carlos pede uma decisão."
    assert llm.refine_executive(BASE, provider=FakeProvider(bad)) == BASE


def test_nome_no_inicio_da_frase_tambem_cai_no_fallback():
    assert llm.refine_executive(BASE, provider=FakeProvider("Carlos aprovou o plano.")) == BASE


def test_sigla_nova_cai_no_fallback():
    assert llm.refine_executive(BASE, provider=FakeProvider("O CEO aprovou o plano.")) == BASE


def test_nome_nao_passa_por_substring():
    original = "A análise semanal mostra 4 de 5 áreas."
    out = llm.refine_executive({**BASE, "summary": original},
                               provider=FakeProvider("Ana respondeu."))
    assert out["summary"] == original  # "ana" não vale por estar dentro de "análise"

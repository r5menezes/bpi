"""Redação assistida por LLM — somente o `summary` da versão executiva.

Invariantes:
- números, prazos, listas de decisões e lacunas continuam vindo de `logic.py`;
- o LLM devolve JSON com um único campo (`summary`);
- qualquer falha, timeout, JSON inválido ou número novo no texto cai no fallback
  determinístico, sem interromper a compilação do relatório.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, Field

log = logging.getLogger("bpi.llm")

SYSTEM_PROMPT = """Você é um editor executivo em português do Brasil.
Reescreva o resumo abaixo em no máximo 3 frases, tom direto e profissional.
Regras obrigatórias:
- NÃO invente números, nomes, prazos, causas ou conclusões.
- Use exatamente os números que aparecem no resumo original.
- Não use markdown, listas ou títulos.
- Responda apenas JSON no formato {"summary": "..."}.
"""


class Summary(BaseModel):
    summary: str = Field(min_length=20, max_length=1200)


class LLMProvider(Protocol):
    name: str

    def rewrite_summary(self, payload: dict[str, Any]) -> str: ...


class OllamaProvider:
    """Cliente mínimo do Ollama via HTTP (`/api/chat`, JSON mode)."""

    def __init__(
        self,
        url: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
    ) -> None:
        self.url = (url or os.environ.get("BPI_OLLAMA_URL", "http://127.0.0.1:11434")).rstrip("/")
        self.model = model or os.environ.get("BPI_OLLAMA_MODEL", "qwen2.5:3b")
        self.timeout = timeout or float(os.environ.get("BPI_LLM_TIMEOUT", "60"))
        self.name = f"ollama:{self.model}"

    def rewrite_summary(self, payload: dict[str, Any]) -> str:
        user = (
            "Resumo original:\n"
            + str(payload.get("summary", ""))
            + "\n\nDados de apoio (não altere):\n"
            + json.dumps(
                {
                    "kpis": payload.get("kpis", {}),
                    "decisions": payload.get("decisions", []),
                    "coverage_gaps": payload.get("coverage_gaps", []),
                },
                ensure_ascii=False,
            )
        )
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(
                f"{self.url}/api/chat",
                json={
                    "model": self.model,
                    "stream": False,
                    "format": "json",
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": user},
                    ],
                    "options": {"temperature": 0.2, "num_predict": 300},
                },
            )
            resp.raise_for_status()
            content = resp.json()["message"]["content"]
        return Summary.model_validate_json(content).summary.strip()


def provider_from_env() -> LLMProvider | None:
    kind = os.environ.get("BPI_LLM_PROVIDER", "rules").strip().lower()
    if kind in ("", "rules", "none", "off"):
        return None
    if kind == "ollama":
        return OllamaProvider()
    raise ValueError(f"BPI_LLM_PROVIDER desconhecido: {kind!r}")


_UNITS = {
    "zero": 0, "um": 1, "uma": 1, "dois": 2, "duas": 2, "três": 3, "tres": 3, "quatro": 4,
    "cinco": 5, "seis": 6, "sete": 7, "oito": 8, "nove": 9, "dez": 10, "onze": 11, "doze": 12,
    "treze": 13, "catorze": 14, "quatorze": 14, "quinze": 15, "dezesseis": 16, "dezessete": 17,
    "dezoito": 18, "dezenove": 19,
}
_TENS = {"vinte": 20, "trinta": 30, "quarenta": 40, "cinquenta": 50, "sessenta": 60,
         "setenta": 70, "oitenta": 80, "noventa": 90}
_WORDS = {**_UNITS, **_TENS, "cem": 100, "cento": 100, "metade": 50, "dobro": 2, "triplo": 3,
          "dezena": 10, "dezenas": 10, "dúzia": 12, "duzia": 12}
_TOKEN_RE = re.compile(r"\d+(?:[.,]\d+)*|[A-Za-zÀ-ÿ]+")


def _numbers(text: str) -> set[str]:
    """Números do texto, em dígitos ou por extenso (pt-BR, até 'noventa e nove')."""
    found: set[str] = set()
    tokens = [t.lower() for t in _TOKEN_RE.findall(text)]
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok[0].isdigit():
            found.add(re.sub(r"[.,]", "", tok))  # "1.200" e "1200" são o mesmo número
        elif tok in _TENS and i + 2 < len(tokens) and tokens[i + 1] == "e" and tokens[i + 2] in _UNITS:
            found.add(str(_TENS[tok] + _UNITS[tokens[i + 2]]))  # "vinte e três" -> 23
            i += 2
        elif tok in _WORDS:
            found.add(str(_WORDS[tok]))
        i += 1
    return found


# Palavras comuns no começo de frase que não são nomes próprios. A lista é
# deliberadamente conservadora: se ainda restar dúvida, o fallback por regras vence.
_STOPWORDS = frozenset(
    """
    a o as os um uma uns umas de do da dos das em no na nos nas por para com sem sob sobre
    entre e ou mas que se quando como onde porque pois tambem também ja já ainda nao não sim
    muito mais menos todo toda todos todas outro outra outros outras este esta estes estas
    esse essa esses essas aquele aquela aquilo isso isto ele ela eles elas eu nos voce você
    vocês seu sua seus suas nosso nossa nossos nossas neste nesta nesse nessa naquele naquela
    hoje ontem amanha amanhã agora entao então assim apenas cada qual quais quem cujo cuja
    durante apos após antes desde ate até nenhum nenhuma nenhuns nenhumas algumas alguns
    muitas muitos poucas poucos demais
    """.split()
)

_WORD_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ]+")

# Formas verbais comuns no começo de frase ("Falta uma decisão", "Há uma lacuna").
# Sem isso, a checagem de nomes confundiria o verbo capitalizado com um nome próprio.
_STARTER_VERBS = frozenset(
    """
    falta faltam ha há houve houveram foi foram esta está estao estão sao são tem têm temos
    recebemos recebeu receberam respondeu responderam enviou enviaram entregou entregaram
    concluiu concluiram concluíram segue seguem permanece permanecem pede pedem aguarda
    aguardam precisa precisam totaliza totalizam soma somam representa representam aparece
    aparecem mostra mostram indica indicam destaca destacam cabe cabem resta restam
    """.split()
)


def _sentence_start(text: str, pos: int) -> bool:
    """True se a palavra em `pos` abre uma frase (ignorando aspas e parênteses)."""
    i = pos - 1
    while i >= 0 and text[i] in " \t\r\n\"'“”‘’([{":
        i -= 1
    return i < 0 or text[i] in ".!?\n"


def _proper_names(text: str) -> set[str]:
    """Candidatos a nome próprio: capitalizados fora de palavras comuns e siglas.

    É uma heurística conservadora. Um falso positivo só faz o resumo cair no texto
    determinístico; um falso negativo deixaria passar um nome inventado.
    """
    names: set[str] = set()
    for m in _WORD_RE.finditer(text):
        word = m.group(0)
        low = word.lower()
        if low in _WORDS or low in _STOPWORDS:
            continue
        if word.isupper() and len(word) >= 2:
            names.add(low)  # sigla: CEO, SLA, KPI
            continue
        if not word[0].isupper():
            continue
        if _sentence_start(text, m.start()) and (low in _STARTER_VERBS or low.endswith("mente")):
            continue
        names.add(low)
    return names


def _is_safe(original: str, rewritten: str, context: str = "") -> bool:
    """Rejeita texto que introduza números ou nomes que não estavam no material de origem.

    Números precisam existir no resumo original; nomes, no resumo ou nos dados de apoio.
    A comparação é por token inteiro (evita aceitar "Ana" por causa de "análise").
    """
    if not _numbers(rewritten) <= _numbers(original):
        return False
    source_tokens = {t.lower() for t in _TOKEN_RE.findall(f"{original}\n{context}")}
    return all(name in source_tokens for name in _proper_names(rewritten))


def refine_executive(
    executive: dict[str, Any],
    *,
    provider: LLMProvider | None = None,
) -> dict[str, Any]:
    """Troca apenas `summary`; em qualquer dúvida, mantém a versão por regras."""
    provider = provider if provider is not None else provider_from_env()
    if provider is None:
        return executive

    original = str(executive.get("summary", ""))
    try:
        rewritten = provider.rewrite_summary(executive)
        context = json.dumps(
            {k: executive.get(k) for k in ("decisions", "coverage_gaps")}, ensure_ascii=False
        )
        if not _is_safe(original, rewritten, context):
            log.warning("resumo do LLM introduziu números ou nomes novos; usando fallback")
            return executive
        return {**executive, "summary": rewritten, "generated_by": provider.name}
    except Exception as exc:  # noqa: BLE001 — LLM nunca derruba a compilação
        log.warning("falha no LLM (%s); usando fallback: %s", provider.name, exc)
        return executive


def health() -> dict[str, Any]:
    """Diagnóstico simples do provedor configurado (usado por scripts)."""
    provider = provider_from_env()
    if provider is None:
        return {"provider": "rules", "ok": True}
    if isinstance(provider, OllamaProvider):
        try:
            with httpx.Client(timeout=5) as client:
                resp = client.get(f"{provider.url}/api/tags")
                resp.raise_for_status()
                models = [m.get("name") for m in resp.json().get("models", [])]
            return {"provider": provider.name, "ok": provider.model in models, "models": models}
        except Exception as exc:  # noqa: BLE001
            return {"provider": provider.name, "ok": False, "error": str(exc)}
    return {"provider": provider.name, "ok": True}

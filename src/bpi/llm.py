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


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+", text))


def _is_safe(original: str, rewritten: str) -> bool:
    """Rejeita texto que introduza números que não estavam no resumo original."""
    return _numbers(rewritten) <= _numbers(original)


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
        if not _is_safe(original, rewritten):
            log.warning("resumo do LLM introduziu números novos; usando fallback")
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

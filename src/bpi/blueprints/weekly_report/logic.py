"""Blueprint 3.1 — regras determinísticas (sem I/O).

Prazos, status de envio, KPIs, ordem fixa e formatação ficam aqui, em código testável.
O LLM (S2) só entra para sugerir frentes/itens de atenção e redigir a versão executiva,
sempre devolvendo o mesmo schema de `draft_executive_fallback`.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, model_validator

BLUEPRINT_ID = "weekly_report"

DEFAULT_QUESTIONS = [
    "O que você entregou nesta semana?",
    "O que está planejado para a próxima semana?",
    "Há algum bloqueio ou decisão que precisa da liderança?",
]


# ----------------------------------------------------------------------------
# Configuração (as 5 perguntas do setup viram estes parâmetros)
# ----------------------------------------------------------------------------
class Participant(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    contact: str = Field(min_length=3, max_length=200)          # e-mail (ou telefone na fase 2)
    channel: Literal["email", "web", "whatsapp"] = "email"
    workstream: str = Field(min_length=1, max_length=120)


class WeeklyParams(BaseModel):
    participants: list[Participant] = Field(min_length=1)        # quem envia e o contato de cada um
    recipients: list[str] = Field(default_factory=list)          # para quem vai depois de aprovado
    approver_emails: list[str] = Field(default_factory=list)     # quem revisa
    questions: list[str] = Field(default_factory=lambda: list(DEFAULT_QUESTIONS), min_length=1)
    workstream_order: list[str] = Field(default_factory=list)    # ordem fixa das frentes
    executive_version: bool = True                               # existe versão executiva?
    ask_weekday: int = Field(default=4, ge=0, le=6)              # 4 = sexta
    ask_time: time = time(8, 0)
    deadline_time: time = time(18, 0)
    remind_hours_before: int = Field(default=3, ge=0, le=24)     # o que fazer com quem não enviou
    # Carência: depois do prazo ainda aceita respostas (marcadas "com atraso") até este
    # dia/hora da mesma semana; a compilação roda no fim da carência. None = sem carência.
    late_until_weekday: int | None = Field(default=6, ge=0, le=6)  # 6 = domingo
    late_until_time: time = time(23, 59)
    deliver_weekday: int = Field(default=0, ge=0, le=6)          # 0 = segunda da semana seguinte
    deliver_time: time = time(8, 0)                              # em que manhã/hora chega
    revision_hours: int = Field(default=24, ge=1, le=168)        # prazo para corrigir após "Devolver"
    # Sem decisão do gestor, um único lembrete neste horário (a partir da entrega). None = sem lembrete.
    approval_remind_time: time | None = time(14, 0)

    @model_validator(mode="after")
    def _validate(self) -> "WeeklyParams":
        if self.deadline_time <= self.ask_time:
            raise ValueError("O prazo de resposta deve ser depois do horário do pedido.")
        if self.late_until_weekday is not None and (
            (self.late_until_weekday, self.late_until_time) <= (self.ask_weekday, self.deadline_time)
        ):
            raise ValueError("A carência deve terminar depois do prazo de resposta, na mesma semana.")
        names = [p.name.strip().lower() for p in self.participants]
        if len(set(names)) != len(names):
            raise ValueError("Há participantes com o mesmo nome.")
        return self


# ----------------------------------------------------------------------------
# Calendário da rodada
# ----------------------------------------------------------------------------
@dataclass(frozen=True)
class Schedule:
    ask_at: datetime
    remind_at: datetime
    deadline_at: datetime
    deliver_at: datetime
    close_at: datetime        # fim da carência (= deadline_at sem carência); quando compila


def week_start_of(d: date) -> date:
    """Segunda-feira da semana de `d`."""
    return d - timedelta(days=d.weekday())


def build_schedule(week_start: date, tz_name: str, p: WeeklyParams) -> Schedule:
    if week_start.weekday() != 0:
        raise ValueError("week_start deve ser uma segunda-feira.")
    tz = ZoneInfo(tz_name)
    ask_day = week_start + timedelta(days=p.ask_weekday)
    ask_at = datetime.combine(ask_day, p.ask_time, tz)
    deadline_at = datetime.combine(ask_day, p.deadline_time, tz)
    remind_at = max(ask_at, deadline_at - timedelta(hours=p.remind_hours_before))
    deliver_at = datetime.combine(week_start + timedelta(days=7 + p.deliver_weekday), p.deliver_time, tz)
    close_at = deadline_at
    if p.late_until_weekday is not None:
        close_at = datetime.combine(week_start + timedelta(days=p.late_until_weekday), p.late_until_time, tz)
    return Schedule(ask_at, remind_at, deadline_at, deliver_at, close_at)


def approval_reminder_at(compiled_at: datetime, deliver_at: datetime, at: time, tz_name: str) -> datetime:
    """Primeiro horário `at` depois da compilação e da entrega prevista (nunca no fim de semana anterior)."""
    base = max(compiled_at, deliver_at).astimezone(ZoneInfo(tz_name))
    remind = datetime.combine(base.date(), at, base.tzinfo)
    return remind if remind > base else remind + timedelta(days=1)


# ----------------------------------------------------------------------------
# Status por pessoa
# ----------------------------------------------------------------------------
class SubmissionStatus(StrEnum):
    ASKED = "asked"            # pedido enviado, prazo ainda aberto
    SUBMITTED = "submitted"    # entregue no prazo
    LATE = "late"              # entregue depois do prazo
    PENDING = "pending"        # prazo venceu sem resposta


REVISION_LABEL = {"requested": "Correção pedida", "done": "Corrigido"}

STATUS_LABEL = {
    SubmissionStatus.ASKED: "Pedido",
    SubmissionStatus.SUBMITTED: "Entregue",
    SubmissionStatus.LATE: "Entregue com atraso",
    SubmissionStatus.PENDING: "Pendente",
}


def classify(received_at: datetime | None, deadline_at: datetime, now: datetime) -> SubmissionStatus:
    """Nunca estima conteúdo ausente: sem resposta vira 'Pedido' ou 'Pendente'.

    `received_at` é a PRIMEIRA resposta da pessoa: corrigir depois de uma devolução
    não transforma uma entrega no prazo em atrasada.
    """
    if received_at is None:
        return SubmissionStatus.PENDING if now >= deadline_at else SubmissionStatus.ASKED
    return SubmissionStatus.SUBMITTED if received_at <= deadline_at else SubmissionStatus.LATE


@dataclass
class Entry:
    name: str
    workstream: str
    channel: str
    status: SubmissionStatus
    text: str | None = None
    received_at: datetime | None = None
    attention_item: str | None = None
    response_id: str | None = None
    revision: Literal["requested", "done"] | None = None   # correção pedida pelo gestor / já feita
    highlight: str | None = None   # primeira resposta, nas palavras da pessoa (título no book)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "workstream": self.workstream,
            "channel": self.channel,
            "status": self.status.value,
            "status_label": STATUS_LABEL[self.status],
            "text": self.text,
            "received_at": self.received_at.isoformat() if self.received_at else None,
            "attention_item": self.attention_item,
            "response_id": self.response_id,
            "revision": self.revision,
            "revision_label": REVISION_LABEL.get(self.revision),
            "highlight": self.highlight,
        }


def order_entries(entries: list[Entry], workstream_order: list[str]) -> list[Entry]:
    """Ordem fixa: frentes na ordem configurada (demais em ordem alfabética), depois nome."""
    pos = {w: i for i, w in enumerate(workstream_order)}
    return sorted(entries, key=lambda e: (pos.get(e.workstream, len(pos)), e.workstream, e.name))


def kpis(entries: list[Entry]) -> dict[str, int]:
    return {
        "submitted": sum(e.status in (SubmissionStatus.SUBMITTED, SubmissionStatus.LATE) for e in entries),
        "total": len(entries),
        "needs_decision": sum(bool(e.attention_item) for e in entries),
        "workstreams": len({e.workstream for e in entries}),
        "late": sum(e.status is SubmissionStatus.LATE for e in entries),
        "pending": sum(e.status is SubmissionStatus.PENDING for e in entries),
    }


# ----------------------------------------------------------------------------
# Saídas
# ----------------------------------------------------------------------------
def render_markdown(
    week_start: date, run_number: int, entries: list[Entry], tz_name: str = "UTC"
) -> str:
    tz = ZoneInfo(tz_name)
    k = kpis(entries)
    out = [
        f"# Relatório semanal — semana de {week_start:%d/%m/%Y} (execução #{run_number})",
        f"**Enviados:** {k['submitted']} de {k['total']} · **Precisam de decisão:** {k['needs_decision']}"
        f" · **Frentes:** {k['workstreams']} · **Atrasados:** {k['late']} · **Pendentes:** {k['pending']}",
        "",
        "## Atenção (decisões)",
    ]
    attention = [e for e in entries if e.attention_item]
    out += [f"- **{e.attention_item}** — levantado por {e.name}" for e in attention] or ["- Nenhum item."]
    current = None
    for e in entries:
        if e.workstream != current:
            current = e.workstream
            out += ["", f"## {current}"]
        origin = (
            f"{e.channel}, {e.received_at.astimezone(tz):%d/%m %H:%M}"
            if e.received_at else e.channel
        )
        body = e.text if e.text else "Sem resposta ao pedido."
        label = STATUS_LABEL[e.status] + (f" · {REVISION_LABEL[e.revision]}" if e.revision else "")
        out += [f"**{e.name}** `[{label}]` _({origin})_", "> " + body.replace("\n", "\n> ")]
    return "\n".join(out)


def draft_executive_fallback(entries: list[Entry]) -> dict[str, Any]:
    """Versão executiva determinística (decisões, riscos, cobertura).

    O LLM substitui apenas a redação de `summary`, sem alterar números nem listas,
    que continuam vindo daqui.
    """
    k = kpis(entries)
    decisions = [{"item": e.attention_item, "raised_by": e.name, "workstream": e.workstream}
                 for e in entries if e.attention_item]
    gaps = [{"name": e.name, "workstream": e.workstream, "status": STATUS_LABEL[e.status]}
            for e in entries if e.status in (SubmissionStatus.PENDING, SubmissionStatus.LATE)]
    summary = (
        f"{k['submitted']} de {k['total']} atualizações recebidas em {k['workstreams']} frentes. "
        f"{k['needs_decision']} item(ns) aguardam decisão."
    )
    return {"summary": summary, "decisions": decisions, "coverage_gaps": gaps, "kpis": k, "generated_by": "regras"}


def _clip(text: str, limit: int = 120) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def tz_label(tz_name: str) -> str:
    return "horário de Brasília" if tz_name == "America/Sao_Paulo" else tz_name


def build_book(
    content: dict[str, Any], published_at: datetime, tz_name: str, history: list[dict[str, Any]]
) -> dict[str, Any]:
    """Book da semana aprovada: o formato de entrega final (`bpi.core.book`).

    Usa só o conteúdo aprovado; nada é recalculado nem resumido. `history` vem em ordem
    cronológica, com `week_start`, `on_time` e `total`.
    """
    tz = ZoneInfo(tz_name)

    def when(iso: str | datetime) -> str:
        dt = datetime.fromisoformat(iso) if isinstance(iso, str) else iso
        return f"{dt.astimezone(tz):%d/%m às %H:%M}"

    k = content["kpis"]
    entries = content["entries"]
    anchor = {e["name"]: f"resposta-{i}" for i, e in enumerate(entries, 1)}

    def finding(e: dict[str, Any], title: str) -> dict[str, Any]:
        sent = f"Enviada em {when(e['received_at'])} · {e['status_label'].lower()}." if e["received_at"] else ""
        return {"anchor": anchor[e["name"]], "source": f"Resposta de {e['name']} · {e['workstream']}",
                "title": _clip(title), "detail": sent, "revision": e.get("revision_label")}

    decisions = [dict(finding(e, e["attention_item"]), tag="Precisa de decisão", tone="warn")
                 for e in entries if e["attention_item"]]
    others = [dict(finding(e, e.get("highlight") or e["text"]), tag=e["status_label"],
                   tone="warn" if e["status"] == "late" else "ok")
              for e in entries if e["text"] and not e["attention_item"]]
    missing = [{"name": e["name"], "workstream": e["workstream"], "status": e["status_label"]}
               for e in entries if not e["text"]]

    sched = content.get("schedule")
    flow = []
    if sched:
        flow = [f"Pedido a cada pessoa: {when(sched['ask_at'])}",
                f"Lembrete a quem não respondeu: {when(sched['remind_at'])}",
                f"Prazo de resposta: {when(sched['deadline_at'])}",
                f"Fim da carência: {when(sched['close_at'])}",
                "Compilação em ordem fixa e revisão do gestor",
                f"Publicação: {when(published_at)}"]

    week = date.fromisoformat(content["week_start"])
    executive = content.get("executive")
    return {
        "title": "Relatório semanal da equipe",
        "subtitle": f"Semana de {week:%d/%m/%Y} · cada item com a sua fonte",
        "kpis": [("Enviados", f"{k['submitted']} de {k['total']}"), ("Decisões", k["needs_decision"]),
                 ("Pendências", k["pending"])],
        "status": f"Aprovado e publicado em {when(published_at)} ({tz_label(tz_name)})"
                  f" · execução #{content['run_number']}",
        "summary": executive["summary"] if executive else None,
        "findings": decisions + others,
        "missing": missing,
        "originals": [{"anchor": anchor[e["name"]], "name": e["name"], "workstream": e["workstream"],
                       "status": e["status_label"], "text": e["text"] or "Sem resposta ao pedido."}
                      for e in entries],
        "history_title": "Envios no prazo por semana",
        "history": [{"label": f"{h['week_start']:%d/%m}", "value": h["on_time"], "total": h["total"],
                     "percent": round(100 * h["on_time"] / (h["total"] or 1))} for h in history],
        "flow": flow,
    }


def render_publication(content: dict[str, Any], link: str) -> tuple[str, str]:
    """E-mail (texto) da semana aprovada: o próprio painel, para quem lê fora do sistema.

    Só usa o conteúdo já aprovado (artefato publicado); nada é recalculado aqui.
    """
    k = content["kpis"]
    week = date.fromisoformat(content["week_start"])
    subject = f"Relatório semanal — semana de {week:%d/%m} · {k['submitted']} de {k['total']} enviados"
    parts = [
        f"Relatório semanal — semana de {week:%d/%m/%Y} (execução #{content['run_number']}), aprovado.",
        "",
    ]
    ex = content.get("executive")
    if ex:
        parts += ["RESUMO EXECUTIVO", ex["summary"], ""]
        if ex.get("decisions"):
            parts += ["PRECISAM DE DECISÃO"]
            parts += [f"- {d['item']} — levantado por {d['raised_by']} ({d['workstream']})" for d in ex["decisions"]]
            parts += [""]
        if ex.get("coverage_gaps"):
            gaps = ", ".join(f"{g['name']} ({g['status']})" for g in ex["coverage_gaps"])
            parts += [f"Sem resposta ou fora do prazo: {gaps}", ""]
    parts += ["RELATÓRIO DA EQUIPE", "", content["markdown"], "",
              "O book completo vai em anexo: abra no navegador, sem login.",
              f"Painel com o histórico: {link}"]
    return subject, "\n".join(parts)


def idempotency_key(workspace_id: str, blueprint_id: str, period_start: date) -> str:
    return hashlib.sha256(f"{workspace_id}|{blueprint_id}|{period_start.isoformat()}".encode()).hexdigest()[:32]


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

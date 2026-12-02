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
    deliver_weekday: int = Field(default=0, ge=0, le=6)          # 0 = segunda da semana seguinte
    deliver_time: time = time(8, 0)                              # em que manhã/hora chega

    @model_validator(mode="after")
    def _validate(self) -> "WeeklyParams":
        if self.deadline_time <= self.ask_time:
            raise ValueError("O prazo de resposta deve ser depois do horário do pedido.")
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
    return Schedule(ask_at, remind_at, deadline_at, deliver_at)


# ----------------------------------------------------------------------------
# Status por pessoa
# ----------------------------------------------------------------------------
class SubmissionStatus(StrEnum):
    ASKED = "asked"            # pedido enviado, prazo ainda aberto
    SUBMITTED = "submitted"    # entregue no prazo
    LATE = "late"              # entregue depois do prazo
    PENDING = "pending"        # prazo venceu sem resposta


STATUS_LABEL = {
    SubmissionStatus.ASKED: "Pedido",
    SubmissionStatus.SUBMITTED: "Entregue",
    SubmissionStatus.LATE: "Entregue com atraso",
    SubmissionStatus.PENDING: "Pendente",
}


def classify(received_at: datetime | None, deadline_at: datetime, now: datetime) -> SubmissionStatus:
    """Nunca estima conteúdo ausente: sem resposta vira 'Pedido' ou 'Pendente'."""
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
        out += [f"**{e.name}** `[{STATUS_LABEL[e.status]}]` _({origin})_", "> " + body.replace("\n", "\n> ")]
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


def idempotency_key(workspace_id: str, blueprint_id: str, period_start: date) -> str:
    return hashlib.sha256(f"{workspace_id}|{blueprint_id}|{period_start.isoformat()}".encode()).hexdigest()[:32]


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

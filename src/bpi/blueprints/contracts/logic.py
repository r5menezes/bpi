"""Blueprint 3.3 — Contratos e pagamentos: regras determinísticas (sem I/O).

Tudo o que é número, prazo e data fica aqui, em código testável: leitura do CSV,
vencimento, atraso, multa/juros, aging, régua de cobrança, reajuste e o book.
A IA (fase 2) só poderá redigir texto; nenhum valor nasce dela.

Regra de ouro: valor só entra na conta quando está escrito, sem ambiguidade.
"1.234" (milhar ou decimal?) é recusado com motivo, nunca adivinhado.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator, model_validator

BLUEPRINT_ID = "deals_payments"
ACTION_SEND = "send_receivables"

MAX_ROWS = 5000
MAX_FILE_BYTES = 2 * 1024 * 1024


# ----------------------------------------------------------------------------
# Configuração do workspace
# ----------------------------------------------------------------------------
class Debtor(BaseModel):
    """Sacado e o e-mail que recebe a cobrança (sem e-mail, não há cobrança)."""

    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=200)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip()
        if "@" not in v or " " in v:
            raise ValueError("E-mail do sacado inválido.")
        return v


class Terms(BaseModel):
    """Condições padrão; o contrato pode ter as suas (fase 2)."""

    fine_percent: Decimal = Field(default=Decimal("2"), ge=0, le=20)
    monthly_interest_percent: Decimal = Field(default=Decimal("1"), ge=0, le=20)
    # Dias em relação ao vencimento em que a régua fala com o sacado.
    dunning_days: list[int] = Field(default_factory=lambda: [-5, 0, 5], min_length=1, max_length=10)

    @field_validator("dunning_days")
    @classmethod
    def _days(cls, v: list[int]) -> list[int]:
        if any(d < -60 or d > 365 for d in v):
            raise ValueError("Dias da régua devem ficar entre -60 e 365.")
        return sorted(set(v))


class ContractsParams(BaseModel):
    recipients: list[str] = Field(default_factory=list)        # para quem vai o book aprovado
    approver_emails: list[str] = Field(default_factory=list)   # quem revisa
    debtors: list[Debtor] = Field(default_factory=list)        # nome -> e-mail de cobrança
    terms: Terms = Field(default_factory=Terms)
    renew_alert_days: int = Field(default=90, ge=0, le=730)    # aviso de renovação no book
    run_time: time = time(8, 0)                                # todo dia útil
    paid_window_days: int = Field(default=30, ge=1, le=365)    # "recebido no período"

    @model_validator(mode="after")
    def _validate(self) -> "ContractsParams":
        names = [d.name.strip().lower() for d in self.debtors]
        if len(set(names)) != len(names):
            raise ValueError("Há sacados com o mesmo nome.")
        return self


# ----------------------------------------------------------------------------
# Leitura de CSV (determinística, com linha e motivo de recusa)
# ----------------------------------------------------------------------------
class ParsedRow(BaseModel):
    line: int
    raw: str
    data: dict[str, Any]


class RejectedRow(BaseModel):
    line: int
    raw: str
    reason: str


@dataclass
class ParseResult:
    rows: list[ParsedRow] = field(default_factory=list)
    rejected: list[RejectedRow] = field(default_factory=list)
    columns: dict[str, str] = field(default_factory=dict)


def _norm(value: str) -> str:
    """Cabeçalho sem acento, minúsculo, com '_' no lugar de espaço/pontuação."""
    ascii_value = unicodedata.normalize("NFKD", value.replace("%", " pct ")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", ascii_value.strip().lower()).strip("_")


RECEIVABLE_ALIASES = {
    "external_id": ("numero", "numero_fatura", "fatura", "invoice", "invoice_number", "id"),
    "debtor_name": ("sacado", "cliente", "nome", "nome_sacado", "cliente_nome", "debtor"),
    "debtor_doc": ("documento", "cnpj", "cpf", "doc", "debtor_doc"),
    "due_date": ("vencimento", "data_vencimento", "due_date", "due"),
    "amount": ("valor", "valor_fatura", "amount", "total"),
    "paid": ("pago", "valor_pago", "paid", "paid_amount"),
    "paid_at": ("pagamento", "data_pagamento", "data_de_pagamento", "paid_at", "payment_date"),
}
CONTRACT_ALIASES = {
    "supplier_name": ("fornecedor", "prestador", "supplier", "supplier_name"),
    "description": ("descricao", "description", "servico", "objeto"),
    "ends_on": ("fim", "termino", "ends_on", "end_date", "vencimento", "vigencia_fim"),
    "notice_days": ("aviso_dias", "notice_days", "dias_aviso", "aviso"),
    "amount": ("valor", "valor_mensal", "amount", "valor_contrato"),
    "index_name": ("indice", "index", "index_name", "reajuste_indice"),
    "index_percent": ("indice_percentual", "indice_pct", "index_percent", "percentual", "reajuste_percentual"),
    "readjustment_on": ("reajuste_em", "readjustment_on", "data_reajuste"),
}


def _alias_map(aliases: dict[str, tuple[str, ...]]) -> dict[str, str]:
    return {alias: canonical for canonical, names in aliases.items() for alias in names}


def _delimiter(first_line: str) -> str:
    return ";" if first_line.count(";") > first_line.count(",") else ","


def _read(text: str) -> tuple[list[str], list[tuple[int, list[str]]]]:
    lines = text.lstrip("\ufeff").splitlines()
    if not lines:
        raise ValueError("Arquivo vazio.")
    reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=_delimiter(lines[0]))
    header: list[str] | None = None
    rows: list[tuple[int, list[str]]] = []
    for values in reader:
        if not any(v.strip() for v in values):
            continue
        if header is None:
            header = values
            continue
        rows.append((reader.line_num, values))
    if header is None:
        raise ValueError("Arquivo sem cabeçalho.")
    return header, rows


def _columns(header: list[str], aliases: dict[str, tuple[str, ...]], required: tuple[str, ...]) -> dict[str, int]:
    lookup = _alias_map(aliases)
    found: dict[str, int] = {}
    for i, name in enumerate(header):
        canonical = lookup.get(_norm(name))
        if canonical and canonical not in found:
            found[canonical] = i
    missing = [name for name in required if name not in found]
    if missing:
        raise ValueError("Colunas obrigatórias ausentes: " + ", ".join(missing) + ".")
    return found


def parse_date(raw: str) -> date:
    value = raw.strip()
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"data inválida ({raw.strip() or 'vazia'})")


def parse_money(raw: str) -> int:
    """Valor em reais -> centavos. Recusa formatos ambíguos em vez de adivinhar."""
    value = raw.strip().replace("\u00a0", "").replace("R$", "").replace(" ", "")
    if not value:
        raise ValueError("valor vazio")
    if value.startswith("-"):
        raise ValueError("valor negativo")
    if not re.fullmatch(r"[\d.,]+", value):
        raise ValueError(f"valor inválido ({raw.strip()})")
    normalized: str
    if "." in value and "," in value:
        if value.rfind(".") > value.rfind(","):
            normalized = value.replace(",", "")
        else:
            normalized = value.replace(".", "").replace(",", ".")
    elif value.count(",") == 1:
        whole, decimals = value.split(",")
        if not whole or not decimals.isdigit() or len(decimals) > 2:
            raise ValueError(f"valor ambíguo ({raw.strip()})")
        normalized = f"{whole}.{decimals}"
    elif value.count(".") == 1:
        whole, decimals = value.split(".")
        if not whole or not decimals.isdigit() or len(decimals) > 2:
            raise ValueError(f"valor ambíguo ({raw.strip()})")
        normalized = value
    elif "," in value or "." in value:
        raise ValueError(f"valor ambíguo ({raw.strip()})")
    else:
        normalized = value
    try:
        amount = Decimal(normalized)
    except InvalidOperation as exc:
        raise ValueError(f"valor inválido ({raw.strip()})") from exc
    cents = int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if cents <= 0:
        raise ValueError("valor deve ser maior que zero")
    return cents


def parse_percent(raw: str) -> Decimal:
    value = raw.strip().replace("%", "").replace("\u00a0", "").replace(" ", "")
    if not value:
        raise ValueError("percentual vazio")
    if "," in value:
        value = value.replace(".", "").replace(",", ".")
    try:
        pct = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(f"percentual inválido ({raw.strip()})") from exc
    if not (Decimal("-50") <= pct <= Decimal("100")):
        raise ValueError(f"percentual fora da faixa ({raw.strip()})")
    return pct


def _cell(values: list[str], index: int | None) -> str:
    if index is None or index < 0 or index >= len(values):
        return ""
    return values[index].strip()


def _raw_line(text: str, line: int) -> str:
    lines = text.splitlines()
    return lines[line - 1] if 0 < line <= len(lines) else ""


def parse_receivables(text: str) -> ParseResult:
    header, lines = _read(text)
    columns = _columns(header, RECEIVABLE_ALIASES,
                       ("external_id", "debtor_name", "due_date", "amount"))
    result = ParseResult(columns={k: header[v] for k, v in columns.items()})
    seen: set[str] = set()
    for line, values in lines:
        raw = _raw_line(text, line)
        try:
            external_id = _cell(values, columns["external_id"])
            if not external_id:
                raise ValueError("número da fatura vazio")
            if len(external_id) > 80:
                raise ValueError("número da fatura com mais de 80 caracteres")
            if external_id in seen:
                raise ValueError(f"fatura repetida no arquivo ({external_id})")
            debtor = _cell(values, columns["debtor_name"])
            if not debtor:
                raise ValueError("sacado vazio")
            due = parse_date(_cell(values, columns["due_date"]))
            amount = parse_money(_cell(values, columns["amount"]))
            paid_raw = _cell(values, columns.get("paid"))
            paid = parse_money(paid_raw) if paid_raw else 0
            if paid > amount:
                raise ValueError("pago maior que o valor da fatura")
            paid_at_raw = _cell(values, columns.get("paid_at"))
            paid_at = parse_date(paid_at_raw) if paid_at_raw else None
            if paid == 0 and paid_at is not None:
                raise ValueError("data de pagamento sem valor pago")
            seen.add(external_id)
            result.rows.append(ParsedRow(line=line, raw=raw, data={
                "external_id": external_id,
                "debtor_name": debtor,
                "debtor_doc": _cell(values, columns.get("debtor_doc")) or None,
                "due_date": due,
                "amount_cents": amount,
                "paid_cents": paid,
                "paid_at": paid_at,
            }))
        except ValueError as exc:
            result.rejected.append(RejectedRow(line=line, raw=raw, reason=str(exc)))
    return result


def parse_contracts(text: str) -> ParseResult:
    header, lines = _read(text)
    columns = _columns(header, CONTRACT_ALIASES, ("supplier_name",))
    result = ParseResult(columns={k: header[v] for k, v in columns.items()})
    seen: set[tuple[str, str]] = set()
    for line, values in lines:
        raw = _raw_line(text, line)
        try:
            supplier = _cell(values, columns["supplier_name"])
            if not supplier:
                raise ValueError("fornecedor vazio")
            description = _cell(values, columns.get("description"))
            key = (supplier.lower(), description.lower())
            if key in seen:
                raise ValueError(f"contrato repetido no arquivo ({supplier})")
            ends_raw = _cell(values, columns.get("ends_on"))
            ends_on = parse_date(ends_raw) if ends_raw else None
            notice_raw = _cell(values, columns.get("notice_days"))
            notice_days = int(notice_raw) if notice_raw else 0
            if not (0 <= notice_days <= 730):
                raise ValueError("aviso em dias fora da faixa (0 a 730)")
            amount_raw = _cell(values, columns.get("amount"))
            amount = parse_money(amount_raw) if amount_raw else None
            index_name = _cell(values, columns.get("index_name")) or None
            percent_raw = _cell(values, columns.get("index_percent"))
            index_percent = parse_percent(percent_raw) if percent_raw else None
            readjust_raw = _cell(values, columns.get("readjustment_on"))
            readjustment_on = parse_date(readjust_raw) if readjust_raw else None
            seen.add(key)
            result.rows.append(ParsedRow(line=line, raw=raw, data={
                "supplier_name": supplier,
                "description": description,
                "ends_on": ends_on,
                "notice_days": notice_days,
                "amount_cents": amount,
                "index_name": index_name,
                "index_percent": index_percent,
                "readjustment_on": readjustment_on,
            }))
        except ValueError as exc:
            result.rejected.append(RejectedRow(line=line, raw=raw, reason=str(exc)))
    return result


# ----------------------------------------------------------------------------
# Dinheiro e prazos
# ----------------------------------------------------------------------------
def brl(cents: int | None) -> str:
    if cents is None:
        return "—"
    value = Decimal(cents) / 100
    text = f"{value:,.2f}"
    return "R$ " + text.replace(",", "X").replace(".", ",").replace("X", ".")


def pct(value: Decimal) -> str:
    text = f"{value.normalize():f}".replace(".", ",")
    return f"{text}%"


@dataclass(frozen=True)
class Receivable:
    id: str
    external_id: str
    debtor_name: str
    due_date: date
    amount_cents: int
    paid_cents: int = 0
    paid_at: date | None = None
    debtor_doc: str | None = None
    source_file_id: str | None = None
    source_line: int | None = None
    raw: str | None = None
    last_dunned_at: date | None = None

    @property
    def outstanding_cents(self) -> int:
        return max(self.amount_cents - self.paid_cents, 0)

    def status(self, as_of: date) -> str:
        if self.outstanding_cents == 0:
            return "paid"
        return "overdue" if self.due_date < as_of else "open"

    def days_late(self, as_of: date) -> int:
        return max((as_of - self.due_date).days, 0)


@dataclass(frozen=True)
class Contract:
    id: str
    supplier_name: str
    description: str = ""
    ends_on: date | None = None
    notice_days: int = 0
    amount_cents: int | None = None
    index_name: str | None = None
    index_percent: Decimal | None = None
    readjustment_on: date | None = None
    source_file_id: str | None = None
    source_line: int | None = None
    raw: str | None = None


AGING_BUCKETS = ((1, 30, "1–30"), (31, 60, "31–60"), (61, 90, "61–90"), (91, None, "90+"))


def aging(receivables: list[Receivable], as_of: date) -> list[dict[str, Any]]:
    rows = []
    for low, high, label in AGING_BUCKETS:
        chosen = [
            r for r in receivables
            if r.status(as_of) == "overdue"
            and low <= r.days_late(as_of)
            and (high is None or r.days_late(as_of) <= high)
        ]
        rows.append({"label": label, "count": len(chosen),
                     "amount_cents": sum(r.outstanding_cents for r in chosen)})
    return rows


def amount_due(r: Receivable, terms: Terms, as_of: date) -> int:
    """Principal em aberto + multa (uma vez) + juros simples pro rata die."""
    principal = r.outstanding_cents
    days = r.days_late(as_of)
    if principal == 0 or days <= 0:
        return principal
    fine = Decimal(principal) * terms.fine_percent / 100
    interest = Decimal(principal) * terms.monthly_interest_percent / 100 * Decimal(days) / 30
    return principal + int((fine + interest).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _debtor_email(debtors: list[Debtor], name: str) -> str | None:
    wanted = name.strip().lower()
    return next((d.email for d in debtors if d.name.strip().lower() == wanted), None)


def draft_for(
    r: Receivable, terms: Terms, debtors: list[Debtor], as_of: date
) -> dict[str, Any] | None:
    """Cobrança pronta para o próximo degrau da régua que ainda não foi enviado.

    Sem e-mail do sacado, antes do primeiro degrau, ou já coberto o degrau atual:
    não há rascunho. O book mostra o motivo em `missing`.
    """
    if r.outstanding_cents == 0:
        return None
    days = (as_of - r.due_date).days
    reached = [d for d in terms.dunning_days if r.due_date + timedelta(days=d) <= as_of]
    if not reached:
        return None
    threshold = max(reached)
    threshold_date = r.due_date + timedelta(days=threshold)
    if r.last_dunned_at is not None and r.last_dunned_at >= threshold_date:
        return None
    recipient = _debtor_email(debtors, r.debtor_name)
    if recipient is None:
        return None
    due_value = amount_due(r, terms, as_of)
    kind = "reminder" if days < 0 else "overdue"
    if kind == "reminder":
        subject = f"Fatura {r.external_id} vence em {-days} dia(s)"
        lines = [
            f"Olá, {r.debtor_name}.",
            "",
            f"Lembrete: a fatura {r.external_id}, no valor de {brl(r.outstanding_cents)}, "
            f"vence em {r.due_date:%d/%m/%Y}.",
            "",
            "Se o pagamento já foi feito, desconsidere esta mensagem.",
        ]
    else:
        subject = f"Fatura {r.external_id} em aberto"
        lines = [
            f"Olá, {r.debtor_name}.",
            "",
            f"Identificamos que a fatura {r.external_id} venceu em {r.due_date:%d/%m/%Y} "
            f"e segue em aberto ({r.days_late(as_of)} dia(s) de atraso).",
            "",
            f"Valor atualizado: {brl(due_value)} "
            f"(principal {brl(r.outstanding_cents)}, multa de {pct(terms.fine_percent)} "
            f"e juros de {pct(terms.monthly_interest_percent)} ao mês).",
            "",
            "Se o pagamento já foi feito, por favor envie o comprovante para regularizarmos.",
        ]
    return {
        "receivable_id": r.id,
        "external_id": r.external_id,
        "debtor_name": r.debtor_name,
        "recipient": recipient,
        "subject": subject,
        "body": "\n".join(lines),
        "amount_cents": due_value,
        "kind": kind,
        "threshold_days": threshold,
    }


def renewal(c: Contract, as_of: date, alert_days: int) -> dict[str, Any] | None:
    """Contrato cujo aviso de não renovação entra na janela de alerta."""
    if c.ends_on is None:
        return None
    notice_deadline = c.ends_on - timedelta(days=c.notice_days)
    days = (notice_deadline - as_of).days
    if days > alert_days:
        return None
    new_amount = None
    if c.amount_cents is not None and c.index_percent is not None and c.readjustment_on is not None:
        factor = Decimal(1) + c.index_percent / 100
        new_amount = int((Decimal(c.amount_cents) * factor).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return {
        "status": "overdue" if days < 0 else "upcoming",
        "notice_deadline": notice_deadline,
        "days_to_notice": days,
        "new_amount_cents": new_amount,
        "readjustment_on": c.readjustment_on,
    }


# ----------------------------------------------------------------------------
# Análise e book
# ----------------------------------------------------------------------------
def analyze(
    receivables: list[Receivable],
    contracts: list[Contract],
    params: ContractsParams,
    as_of: date,
) -> dict[str, Any]:
    """Snapshot determinístico da posição. É o conteúdo do artefato aprovado."""
    open_rows = [r for r in receivables if r.outstanding_cents > 0]
    overdue = [r for r in open_rows if r.status(as_of) == "overdue"]
    due_soon = [r for r in open_rows if 0 <= (r.due_date - as_of).days <= 7]
    paid_since = as_of - timedelta(days=params.paid_window_days)
    paid = [r for r in receivables if r.paid_cents > 0 and r.paid_at and r.paid_at >= paid_since]
    drafts = [d for r in receivables if (d := draft_for(r, params.terms, params.debtors, as_of))]
    missing = []
    for r in open_rows:
        if _debtor_email(params.debtors, r.debtor_name) is None:
            missing.append({"name": f"Fatura {r.external_id}", "detail": "sacado sem e-mail cadastrado",
                            "status": "Cobrança não redigida"})
    for c in contracts:
        if c.ends_on is None:
            missing.append({"name": c.supplier_name, "detail": "contrato sem data de fim",
                            "status": "Sem alerta de renovação"})
        if c.amount_cents is not None and c.index_percent is None:
            missing.append({"name": c.supplier_name, "detail": "contrato sem percentual de reajuste",
                            "status": "Reajuste não calculado"})

    receivable_rows = []
    for r in receivables:
        due_value = amount_due(r, params.terms, as_of) if r.outstanding_cents else 0
        receivable_rows.append({
            "id": r.id, "external_id": r.external_id, "debtor_name": r.debtor_name,
            "debtor_doc": r.debtor_doc,
            "due_date": r.due_date.isoformat(), "amount_cents": r.amount_cents,
            "paid_cents": r.paid_cents, "outstanding_cents": r.outstanding_cents,
            "amount_due_cents": due_value, "status": r.status(as_of),
            "days_late": r.days_late(as_of) if r.status(as_of) == "overdue" else 0,
            "source_file_id": r.source_file_id, "source_line": r.source_line,
            "raw": r.raw, "last_dunned_at": r.last_dunned_at.isoformat() if r.last_dunned_at else None,
        })

    contract_rows = []
    for c in contracts:
        info = renewal(c, as_of, params.renew_alert_days)
        contract_rows.append({
            "id": c.id, "supplier_name": c.supplier_name, "description": c.description,
            "ends_on": c.ends_on.isoformat() if c.ends_on else None,
            "notice_days": c.notice_days, "amount_cents": c.amount_cents,
            "index_name": c.index_name,
            "index_percent": str(c.index_percent) if c.index_percent is not None else None,
            "readjustment_on": c.readjustment_on.isoformat() if c.readjustment_on else None,
            "source_file_id": c.source_file_id, "source_line": c.source_line, "raw": c.raw,
            "renewal": {**info, "notice_deadline": info["notice_deadline"].isoformat(),
                        "readjustment_on": info["readjustment_on"].isoformat()
                        if info["readjustment_on"] else None} if info else None,
        })

    kpis = {
        "open_cents": sum(r.outstanding_cents for r in open_rows),
        "overdue_cents": sum(r.outstanding_cents for r in overdue),
        "due_soon_cents": sum(r.outstanding_cents for r in due_soon),
        "paid_cents": sum(r.paid_cents for r in paid),
        "open_count": len(open_rows),
        "overdue_count": len(overdue),
        "paid_count": len(paid),
        "drafts": len(drafts),
    }
    content = {
        "as_of": as_of.isoformat(),
        "kpis": kpis,
        "aging": aging(receivables, as_of),
        "receivables": receivable_rows,
        "contracts": contract_rows,
        "drafts": drafts,
        "missing": missing,
    }
    content["markdown"] = render_markdown(content)
    return content


def render_markdown(content: dict[str, Any]) -> str:
    as_of = date.fromisoformat(content["as_of"])
    k = content["kpis"]
    out = [
        f"# Contratos e pagamentos — posição em {as_of:%d/%m/%Y}",
        f"**Em aberto:** {brl(k['open_cents'])} em {k['open_count']} fatura(s) · "
        f"**Vencido:** {brl(k['overdue_cents'])} em {k['overdue_count']} · "
        f"**Vence em 7 dias:** {brl(k['due_soon_cents'])} · "
        f"**Recebido em {content.get('paid_window_days', 30)} dias:** {brl(k['paid_cents'])}",
        "",
        "## Aging",
    ]
    out += [f"- {b['label']} dias: {brl(b['amount_cents'])} em {b['count']} fatura(s)"
            for b in content["aging"]]
    overdue = [r for r in content["receivables"] if r["status"] == "overdue"]
    out += ["", "## Faturas vencidas"]
    if overdue:
        for r in overdue:
            out.append(
                f"- Fatura {r['external_id']} · {r['debtor_name']} · venceu em "
                f"{date.fromisoformat(r['due_date']):%d/%m/%Y} · {brl(r['outstanding_cents'])} em aberto "
                f"· {r['days_late']} dia(s)"
            )
    else:
        out.append("- Nenhuma.")
    out += ["", "## Contratos na janela de aviso"]
    alerts = [c for c in content["contracts"] if c["renewal"]]
    if alerts:
        for c in alerts:
            r = c["renewal"]
            deadline = date.fromisoformat(r["notice_deadline"])
            out.append(f"- {c['supplier_name']} · termina em {date.fromisoformat(c['ends_on']):%d/%m/%Y} · "
                       f"aviso até {deadline:%d/%m/%Y}")
    else:
        out.append("- Nenhum.")
    out += ["", f"## Cobranças prontas ({len(content['drafts'])})"]
    out += [f"- {d['subject']} → {d['recipient']} · {brl(d['amount_cents'])}" for d in content["drafts"]] or ["- Nenhuma."]
    if content["missing"]:
        out += ["", "## Lacunas"]
        out += [f"- {m['name']}: {m['detail']} ({m['status']})" for m in content["missing"]]
    return "\n".join(out)


def build_book(
    content: dict[str, Any], run_number: int, published_at: str, tz_name: str,
    history: list[dict[str, Any]],
) -> dict[str, Any]:
    """Book no formato único (`bpi.core.book`); nada é recalculado."""
    tz = ZoneInfo(tz_name)
    as_of = date.fromisoformat(content["as_of"])

    def when(iso: str) -> str:
        from datetime import datetime
        return f"{datetime.fromisoformat(iso).astimezone(tz):%d/%m às %H:%M}"

    anchor = {}
    for i, r in enumerate(content["receivables"], 1):
        anchor[("r", r["external_id"])] = f"fatura-{i}"
    for i, c in enumerate(content["contracts"], 1):
        anchor[("c", c["supplier_name"], c["description"])] = f"contrato-{i}"

    findings = []
    for r in content["receivables"]:
        if r["status"] == "overdue":
            findings.append({
                "anchor": anchor[("r", r["external_id"])],
                "source": f"Fatura {r['external_id']} · {r['debtor_name']}"
                          + (f" · linha {r['source_line']}" if r["source_line"] else ""),
                "title": f"{brl(r['outstanding_cents'])} em aberto, {r['days_late']} dia(s) de atraso",
                "detail": f"Venceu em {date.fromisoformat(r['due_date']):%d/%m/%Y}. "
                          f"Valor atualizado {brl(r['amount_due_cents'])}.",
                "tag": "Vencido", "tone": "warn",
            })
        elif r["status"] == "open" and 0 <= (date.fromisoformat(r["due_date"]) - as_of).days <= 7:
            days = (date.fromisoformat(r["due_date"]) - as_of).days
            findings.append({
                "anchor": anchor[("r", r["external_id"])],
                "source": f"Fatura {r['external_id']} · {r['debtor_name']}"
                          + (f" · linha {r['source_line']}" if r["source_line"] else ""),
                "title": f"{brl(r['outstanding_cents'])} vence em {days} dia(s)",
                "detail": f"Vencimento em {date.fromisoformat(r['due_date']):%d/%m/%Y}.",
                "tag": "A vencer", "tone": "ok",
            })
    for c in content["contracts"]:
        info = c["renewal"]
        if not info:
            continue
        deadline = date.fromisoformat(info["notice_deadline"])
        days = info["days_to_notice"]
        findings.append({
            "anchor": anchor[("c", c["supplier_name"], c["description"])],
            "source": f"Contrato · {c['supplier_name']}"
                      + (f" · linha {c['source_line']}" if c["source_line"] else ""),
            "title": f"Aviso até {deadline:%d/%m/%Y}"
                     + (f" (venceu há {-days} dia(s))" if days < 0 else f" (em {days} dia(s))"),
            "detail": f"Contrato termina em {date.fromisoformat(c['ends_on']):%d/%m/%Y}; "
                      f"aviso de {c['notice_days']} dia(s)."
                      + (f" Reajuste previsto para {brl(info['new_amount_cents'])}."
                         if info.get("new_amount_cents") else ""),
            "tag": "Renovação", "tone": "warn" if days < 0 else "ok",
        })

    k = content["kpis"]
    summary = (
        f"{k['open_count']} fatura(s) em aberto somam {brl(k['open_cents'])}; "
        f"{k['overdue_count']} estão vencidas ({brl(k['overdue_cents'])}). "
        f"{k['drafts']} cobrança(s) pronta(s) para aprovação; "
        f"recebido nos últimos {30} dias: {brl(k['paid_cents'])}."
    )
    return {
        "title": "Contratos e pagamentos",
        "subtitle": f"Posição em {as_of:%d/%m/%Y} · cada valor aponta para a linha do arquivo de origem",
        "kpis": [
            ("A receber", brl(k["open_cents"])),
            ("Vencido", brl(k["overdue_cents"])),
            ("Vence em 7 dias", brl(k["due_soon_cents"])),
            ("Cobranças prontas", str(k["drafts"])),
        ],
        "status": f"Aprovado e publicado em {when(published_at)} · execução #{run_number}",
        "summary": summary,
        "findings": findings,
        "missing": [{"name": m["name"], "workstream": m["detail"], "status": m["status"]}
                    for m in content["missing"]],
        "originals": [
            {"anchor": anchor[("r", r["external_id"])], "name": f"Fatura {r['external_id']}",
             "workstream": r["debtor_name"],
             "status": {"paid": "Paga", "open": "Em aberto", "overdue": "Vencida"}[r["status"]],
             "text": r["raw"] or f"{brl(r['amount_cents'])} · vence {date.fromisoformat(r['due_date']):%d/%m/%Y}"}
            for r in content["receivables"]
        ] + [
            {"anchor": anchor[("c", c["supplier_name"], c["description"])],
             "name": f"Contrato · {c['supplier_name']}", "workstream": c["description"] or "—",
             "status": "Sem fim" if not c["ends_on"] else f"Termina {date.fromisoformat(c['ends_on']):%d/%m/%Y}",
             "text": c["raw"] or "—"}
            for c in content["contracts"]
        ],
        "history_title": "Vencido por execução",
        "history": [
            {"label": f"{date.fromisoformat(h['as_of']):%d/%m}", "value": h["overdue_cents"],
             "total": h["open_cents"] or 1,
             "percent": round(100 * h["overdue_cents"] / (h["open_cents"] or 1))}
            for h in history
        ],
        "flow": [
            "Arquivo CSV enviado pelo gestor, guardado com hash e linha de origem",
            f"Posição calculada em código em {as_of:%d/%m/%Y}",
            "Cobranças e avisos redigidos (texto fixo; nenhum valor inventado)",
            "Aprovação do gestor antes de qualquer envio",
            f"Publicação em {when(published_at)}",
        ],
    }


def render_publication(content: dict[str, Any], link: str) -> tuple[str, str]:
    as_of = date.fromisoformat(content["as_of"])
    k = content["kpis"]
    subject = (f"Contratos e pagamentos — {as_of:%d/%m} · "
               f"{brl(k['overdue_cents'])} vencidos")
    body = "\n".join([
        f"Posição de {as_of:%d/%m/%Y}, aprovada.",
        "",
        content["markdown"],
        "",
        f"Cobranças prontas: {k['drafts']} (enviadas só depois da aprovação).",
        "O book completo vai em anexo: abra no navegador, sem login.",
        f"Painel: {link}",
    ])
    return subject, body


def sha256_text(text: str) -> str:
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

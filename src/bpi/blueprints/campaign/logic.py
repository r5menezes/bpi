"""Regras puras do blueprint 3.5: leitura de exports e book de campanha."""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from hashlib import sha256
from typing import Any

from pydantic import BaseModel, Field, model_validator

BLUEPRINT_ID = "campaign_report"
ACTION_SEND = "send_campaign_book"
MAX_ROWS = 5000
MAX_FILE_BYTES = 2 * 1024 * 1024


class CampaignParams(BaseModel):
    channels: list[str] = Field(default_factory=list, min_length=1)
    recipients: list[str] = Field(default_factory=list)
    approver_emails: list[str] = Field(default_factory=list)
    engagement_target_percent: float = Field(default=80, ge=0, le=10000)
    run_time: str = "08:00"

    @model_validator(mode="after")
    def validate_channels(self) -> "CampaignParams":
        self.channels = [c.strip() for c in self.channels if c.strip()]
        if not self.channels:
            raise ValueError("Configure ao menos um canal.")
        return self


class CampaignRow(BaseModel):
    channel: str
    post_date: date
    post_id: str
    post_title: str
    impressions: int = Field(ge=0)
    clicks: int = Field(ge=0)
    engagements: int = Field(ge=0)
    followers: int | None = Field(default=None, ge=0)
    source_line: int = 0
    raw: str = ""


class RejectedRow(BaseModel):
    line: int
    raw: str
    reason: str


@dataclass
class ParseResult:
    rows: list[CampaignRow] = field(default_factory=list)
    rejected: list[RejectedRow] = field(default_factory=list)


def _norm(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")


ALIASES = {
    "channel": ("canal", "channel", "rede"),
    "post_date": ("data", "data_postagem", "date", "published_at"),
    "post_id": ("id", "post_id", "publicacao", "post"),
    "post_title": ("titulo", "título", "post_titulo", "post_title", "nome"),
    "impressions": ("impressoes", "impressions", "alcance", "views"),
    "clicks": ("cliques", "clicks"),
    "engagements": ("engajamentos", "engagements", "interacoes", "interactions"),
    "followers": ("seguidores", "followers"),
}


def _date(value: str) -> date:
    value = value.strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            pass
    raise ValueError("data inválida")


def _integer(value: str) -> int:
    value = value.strip().replace(".", "").replace(",", "")
    if not value or not value.isdigit():
        raise ValueError("número inteiro inválido")
    return int(value)


def parse_export(text: str, *, channel: str | None = None) -> ParseResult:
    sample = text[:4096]
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=";,	").delimiter
    except csv.Error:
        delimiter = ";"
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    headers = {_norm(h): h for h in (reader.fieldnames or [])}
    found: dict[str, str] = {}
    for key, names in ALIASES.items():
        for name in names:
            if _norm(name) in headers:
                found[key] = headers[_norm(name)]
                break
    required = ("post_date", "post_id", "impressions", "clicks", "engagements")
    missing = [key for key in required if key not in found]
    if missing:
        raise ValueError("Colunas obrigatórias ausentes: " + ", ".join(missing))
    result = ParseResult()
    for line, raw in enumerate(reader, 2):
        original = delimiter.join(str(raw.get(h, "")) for h in (reader.fieldnames or []))
        try:
            result.rows.append(CampaignRow(
                channel=(channel or raw.get(found.get("channel", ""), "")).strip(),
                post_date=_date(raw[found["post_date"]]),
                post_id=raw[found["post_id"]].strip(),
                post_title=(raw.get(found.get("post_title", ""), "") or raw[found["post_id"]]).strip(),
                impressions=_integer(raw[found["impressions"]]),
                clicks=_integer(raw[found["clicks"]]),
                engagements=_integer(raw[found["engagements"]]),
                followers=_integer(raw[found["followers"]]) if found.get("followers") and raw.get(found["followers"], "").strip() else None,
                source_line=line,
                raw=original,
            ))
        except (ValueError, TypeError) as exc:
            result.rejected.append(RejectedRow(line=line, raw=original, reason=str(exc)))
    return result


def sha256_text(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def _rate(value: int, total: int) -> float:
    return round(value * 100 / total, 2) if total else 0.0


def analyze(rows: list[CampaignRow], params: CampaignParams, period_start: date,
            previous: list[CampaignRow] | None = None) -> dict[str, Any]:
    current = [r for r in rows if period_start <= r.post_date < period_start.fromordinal(period_start.toordinal() + 7)]
    previous = previous or []
    channels = []
    for channel in params.channels:
        group = [r for r in current if r.channel.casefold() == channel.casefold()]
        old = [r for r in previous if r.channel.casefold() == channel.casefold()]
        impressions = sum(r.impressions for r in group)
        clicks = sum(r.clicks for r in group)
        engagements = sum(r.engagements for r in group)
        old_engagements = sum(r.engagements for r in old)
        channels.append({
            "channel": channel, "posts": len(group), "impressions": impressions,
            "clicks": clicks, "engagements": engagements,
            "engagement_rate": _rate(engagements, impressions),
            "previous_engagements": old_engagements,
            "variation_percent": round((engagements - old_engagements) * 100 / old_engagements, 2) if old_engagements else None,
        })
    top = sorted(current, key=lambda r: (r.engagements, r.impressions), reverse=True)[:5]
    missing = [{"name": channel, "detail": "Nenhum export no período.", "status": "Não lido"}
               for channel in params.channels if not any(r["channel"] == channel and r["posts"] for r in channels)]
    return {
        "as_of": period_start.isoformat(), "period_start": period_start.isoformat(),
        "kpis": {
            "channels": len(params.channels), "posts": len(current),
            "impressions": sum(r.impressions for r in current),
            "clicks": sum(r.clicks for r in current),
            "engagements": sum(r.engagements for r in current),
            "engagement_rate": _rate(sum(r.engagements for r in current), sum(r.impressions for r in current)),
            "target_percent": params.engagement_target_percent,
        },
        "channels": channels,
        "top_posts": [r.model_dump(mode="json") for r in top],
        "missing": missing,
        "originals": [],
        "summary": "",
    }


def build_book(content: dict[str, Any], run_number: int, published_at: str,
               history: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    k = content["kpis"]
    findings = []
    for channel in content["channels"]:
        findings.append({
            "anchor": f"channel-{_norm(channel['channel'])}", "source": channel["channel"],
            "title": f"{channel['posts']} postagem(ns) analisada(s)",
            "tag": f"{channel['engagement_rate']}% de engajamento",
            "tone": "ok" if channel["posts"] else "warn",
            "detail": f"{channel['impressions']:,} impressões · {channel['clicks']:,} cliques · "
                      f"{channel['engagements']:,} engajamentos".replace(",", "."),
        })
    return {
        "title": "Book de campanha", "subtitle": f"Semana de {content['period_start']} · rodada #{run_number}",
        "kpis": [("Impressões", f"{k['impressions']:,}".replace(",", ".")),
                 ("Cliques", f"{k['clicks']:,}".replace(",", ".")),
                 ("Engajamentos", f"{k['engagements']:,}".replace(",", ".")),
                 ("Taxa", f"{k['engagement_rate']}%")],
        "status": f"Meta de engajamento: {k['target_percent']}%. Publicado em {published_at}.",
        "summary": content.get("summary") or "A posição foi calculada a partir dos exports enviados.",
        "findings": findings, "missing": content.get("missing", []),
        "originals": content.get("originals", []),
        "history_title": "Histórico de engajamento", "history": history or [],
        "flow": ["Export enviado", "Métricas validadas em código", "Book revisado", "Publicação aprovada"],
    }

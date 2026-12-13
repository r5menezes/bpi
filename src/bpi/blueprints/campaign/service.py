"""Orquestração do blueprint 3.5 — campanha."""
from __future__ import annotations

import os
import uuid
from datetime import date, datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import psycopg

from bpi.blueprints.campaign import logic as L
from bpi.core import audit, book, queue
from bpi.core.outbox import queue_message
from bpi.core.workspaces import Forbidden, member_role
from bpi.db import J, workspace_tx

PUBLISHED = "published"
REJECTED = "rejected"


class NotFound(Exception):
    pass


class InvalidState(Exception):
    pass


def base_url() -> str:
    return os.environ.get("BPI_BASE_URL", "http://localhost:8000").rstrip("/")


def _config(conn: psycopg.Connection) -> dict[str, Any]:
    row = conn.execute(
        "select * from blueprint_config where blueprint_id = %s and enabled order by version desc limit 1",
        (L.BLUEPRINT_ID,),
    ).fetchone()
    if row is None:
        raise NotFound("Blueprint de campanha não configurado neste workspace.")
    return row


def _decode(content: bytes) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("latin-1")


def ingest(conn: psycopg.Connection, workspace_id: uuid.UUID, channel: str,
           filename: str, content: bytes, actor: str) -> dict[str, Any]:
    if not channel.strip():
        raise ValueError("Informe o canal do export.")
    if not content or len(content) > L.MAX_FILE_BYTES:
        raise ValueError("Arquivo vazio ou acima de 2 MB.")
    text = _decode(content)
    parsed = L.parse_export(text, channel=channel)
    if not parsed.rows and not parsed.rejected:
        raise ValueError("O arquivo não tem linhas de dados.")
    if len(parsed.rows) > L.MAX_ROWS:
        raise ValueError(f"Mais de {L.MAX_ROWS} linhas; divida o arquivo.")
    digest = L.sha256_text(text)
    with workspace_tx(conn, workspace_id):
        old = conn.execute("select id from campaign_ingest where sha256 = %s", (digest,)).fetchone()
        if old:
            return {"duplicate": True, "rows_imported": 0, "rows_rejected": 0, "rejected": []}
        file_id = conn.execute(
            "insert into campaign_ingest (workspace_id, channel, filename, sha256, byte_size, content,"
            " rows_read, rows_imported, rows_rejected, rejected, imported_by)"
            " values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id",
            (workspace_id, channel[:80], filename[:200], digest, len(content), text,
             len(parsed.rows) + len(parsed.rejected), len(parsed.rows), len(parsed.rejected),
             J([r.model_dump() for r in parsed.rejected[:50]]), actor),
        ).fetchone()["id"]
        for row in parsed.rows:
            conn.execute(
                "insert into campaign_metric (workspace_id, ingest_id, channel, post_date, post_id,"
                " post_title, impressions, clicks, engagements, followers, source_line, raw)"
                " values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
                " on conflict (workspace_id, channel, post_date, post_id) do update set"
                " post_title=excluded.post_title, impressions=excluded.impressions, clicks=excluded.clicks,"
                " engagements=excluded.engagements, followers=excluded.followers, ingest_id=excluded.ingest_id,"
                " source_line=excluded.source_line, raw=excluded.raw",
                (workspace_id, file_id, row.channel, row.post_date, row.post_id, row.post_title,
                 row.impressions, row.clicks, row.engagements, row.followers, row.source_line, row.raw),
            )
            conn.execute(
                "insert into evidence (workspace_id, source_kind, source_ref, locator, snippet, sha256)"
                " values (%s,'campaign_csv',%s,%s,%s,%s)",
                (workspace_id, str(file_id), f"linha {row.source_line}", row.raw[:500], L.sha256_text(row.raw)),
            )
        audit.log(conn, workspace_id, actor, "campaign.ingest", f"campaign_ingest:{file_id}",
                  after={"channel": channel, "rows_imported": len(parsed.rows),
                         "rows_rejected": len(parsed.rejected)})
        return {"duplicate": False, "rows_imported": len(parsed.rows),
                "rows_rejected": len(parsed.rejected),
                "rejected": [r.model_dump() for r in parsed.rejected[:50]]}


def _load_rows(conn: psycopg.Connection, since: date | None = None) -> list[L.CampaignRow]:
    sql = "select * from campaign_metric"
    args: tuple[Any, ...] = ()
    if since:
        sql += " where post_date >= %s"
        args = (since,)
    rows = conn.execute(sql + " order by post_date, channel, post_id", args).fetchall()
    return [L.CampaignRow(
        channel=r["channel"], post_date=r["post_date"], post_id=r["post_id"],
        post_title=r["post_title"], impressions=r["impressions"], clicks=r["clicks"],
        engagements=r["engagements"], followers=r["followers"], source_line=r["source_line"],
        raw=r["raw"]) for r in rows]


def start_run(conn: psycopg.Connection, workspace_id: uuid.UUID, as_of: date,
              *, trigger: str = "schedule", now: datetime | None = None) -> tuple[uuid.UUID, bool]:
    now = now or datetime.now(timezone.utc)
    with workspace_tx(conn, workspace_id):
        cfg = _config(conn)
        key = f"{L.BLUEPRINT_ID}:{as_of.isoformat()}"
        row = conn.execute(
            "insert into workflow_run (workspace_id, blueprint_config_id, run_number, trigger, status, idempotency_key, period_start)"
            " select %s,%s,coalesce(max(r.run_number),0)+1,%s,'collecting',%s,%s from workflow_run r"
            " where r.workspace_id=%s on conflict (workspace_id,idempotency_key) do nothing returning id",
            (workspace_id, cfg["id"], trigger, key, as_of, workspace_id),
        ).fetchone()
        if row is None:
            row = conn.execute("select id from workflow_run where idempotency_key = %s", (key,)).fetchone()
            return row["id"], False
        queue.enqueue(conn, workspace_id, "campaign.compile", {"run_id": str(row["id"])}, now,
                      dedupe_key=f"campaign.compile:{row['id']}")
        return row["id"], True


def compile_run(conn: psycopg.Connection, workspace_id: uuid.UUID, run_id: uuid.UUID | str,
                now: datetime) -> uuid.UUID:
    with workspace_tx(conn, workspace_id):
        run = conn.execute("select r.*, c.params, c.approval_policy from workflow_run r join blueprint_config c on c.id=r.blueprint_config_id where r.id=%s for update", (run_id,)).fetchone()
        if run is None:
            raise NotFound("Execução não encontrada.")
        if run["status"] != "collecting":
            art = conn.execute("select id from artifact where run_id=%s and kind='campaign_book' order by version desc limit 1", (run_id,)).fetchone()
            if not art:
                raise InvalidState("Execução já encerrada sem book.")
            return art["id"]
        params = L.CampaignParams.model_validate(run["params"])
        rows = _load_rows(conn)
        content = L.analyze(rows, params, run["period_start"])
        content["run_number"] = run["run_number"]
        art_id = conn.execute(
            "insert into artifact (workspace_id,run_id,kind,version,content) select %s,%s,'campaign_book',coalesce(max(version),0)+1,%s from artifact where run_id=%s returning id",
            (workspace_id, run_id, J(content), run_id)).fetchone()["id"]
        approval = conn.execute(
            "insert into approval_request (workspace_id,run_id,action,payload) values (%s,%s,%s,%s) returning id",
            (workspace_id, run_id, L.ACTION_SEND, J({"artifact_id": str(art_id)}))).fetchone()["id"]
        conn.execute("update workflow_run set status='awaiting_approval' where id=%s", (run_id,))
        for email in params.approver_emails:
            queue_message(conn, workspace_id, email, "Book de campanha pronto para revisão",
                          f"Revisar: {base_url()}/w/{workspace_id}/campaign", related_run=run_id)
        audit.log(conn, workspace_id, "system", "campaign.compiled", f"workflow_run:{run_id}",
                  after={"artifact_id": str(art_id), "approval_id": str(approval)})
        return art_id


def run_now(conn: psycopg.Connection, workspace_id: uuid.UUID, now: datetime) -> uuid.UUID:
    with workspace_tx(conn, workspace_id):
        tz = conn.execute("select timezone from workspace").fetchone()["timezone"]
    run_id, _ = start_run(conn, workspace_id, now.astimezone(ZoneInfo(tz)).date(), trigger="manual", now=now)
    return compile_run(conn, workspace_id, run_id, now)


def pending_approvals(conn: psycopg.Connection, workspace_id: uuid.UUID) -> list[dict[str, Any]]:
    with workspace_tx(conn, workspace_id):
        return conn.execute(
            "select a.id,a.requested_at,a.payload,r.run_number,r.period_start,art.content from approval_request a"
            " join workflow_run r on r.id=a.run_id join artifact art on art.id=(a.payload->>'artifact_id')::uuid"
            " where a.action=%s and a.status='pending' order by a.requested_at", (L.ACTION_SEND,)).fetchall()


def decide(conn: psycopg.Connection, workspace_id: uuid.UUID, approval_id: uuid.UUID | str,
           actor_email: str, approve: bool, now: datetime, comment: str | None = None) -> str:
    with workspace_tx(conn, workspace_id):
        appr = conn.execute(
            "select a.*, a.status as approval_status, a.id as approval_id, r.*, r.id as run_id, c.params from approval_request a join workflow_run r on r.id=a.run_id"
            " join blueprint_config c on c.id=r.blueprint_config_id where a.id=%s and a.action=%s for update",
            (approval_id, L.ACTION_SEND)).fetchone()
        if appr is None:
            raise NotFound("Aprovação não encontrada.")
        member = member_role(conn, actor_email)
        params = L.CampaignParams.model_validate(appr["params"])
        if not member or member[1] not in {"admin", "gestor"} or (
                params.approver_emails and actor_email.lower() not in {e.lower() for e in params.approver_emails}):
            audit.log(conn, workspace_id, actor_email, "approval.denied", f"approval_request:{approval_id}")
            raise Forbidden("Seu papel não permite aprovar este book.")
        if appr["approval_status"] != "pending":
            raise InvalidState(f"Aprovação já decidida ({appr['approval_status']}).")
        if not approve and not (comment or "").strip():
            raise ValueError("Para recusar, escreva o motivo.")
        conn.execute("update approval_request set status=%s,decided_by=%s,decided_at=%s,comment=%s where id=%s",
                     ("approved" if approve else "rejected", member[0], now, comment, approval_id))
        if not approve:
            conn.execute("update workflow_run set status='rejected',finished_at=%s where id=%s", (now, appr["run_id"]))
            return REJECTED
        art_id = appr["payload"]["artifact_id"]
        content = conn.execute("update artifact set published=true,published_at=%s where id=%s returning content", (now, art_id)).fetchone()["content"]
        conn.execute("update workflow_run set status='published',finished_at=%s where id=%s", (now, appr["run_id"]))
        rendered = book.render(L.build_book(content, appr["run_number"], now.isoformat()))
        for recipient in params.recipients:
            queue_message(conn, workspace_id, recipient, "Book de campanha publicado",
                          f"Book de campanha: {base_url()}/w/{workspace_id}/campaign",
                          related_run=appr["run_id"], attachment=(f"campanha-{appr['period_start']}.html", rendered))
        audit.log(conn, workspace_id, actor_email, "campaign.published", f"artifact:{art_id}")
        return PUBLISHED


def board(conn: psycopg.Connection, workspace_id: uuid.UUID) -> list[dict[str, Any]]:
    with workspace_tx(conn, workspace_id):
        return conn.execute("select a.id,a.content,a.published_at,r.run_number,r.period_start from artifact a join workflow_run r on r.id=a.run_id where a.kind='campaign_book' and a.published order by r.period_start desc").fetchall()


def tick_schedules(conn: psycopg.Connection, now: datetime) -> int:
    rows = conn.execute("select c.workspace_id,c.params,w.timezone from blueprint_config c join workspace w on w.id=c.workspace_id where c.blueprint_id=%s and c.enabled", (L.BLUEPRINT_ID,)).fetchall()
    started = 0
    for row in rows:
        try:
            params = L.CampaignParams.model_validate(row["params"])
            local = now.astimezone(ZoneInfo(row["timezone"]))
            hour, minute = [int(x) for x in params.run_time.split(":")]
            if local.weekday() < 5 and (local.hour, local.minute) >= (hour, minute):
                _, created = start_run(conn, row["workspace_id"], local.date(), now=now)
                started += int(created)
        except Exception:
            continue
    return started


JOB_HANDLERS = {"campaign.compile": lambda conn, ws, payload, now: compile_run(conn, ws, payload["run_id"], now)}

"""Blueprint 3.3 — orquestração com banco: ingestão, rodada diária, aprovação e publicação.

Nada sai para o sacado sem aprovação. O book só entra no painel depois do "sim".
O CSV original fica guardado com hash; cada linha importada vira evidência.
"""
from __future__ import annotations

import os
import uuid
from datetime import date, datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import psycopg

from bpi.blueprints.contracts import logic as L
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


def _latest_config(conn: psycopg.Connection) -> dict[str, Any] | None:
    return conn.execute(
        "select * from blueprint_config where blueprint_id = %s and enabled order by version desc limit 1",
        (L.BLUEPRINT_ID,),
    ).fetchone()


def _tz(conn: psycopg.Connection) -> str:
    return conn.execute("select timezone from workspace").fetchone()["timezone"]


def _params(conn: psycopg.Connection) -> L.ContractsParams:
    cfg = _latest_config(conn)
    if cfg is None:
        raise NotFound("Blueprint de contratos e pagamentos não configurado neste workspace.")
    return L.ContractsParams.model_validate(cfg["params"])


# ----------------------------------------------------------------------------
# 1) Ingestão de CSV (fase 1; o original fica guardado)
# ----------------------------------------------------------------------------
def _decode(content: bytes) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("latin-1")


def ingest(
    conn: psycopg.Connection, workspace_id: uuid.UUID, kind: str, filename: str,
    content: bytes, actor: str,
) -> dict[str, Any]:
    """Lê o arquivo, guarda o original e faz upsert por chave natural.

    Reenviar o MESMO arquivo (mesmo hash) não duplica nada. Linha inválida não
    entra e volta com motivo; o resto do arquivo é importado.
    """
    if kind not in ("receivables", "contracts"):
        raise ValueError("Tipo de arquivo inválido.")
    if not content:
        raise ValueError("Arquivo vazio.")
    if len(content) > L.MAX_FILE_BYTES:
        raise ValueError("Arquivo acima de 2 MB; divida em partes.")
    text = _decode(content)
    parsed = L.parse_receivables(text) if kind == "receivables" else L.parse_contracts(text)
    if not parsed.rows and not parsed.rejected:
        raise ValueError("O arquivo não tem linhas de dados.")
    if len(parsed.rows) > L.MAX_ROWS:
        raise ValueError(f"Mais de {L.MAX_ROWS} linhas; divida o arquivo.")

    digest = L.sha256_text(text)
    with workspace_tx(conn, workspace_id):
        existing = conn.execute(
            "select id from ingest_file where sha256 = %s", (digest,)
        ).fetchone()
        if existing:
            return {"duplicate": True, "file_id": str(existing["id"]), "kind": kind,
                    "rows_read": 0, "rows_imported": 0, "rows_rejected": 0, "rejected": []}
        file_id = conn.execute(
            "insert into ingest_file (workspace_id, kind, filename, sha256, byte_size, content,"
            " rows_read, rows_imported, rows_rejected, rejected, imported_by)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id",
            (workspace_id, kind, filename[:200], digest, len(content), text,
             len(parsed.rows) + len(parsed.rejected), len(parsed.rows), len(parsed.rejected),
             J([r.model_dump() for r in parsed.rejected[:50]]), actor),
        ).fetchone()["id"]

        for row in parsed.rows:
            d = row.data
            if kind == "receivables":
                conn.execute(
                    "insert into receivable (workspace_id, external_id, debtor_name, debtor_doc, due_date,"
                    " amount_cents, paid_cents, paid_at, source_file_id, source_line, raw)"
                    " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                    " on conflict (workspace_id, external_id) do update set"
                    " debtor_name = excluded.debtor_name, debtor_doc = excluded.debtor_doc,"
                    " due_date = excluded.due_date, amount_cents = excluded.amount_cents,"
                    " paid_cents = excluded.paid_cents, paid_at = excluded.paid_at,"
                    " source_file_id = excluded.source_file_id, source_line = excluded.source_line,"
                    " raw = excluded.raw, updated_at = now()",
                    (workspace_id, d["external_id"], d["debtor_name"], d["debtor_doc"], d["due_date"],
                     d["amount_cents"], d["paid_cents"], d["paid_at"], file_id, row.line, row.raw),
                )
            else:
                conn.execute(
                    "insert into contract (workspace_id, supplier_name, description, ends_on, notice_days,"
                    " amount_cents, index_name, index_percent, readjustment_on, source_file_id, source_line, raw)"
                    " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                    " on conflict (workspace_id, supplier_name, description) do update set"
                    " ends_on = excluded.ends_on, notice_days = excluded.notice_days,"
                    " amount_cents = excluded.amount_cents, index_name = excluded.index_name,"
                    " index_percent = excluded.index_percent, readjustment_on = excluded.readjustment_on,"
                    " source_file_id = excluded.source_file_id, source_line = excluded.source_line,"
                    " raw = excluded.raw, updated_at = now()",
                    (workspace_id, d["supplier_name"], d["description"], d["ends_on"], d["notice_days"],
                     d["amount_cents"], d["index_name"], d["index_percent"], d["readjustment_on"],
                     file_id, row.line, row.raw),
                )
            conn.execute(
                "insert into evidence (workspace_id, source_kind, source_ref, locator, snippet, sha256)"
                " values (%s, %s, %s, %s, %s, %s)",
                (workspace_id, f"{kind}_csv", str(file_id), f"linha {row.line}",
                 row.raw[:500], L.sha256_text(row.raw)),
            )

        audit.log(conn, workspace_id, actor, "ingest.imported", f"ingest_file:{file_id}", after={
            "kind": kind, "filename": filename, "sha256": digest,
            "rows_imported": len(parsed.rows), "rows_rejected": len(parsed.rejected),
        })
        return {
            "duplicate": False, "file_id": str(file_id), "kind": kind,
            "rows_read": len(parsed.rows) + len(parsed.rejected),
            "rows_imported": len(parsed.rows),
            "rows_rejected": len(parsed.rejected),
            "rejected": [r.model_dump() for r in parsed.rejected[:50]],
        }


def latest_ingests(conn: psycopg.Connection, workspace_id: uuid.UUID, limit: int = 6) -> list[dict[str, Any]]:
    with workspace_tx(conn, workspace_id):
        return conn.execute(
            "select f.id, f.kind, f.filename, f.rows_imported, f.rows_rejected,"
            " to_char(f.imported_at at time zone w.timezone, 'DD/MM/YYYY HH24:MI') as imported_label"
            " from ingest_file f join workspace w on w.id = f.workspace_id"
            " order by f.imported_at desc limit %s",
            (limit,),
        ).fetchall()


# ----------------------------------------------------------------------------
# 2) Rodada diária: calcula a posição e abre a aprovação
# ----------------------------------------------------------------------------
def _load_rows(conn: psycopg.Connection) -> tuple[list[L.Receivable], list[L.Contract]]:
    receivables = [
        L.Receivable(
            id=str(r["id"]), external_id=r["external_id"], debtor_name=r["debtor_name"],
            debtor_doc=r["debtor_doc"], due_date=r["due_date"], amount_cents=r["amount_cents"],
            paid_cents=r["paid_cents"], paid_at=r["paid_at"],
            source_file_id=str(r["source_file_id"]) if r["source_file_id"] else None,
            source_line=r["source_line"], raw=r["raw"], last_dunned_at=r["last_dunned_at"],
        )
        for r in conn.execute("select * from receivable order by due_date, external_id").fetchall()
    ]
    contracts = [
        L.Contract(
            id=str(c["id"]), supplier_name=c["supplier_name"], description=c["description"],
            ends_on=c["ends_on"], notice_days=c["notice_days"], amount_cents=c["amount_cents"],
            index_name=c["index_name"], index_percent=c["index_percent"],
            readjustment_on=c["readjustment_on"],
            source_file_id=str(c["source_file_id"]) if c["source_file_id"] else None,
            source_line=c["source_line"], raw=c["raw"],
        )
        for c in conn.execute("select * from contract order by supplier_name, description").fetchall()
    ]
    return receivables, contracts


def start_run(
    conn: psycopg.Connection, workspace_id: uuid.UUID, as_of: date, *,
    trigger: str = "schedule", now: datetime | None = None,
) -> tuple[uuid.UUID, bool]:
    """Abre a rodada do dia (idempotente). Devolve (run_id, criada?)."""
    now = now or datetime.now(timezone.utc)
    with workspace_tx(conn, workspace_id):
        cfg = _latest_config(conn)
        if cfg is None:
            raise NotFound("Blueprint de contratos e pagamentos não configurado neste workspace.")
        key = f"{L.BLUEPRINT_ID}:{as_of.isoformat()}"
        conn.execute("select pg_advisory_xact_lock(hashtext(%s))",
                     (f"{workspace_id}|{L.BLUEPRINT_ID}",))
        row = conn.execute(
            "insert into workflow_run (workspace_id, blueprint_config_id, run_number, trigger, status,"
            " idempotency_key, period_start)"
            " select %s, %s, coalesce(max(r.run_number), 0) + 1, %s, 'collecting', %s, %s"
            "   from workflow_run r join blueprint_config c on c.id = r.blueprint_config_id"
            "  where c.blueprint_id = %s"
            " on conflict (workspace_id, idempotency_key) do nothing returning id",
            (workspace_id, cfg["id"], trigger, key, as_of, L.BLUEPRINT_ID),
        ).fetchone()
        if row is None:
            existing = conn.execute("select id from workflow_run where idempotency_key = %s", (key,)).fetchone()
            return existing["id"], False
        run_id = row["id"]
        queue.enqueue(conn, workspace_id, "contracts.compile", {"run_id": str(run_id)}, now,
                      dedupe_key=f"contracts.compile:{run_id}")
        audit.log(conn, workspace_id, "system", "run.started", f"workflow_run:{run_id}",
                  after={"as_of": as_of.isoformat(), "blueprint": L.BLUEPRINT_ID})
        return run_id, True


def _history(conn: psycopg.Connection, before: date) -> list[dict[str, Any]]:
    rows = conn.execute(
        "select a.content from artifact a join workflow_run r on r.id = a.run_id"
        " where a.kind = 'receivables_book' and a.published and r.period_start < %s"
        " order by r.period_start desc limit 8",
        (before,),
    ).fetchall()
    return [{"as_of": r["content"]["as_of"], "overdue_cents": r["content"]["kpis"]["overdue_cents"],
             "open_cents": r["content"]["kpis"]["open_cents"]} for r in reversed(rows)]


def compile_run(
    conn: psycopg.Connection, workspace_id: uuid.UUID, run_id: uuid.UUID | str, now: datetime
) -> uuid.UUID | None:
    """Calcula a posição, grava o book e pede aprovação. Idempotente."""
    with workspace_tx(conn, workspace_id):
        run = conn.execute(
            "select r.*, c.params, c.approval_policy from workflow_run r"
            " join blueprint_config c on c.id = r.blueprint_config_id where r.id = %s for update of r",
            (run_id,),
        ).fetchone()
        if run is None:
            raise NotFound("Execução não encontrada.")
        if run["status"] != "collecting":
            art = conn.execute(
                "select id from artifact where run_id = %s and kind = 'receivables_book'"
                " order by version desc limit 1", (run_id,)
            ).fetchone()
            if art is None:
                raise InvalidState(f"Execução em estado {run['status']} sem book.")
            return art["id"]

        params = L.ContractsParams.model_validate(run["params"])
        receivables, contracts = _load_rows(conn)
        as_of = run["period_start"]
        content = L.analyze(receivables, contracts, params, as_of)
        content["paid_window_days"] = params.paid_window_days
        for f in conn.execute(
            "select filename, rows_rejected, rejected from ingest_file where rows_rejected > 0"
            " order by imported_at desc limit 3"
        ).fetchall():
            reasons = "; ".join(f"linha {r['line']}: {r['reason']}" for r in f["rejected"][:3])
            content["missing"].append({
                "name": f["filename"],
                "detail": f"{f['rows_rejected']} linha(s) recusada(s) — {reasons}",
                "status": "Não lido",
            })
        content["run_number"] = run["run_number"]
        art_id = conn.execute(
            "insert into artifact (workspace_id, run_id, kind, version, content)"
            " select %s, %s, 'receivables_book', coalesce(max(version), 0) + 1, %s"
            "   from artifact where run_id = %s and kind = 'receivables_book' returning id",
            (workspace_id, run_id, J(content), run_id),
        ).fetchone()["id"]

        for r in receivables:
            conn.execute(
                "insert into evidence (workspace_id, run_id, source_kind, source_ref, locator, snippet, sha256)"
                " values (%s, %s, 'receivable', %s, %s, %s, %s)",
                (workspace_id, run_id, r.id,
                 f"linha {r.source_line} do arquivo" if r.source_line else "arquivo de origem",
                 (r.raw or "")[:500], L.sha256_text(r.raw or rf"{r.external_id}|{r.amount_cents}")),
            )
        for c in contracts:
            conn.execute(
                "insert into evidence (workspace_id, run_id, source_kind, source_ref, locator, snippet, sha256)"
                " values (%s, %s, 'contract', %s, %s, %s, %s)",
                (workspace_id, run_id, c.id,
                 f"linha {c.source_line} do arquivo" if c.source_line else "arquivo de origem",
                 (c.raw or "")[:500], L.sha256_text(c.raw or f"{c.supplier_name}|{c.ends_on}")),
            )

        approval_id = conn.execute(
            "insert into approval_request (workspace_id, run_id, action, payload) values (%s, %s, %s, %s)"
            " returning id",
            (workspace_id, run_id, L.ACTION_SEND,
             J({"artifact_id": str(art_id), "drafts": content["drafts"]})),
        ).fetchone()["id"]
        conn.execute("update workflow_run set status = 'awaiting_approval' where id = %s", (run_id,))

        k = content["kpis"]
        for email in params.approver_emails:
            queue_message(
                conn, workspace_id, email,
                f"Contratos e pagamentos pronto para revisão — {L.brl(k['overdue_cents'])} vencidos",
                f"{k['open_count']} fatura(s) em aberto; {k['drafts']} cobrança(s) pronta(s).\n"
                f"Revisar e aprovar: {base_url()}/w/{workspace_id}/approvals\n",
                related_run=run_id,
            )
        audit.log(conn, workspace_id, "system", "run.compiled", f"workflow_run:{run_id}",
                  after={"artifact_id": art_id, "approval_id": approval_id, "kpis": k})
        return art_id


def run_now(conn: psycopg.Connection, workspace_id: uuid.UUID, now: datetime) -> uuid.UUID:
    """Cria (se preciso) e compila a rodada de hoje; usado pelo botão do painel."""
    with workspace_tx(conn, workspace_id):
        tz = ZoneInfo(_tz(conn))
    as_of = now.astimezone(tz).date()
    run_id, _ = start_run(conn, workspace_id, as_of, trigger="manual", now=now)
    art_id = compile_run(conn, workspace_id, run_id, now)
    if art_id is None:
        raise InvalidState("A rodada não gerou book.")
    return art_id


# ----------------------------------------------------------------------------
# 3) Aprovação → cobranças + publicação
# ----------------------------------------------------------------------------
def pending_approvals(conn: psycopg.Connection, workspace_id: uuid.UUID) -> list[dict[str, Any]]:
    with workspace_tx(conn, workspace_id):
        return conn.execute(
            "select a.id, a.requested_at, a.payload, r.run_number, r.period_start, art.content"
            " from approval_request a join workflow_run r on r.id = a.run_id"
            " join artifact art on art.id = (a.payload->>'artifact_id')::uuid"
            " where a.action = %s and a.status = 'pending' order by a.requested_at",
            (L.ACTION_SEND,),
        ).fetchall()


def _publish(conn: psycopg.Connection, workspace_id: Any, run: dict[str, Any], art_id: str,
             params: L.ContractsParams, now: datetime, actor: str) -> None:
    content = conn.execute(
        "update artifact set published = true, published_at = %s where id = %s returning content",
        (now, art_id),
    ).fetchone()["content"]
    conn.execute("update workflow_run set status = 'published', finished_at = %s where id = %s",
                 (now, run["id"]))
    tz_name = _tz(conn)
    history = _history(conn, run["period_start"])
    html = book.render(L.build_book(content, run["run_number"], now.isoformat(), tz_name, history))
    subject, body = L.render_publication(content, f"{base_url()}/w/{workspace_id}/receivables")
    for email in params.recipients:
        queue_message(conn, workspace_id, email, subject, body, related_run=run["id"],
                      attachment=(f"contratos-e-pagamentos-{content['as_of']}.html", html))
    audit.log(conn, workspace_id, actor, "artifact.published", f"artifact:{art_id}",
              after={"link": f"/w/{workspace_id}/receivables"})


def decide(
    conn: psycopg.Connection, workspace_id: uuid.UUID, approval_id: uuid.UUID | str,
    actor_email: str, approve: bool, now: datetime, comment: str | None = None,
) -> str:
    try:
        return _decide(conn, workspace_id, approval_id, actor_email, approve, now, comment)
    except Forbidden:
        with workspace_tx(conn, workspace_id):
            audit.log(conn, workspace_id, actor_email, "approval.denied",
                      f"approval_request:{approval_id}")
        raise


def _decide(
    conn: psycopg.Connection, workspace_id: uuid.UUID, approval_id: uuid.UUID | str,
    actor_email: str, approve: bool, now: datetime, comment: str | None,
) -> str:
    comment = (comment or "").strip() or None
    with workspace_tx(conn, workspace_id):
        appr = conn.execute(
            "select a.*, c.approval_policy, c.params, r.period_start, r.run_number"
            " from approval_request a join workflow_run r on r.id = a.run_id"
            " join blueprint_config c on c.id = r.blueprint_config_id"
            " where a.id = %s and a.action = %s for update of a",
            (approval_id, L.ACTION_SEND),
        ).fetchone()
        if appr is None:
            raise NotFound("Aprovação não encontrada.")
        member = member_role(conn, actor_email)
        allowed = appr["approval_policy"].get("approver_roles", ["admin", "gestor"])
        if member is None or member[1] not in allowed:
            raise Forbidden("Seu papel não permite aprovar este book.")
        params = L.ContractsParams.model_validate(appr["params"])
        approvers = {e.strip().lower() for e in params.approver_emails}
        if approvers and actor_email.strip().lower() not in approvers:
            raise Forbidden("Você não está na lista de aprovadores deste book.")
        if appr["status"] != "pending":
            raise InvalidState(f"Aprovação já decidida ({appr['status']}).")
        if not approve and not comment:
            raise ValueError("Para recusar, escreva o motivo.")
        if comment and len(comment) > 500:
            raise ValueError("O comentário pode ter no máximo 500 caracteres.")

        user_id, _ = member
        conn.execute(
            "update approval_request set status = %s, decided_by = %s, decided_at = %s, comment = %s"
            " where id = %s",
            ("approved" if approve else "rejected", user_id, now, comment, approval_id),
        )
        audit.log(conn, workspace_id, actor_email,
                  f"approval.{'approved' if approve else 'rejected'}",
                  f"approval_request:{approval_id}", after={"comment": comment})

        run = conn.execute("select * from workflow_run where id = %s", (appr["run_id"],)).fetchone()
        if not approve:
            conn.execute("update workflow_run set status = 'rejected', finished_at = %s where id = %s",
                         (now, run["id"]))
            return REJECTED

        # Publica o book e envia só as cobranças cuja fatura continua em aberto.
        art_id = appr["payload"]["artifact_id"]
        _publish(conn, workspace_id, run, art_id, params, now, actor_email)
        tz = ZoneInfo(_tz(conn))
        dunned_on = now.astimezone(tz).date()
        sent = 0
        for draft in appr["payload"].get("drafts", []):
            still_open = conn.execute(
                "select 1 from receivable where id = %s and paid_cents < amount_cents",
                (draft["receivable_id"],),
            ).fetchone()
            if not still_open:
                continue
            queue_message(conn, workspace_id, draft["recipient"], draft["subject"], draft["body"],
                          related_run=run["id"])
            conn.execute("update receivable set last_dunned_at = %s, updated_at = now() where id = %s",
                         (dunned_on, draft["receivable_id"]))
            sent += 1
        audit.log(conn, workspace_id, actor_email, "dunning.queued", f"workflow_run:{run['id']}",
                  after={"sent": sent})
        return PUBLISHED


# ----------------------------------------------------------------------------
# 4) Leitura: painel e agendador
# ----------------------------------------------------------------------------
def board(conn: psycopg.Connection, workspace_id: uuid.UUID) -> list[dict[str, Any]]:
    with workspace_tx(conn, workspace_id):
        return conn.execute(
            "select a.id, a.content, a.published_at, r.run_number, r.period_start"
            " from artifact a join workflow_run r on r.id = a.run_id"
            " where a.kind = 'receivables_book' and a.published order by r.period_start desc"
        ).fetchall()


def board_book(conn: psycopg.Connection, workspace_id: uuid.UUID, runs: list[dict[str, Any]],
               selected: dict[str, Any]) -> dict[str, Any]:
    with workspace_tx(conn, workspace_id):
        tz = _tz(conn)
    history = [{"as_of": r["content"]["as_of"], "overdue_cents": r["content"]["kpis"]["overdue_cents"],
                "open_cents": r["content"]["kpis"]["open_cents"]}
               for r in reversed([r for r in runs if r["period_start"] <= selected["period_start"]][:8])]
    return L.build_book(selected["content"], selected["run_number"], selected["published_at"].isoformat(),
                        tz, history)


def tick_schedules(conn: psycopg.Connection, now: datetime) -> int:
    """Todo dia útil, no horário configurado, abre a rodada do dia (idempotente)."""
    rows = conn.execute(
        "select c.workspace_id, c.params, w.timezone from blueprint_config c"
        " join workspace w on w.id = c.workspace_id"
        " where c.blueprint_id = %s and c.enabled"
        "   and c.version = (select max(version) from blueprint_config c2"
        "                      where c2.workspace_id = c.workspace_id and c2.blueprint_id = c.blueprint_id)",
        (L.BLUEPRINT_ID,),
    ).fetchall()
    started = 0
    for r in rows:
        try:
            params = L.ContractsParams.model_validate(r["params"])
            local = now.astimezone(ZoneInfo(r["timezone"]))
            if local.weekday() >= 5 or local.time() < params.run_time:
                continue
            _, created = start_run(conn, r["workspace_id"], local.date(), trigger="schedule", now=now)
            started += int(created)
        except Exception:  # noqa: BLE001 — um workspace inválido não derruba o agendador
            continue
    return started


JOB_HANDLERS = {
    "contracts.compile": lambda conn, ws, payload, now: compile_run(conn, ws, payload["run_id"], now),
}

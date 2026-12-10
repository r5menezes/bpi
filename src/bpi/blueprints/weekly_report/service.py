"""Blueprint 3.1 — orquestração com banco: rodada, coleta, compilação, aprovação e publicação."""
from __future__ import annotations

import json
import os
import secrets
import uuid
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import psycopg

from bpi import llm
from bpi.blueprints.weekly_report import logic as L
from bpi.core import audit, book, queue
from bpi.core.outbox import queue_message
from bpi.core.workspaces import Forbidden, member_role
from bpi.db import J, workspace_tx

ACTION_PUBLISH = "publish_weekly_report"

# Limites alinhados ao formulário e ao banco (checkin_response).
MAX_ANSWER_CHARS = 3000
MAX_ATTENTION_CHARS = 500
MAX_TEXT_CHARS = 10000


class NotFound(Exception):
    pass


class CycleClosed(Exception):
    """A rodada já foi compilada; novas respostas não entram mais."""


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


# ----------------------------------------------------------------------------
# 1) Abrir rodada (idempotente por workspace + semana)
# ----------------------------------------------------------------------------
def start_cycle(
    conn: psycopg.Connection, workspace_id: uuid.UUID, week_start: date, *, trigger: str = "schedule"
) -> uuid.UUID:
    with workspace_tx(conn, workspace_id):
        cfg = _latest_config(conn)
        if cfg is None:
            raise NotFound("Blueprint de relatório semanal não configurado neste workspace.")
        params = L.WeeklyParams.model_validate(cfg["params"])
        sched = L.build_schedule(week_start, _tz(conn), params)
        key = L.idempotency_key(str(workspace_id), L.BLUEPRINT_ID, week_start)
        # Serializa a abertura por workspace+blueprint (não por semana): rodadas de semanas
        # diferentes abertas ao mesmo tempo também não podem repetir o run_number.
        conn.execute("select pg_advisory_xact_lock(hashtext(%s))", (f"{workspace_id}|{L.BLUEPRINT_ID}",))

        run_number = conn.execute(
            "select coalesce(max(r.run_number), 0) + 1 as n from workflow_run r"
            " join blueprint_config c on c.id = r.blueprint_config_id where c.blueprint_id = %s",
            (L.BLUEPRINT_ID,),
        ).fetchone()["n"]
        row = conn.execute(
            "insert into workflow_run (workspace_id, blueprint_config_id, run_number, trigger, status,"
            " idempotency_key, period_start) values (%s, %s, %s, %s, 'collecting', %s, %s)"
            " on conflict (workspace_id, idempotency_key) do nothing returning id",
            (workspace_id, cfg["id"], run_number, trigger, key, week_start),
        ).fetchone()
        if row is None:  # rodada desta semana já existe
            return conn.execute("select id from workflow_run where idempotency_key = %s", (key,)).fetchone()["id"]
        run_id = row["id"]

        cycle_id = conn.execute(
            "insert into checkin_cycle (workspace_id, run_id, week_start, ask_at, remind_at, deadline_at,"
            " deliver_at, close_at, questions, workstream_order)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id",
            (workspace_id, run_id, week_start, sched.ask_at, sched.remind_at, sched.deadline_at,
             sched.deliver_at, sched.close_at, J(params.questions), J(params.workstream_order)),
        ).fetchone()["id"]

        for p in params.participants:
            req_id = conn.execute(
                "insert into checkin_request (workspace_id, cycle_id, participant_name, contact, channel,"
                " workstream, token) values (%s, %s, %s, %s, %s, %s, %s) returning id",
                (workspace_id, cycle_id, p.name, p.contact, p.channel, p.workstream, secrets.token_urlsafe(24)),
            ).fetchone()["id"]
            queue.enqueue(conn, workspace_id, "weekly.ask", {"request_id": str(req_id)}, sched.ask_at,
                          dedupe_key=f"weekly.ask:{req_id}")

        queue.enqueue(conn, workspace_id, "weekly.remind", {"run_id": str(run_id)}, sched.remind_at,
                      dedupe_key=f"weekly.remind:{run_id}")
        # Compila no fim da carência (ou no prazo, sem carência); deliver_at é o horário de publicação.
        queue.enqueue(conn, workspace_id, "weekly.compile", {"run_id": str(run_id), "round": 0}, sched.close_at,
                      dedupe_key=f"weekly.compile:{run_id}")
        audit.log(conn, workspace_id, "system", "run.started", f"workflow_run:{run_id}",
                  after={"week_start": week_start, "run_number": run_number, "participants": len(params.participants)})
        return run_id


# ----------------------------------------------------------------------------
# 2) Pedido e lembrete (jobs)
# ----------------------------------------------------------------------------
def outbound_channel(participant_channel: str) -> str:
    """Canal do outbox para falar com o participante.

    'web' significa "responde pelo link", então o pedido vai por e-mail. Os demais
    (whatsapp, slack, teams...) vão pelo próprio canal, se houver conector configurado.
    """
    return "email" if participant_channel == "web" else participant_channel


def _checkin_link(token: str) -> str:
    return f"{base_url()}/c/{token}"


def handle_ask(conn: psycopg.Connection, workspace_id: uuid.UUID, payload: dict[str, Any], now: datetime) -> None:
    with workspace_tx(conn, workspace_id):
        r = conn.execute(
            "select q.*, c.deadline_at, c.questions, run.status as run_status, run.id as run_id"
            " from checkin_request q join checkin_cycle c on c.id = q.cycle_id"
            " join workflow_run run on run.id = c.run_id where q.id = %s",
            (payload["request_id"],),
        ).fetchone()
        if r is None or r["run_status"] != "collecting" or r["asked_at"] is not None:
            return  # idempotente: já pedido ou rodada encerrada
        tz = ZoneInfo(_tz(conn))
        questions = "\n".join(f"- {q}" for q in r["questions"])
        body = (
            f"Olá, {r['participant_name']}!\n\n"
            f"Sua atualização semanal ({r['workstream']}) até {r['deadline_at'].astimezone(tz):%d/%m às %H:%M}:\n"
            f"{questions}\n\nResponda pelo link (privado, só seu): {_checkin_link(r['token'])}\n"
        )
        channel = outbound_channel(r["channel"])
        queue_message(conn, workspace_id, r["contact"], "Sua atualização semanal", body,
                      channel=channel, related_run=r["run_id"])
        conn.execute("update checkin_request set asked_at = %s where id = %s", (now, r["id"]))
        audit.log(conn, workspace_id, "system", "checkin.asked", f"checkin_request:{r['id']}")


def handle_remind(conn: psycopg.Connection, workspace_id: uuid.UUID, payload: dict[str, Any], now: datetime) -> None:
    with workspace_tx(conn, workspace_id):
        rows = conn.execute(
            "select q.* , c.deadline_at from checkin_request q join checkin_cycle c on c.id = q.cycle_id"
            " join workflow_run run on run.id = c.run_id"
            " where run.id = %s and run.status = 'collecting' and q.reminded_at is null"
            " and not exists (select 1 from checkin_response x where x.request_id = q.id)",
            (payload["run_id"],),
        ).fetchall()
        tz = ZoneInfo(_tz(conn))
        for r in rows:
            body = (
                f"Olá, {r['participant_name']}! Lembrete: a atualização semanal fecha "
                f"{r['deadline_at'].astimezone(tz):%d/%m às %H:%M}.\n{_checkin_link(r['token'])}\n"
            )
            channel = outbound_channel(r["channel"])
            queue_message(conn, workspace_id, r["contact"], "Lembrete: atualização semanal", body,
                          channel=channel, related_run=payload["run_id"])
            conn.execute("update checkin_request set reminded_at = %s where id = %s", (now, r["id"]))
        audit.log(conn, workspace_id, "system", "checkin.reminded", f"workflow_run:{payload['run_id']}",
                  after={"reminded": len(rows)})


# ----------------------------------------------------------------------------
# 3) Resposta pelo link web (público, via token)
# ----------------------------------------------------------------------------
def _lookup(conn: psycopg.Connection, token: str) -> dict[str, Any]:
    row = conn.execute("select * from checkin_lookup(%s)", (token,)).fetchone()
    if row is None:
        raise NotFound("Link de atualização inválido.")
    return row


def checkin_context(conn: psycopg.Connection, token: str) -> dict[str, Any]:
    ref = _lookup(conn, token)
    with workspace_tx(conn, ref["workspace_id"]):
        row = conn.execute(
            "select q.participant_name, q.workstream, c.questions, c.deadline_at, c.close_at, c.week_start,"
            " run.status as run_status, w.name as workspace_name, w.timezone,"
            " q.revision_requested_at, c.revision_round, c.revision_deadline_at, c.revision_comment,"
            " last.answers as last_answers, last.attention_item as last_attention"
            " from checkin_request q join checkin_cycle c on c.id = q.cycle_id"
            " join workflow_run run on run.id = c.run_id join workspace w on w.id = q.workspace_id"
            " left join lateral (select x.answers, x.attention_item from checkin_response x"
            "   where x.request_id = q.id order by x.received_at desc, x.created_at desc limit 1) last on true"
            " where q.id = %s",
            (ref["request_id"],),
        ).fetchone()
        ctx = dict(row)
        # Quem foi chamado a corrigir vê o comentário do gestor e o novo prazo.
        ctx["in_revision"] = ctx["revision_requested_at"] is not None and ctx["run_status"] == "collecting"
        # Última resposta, alinhada às perguntas: corrigir não obriga a reescrever tudo.
        by_question = {p["question"]: p["answer"] for p in (ctx.pop("last_answers") or [])}
        ctx["previous_answers"] = [by_question.get(q, "") for q in ctx["questions"]]
        ctx["previous_attention"] = ctx.pop("last_attention") or ""
        return ctx


def response_block(ctx: dict[str, Any], now: datetime) -> str | None:
    """Motivo pelo qual a pessoa não pode responder agora; None se pode.

    Regra única para a página e para a gravação. Vale o horário, não só o status:
    entre o fim da janela e o worker compilar, nada mais entra.
    - Rodada normal: até o fim da carência (`close_at`).
    - Rodada devolvida: só quem o gestor chamou, e só até o prazo da correção.
    """
    if ctx["run_status"] != "collecting":
        return "Esta rodada já foi fechada para revisão."
    if ctx["revision_round"] > 0:
        if ctx["revision_requested_at"] is None:
            return ("O relatório desta semana está em revisão pelo gestor; "
                    "só quem foi chamado para corrigir pode enviar agora.")
        if now >= ctx["revision_deadline_at"]:
            return "O prazo para a correção terminou."
        return None
    if now >= ctx["close_at"]:
        return "O prazo desta rodada terminou."
    return None


def record_response(
    conn: psycopg.Connection,
    token: str,
    answers: list[str],
    attention_item: str | None,
    now: datetime,
    *,
    channel: str = "web",
) -> uuid.UUID:
    ref = _lookup(conn, token)
    with workspace_tx(conn, ref["workspace_id"]):
        ctx = conn.execute(
            "select c.id as cycle_id, c.questions, c.revision_round, c.revision_deadline_at, c.close_at,"
            " q.revision_requested_at, run.id as run_id, run.status as run_status"
            " from checkin_request q join checkin_cycle c on c.id = q.cycle_id"
            " join workflow_run run on run.id = c.run_id where q.id = %s for update of run",
            (ref["request_id"],),
        ).fetchone()
        blocked = response_block(ctx, now)
        if blocked:
            raise CycleClosed(blocked)
        questions = ctx["questions"]
        if len(answers) != len(questions):
            raise ValueError("Número de respostas diferente do número de perguntas.")
        cleaned = [str(a).strip() for a in answers]
        if any(len(a) > MAX_ANSWER_CHARS for a in cleaned):
            raise ValueError(f"Cada resposta pode ter no máximo {MAX_ANSWER_CHARS} caracteres.")
        pairs = [{"question": q, "answer": a} for q, a in zip(questions, cleaned)]
        if not any(p["answer"] for p in pairs):
            raise ValueError("Responda pelo menos uma pergunta.")
        # Texto preservado nas palavras da pessoa; só concatenamos com as perguntas.
        text = "\n".join(f"{p['question']} {p['answer']}" for p in pairs if p["answer"])
        if len(text) > MAX_TEXT_CHARS:
            raise ValueError(
                f"O conjunto das respostas passou de {MAX_TEXT_CHARS} caracteres; "
                "reduza o texto e envie novamente."
            )
        attention = (attention_item or "").strip() or None
        if attention and len(attention) > MAX_ATTENTION_CHARS:
            raise ValueError(
                f"O item de atenção pode ter no máximo {MAX_ATTENTION_CHARS} caracteres."
            )
        resp_id = conn.execute(
            "insert into checkin_response (workspace_id, request_id, received_at, channel, answers, text,"
            " attention_item) values (%s, %s, %s, %s, %s, %s, %s) returning id",
            (ref["workspace_id"], ref["request_id"], now, channel, J(pairs), text, attention),
        ).fetchone()["id"]
        audit.log(conn, ref["workspace_id"], f"participant:{ref['request_id']}", "checkin.responded",
                  f"checkin_response:{resp_id}", after={"channel": channel, "has_attention": bool(attention)})
        if ctx["revision_round"] > 0:
            _compile_early_if_revised(conn, ref["workspace_id"], ctx, now)
        return resp_id


def _compile_early_if_revised(conn: psycopg.Connection, workspace_id: Any, ctx: dict[str, Any], now: datetime) -> None:
    """Na revisão, se todos os devolvidos já corrigiram, recompila sem esperar o prazo."""
    missing = conn.execute(
        "select count(*) as n from checkin_request q where q.cycle_id = %s and q.revision_requested_at is not null"
        " and not exists (select 1 from checkin_response x where x.request_id = q.id"
        "                  and x.received_at >= q.revision_requested_at)",
        (ctx["cycle_id"],),
    ).fetchone()["n"]
    if missing == 0:
        queue.enqueue(conn, workspace_id, "weekly.compile",
                      {"run_id": str(ctx["run_id"]), "round": ctx["revision_round"]}, now,
                      dedupe_key=f"weekly.compile:{ctx['run_id']}:r{ctx['revision_round']}:ready")


# ----------------------------------------------------------------------------
# 4) Compilar (ordem fixa) e pedir aprovação
# ----------------------------------------------------------------------------
def _entries(conn: psycopg.Connection, cycle: dict[str, Any], params: L.WeeklyParams, now: datetime) -> list[L.Entry]:
    """Última resposta de cada participante, já classificada e na ordem fixa (dentro de workspace_tx)."""
    rows = conn.execute(
        "select q.participant_name, q.workstream, q.channel, q.revision_requested_at,"
        " resp.id as response_id, resp.received_at, resp.text, resp.attention_item,"
        " resp.channel as resp_channel, resp.answers,"
        " (select min(x.received_at) from checkin_response x where x.request_id = q.id) as first_received_at"
        " from checkin_request q left join lateral ("
        "   select * from checkin_response x where x.request_id = q.id"
        "   order by x.received_at desc, x.created_at desc limit 1) resp on true"
        " where q.cycle_id = %s",
        (cycle["id"],),
    ).fetchall()

    def revision(r: dict[str, Any]) -> str | None:
        asked = r["revision_requested_at"]
        if asked is None:
            return None
        return "done" if r["received_at"] is not None and r["received_at"] >= asked else "requested"

    entries = [
        L.Entry(
            name=r["participant_name"],
            workstream=r["workstream"],
            channel=r["resp_channel"] or r["channel"],
            # Pontualidade pela primeira resposta: corrigir depois de devolvido não vira atraso.
            status=L.classify(r["first_received_at"], cycle["deadline_at"], now),
            text=r["text"],
            received_at=r["received_at"],
            attention_item=r["attention_item"],
            response_id=str(r["response_id"]) if r["response_id"] else None,
            revision=revision(r),
            highlight=next((p["answer"] for p in (r["answers"] or []) if p["answer"]), None),
        )
        for r in rows
    ]
    return L.order_entries(entries, params.workstream_order)


def _entries_fingerprint(entries: list[L.Entry]) -> str:
    """Identifica exatamente os dados usados no executivo (não só o texto do resumo)."""
    payload = json.dumps([e.to_dict() for e in entries], sort_keys=True, ensure_ascii=False)
    return L.sha256_text(payload)


def _executive_draft(
    conn: psycopg.Connection, workspace_id: uuid.UUID, run_id: uuid.UUID | str, now: datetime
) -> tuple[dict[str, Any] | None, str | None]:
    """Fase 1 (transação curta, sem lock): rascunho executivo e impressão digital dos dados."""
    with workspace_tx(conn, workspace_id):
        run = conn.execute(
            "select r.status, c.params from workflow_run r"
            " join blueprint_config c on c.id = r.blueprint_config_id where r.id = %s",
            (run_id,),
        ).fetchone()
        if run is None or run["status"] != "collecting":
            return None, None
        params = L.WeeklyParams.model_validate(run["params"])
        if not params.executive_version:
            return None, None
        cycle = conn.execute("select * from checkin_cycle where run_id = %s", (run_id,)).fetchone()
        if cycle is None:
            return None, None
        entries = _entries(conn, cycle, params, now)
        return L.draft_executive_fallback(entries), _entries_fingerprint(entries)


def compile_cycle(
    conn: psycopg.Connection, workspace_id: uuid.UUID, run_id: uuid.UUID | str, now: datetime,
    *, expected_round: int | None = None,
) -> uuid.UUID | None:
    """Compila e pede aprovação. Com `expected_round`, só age se a rodada de revisão
    ainda for a mesma do job (um job de prazo antigo não compila uma rodada nova)."""
    # Fase 1 + LLM fora de qualquer transação: a chamada (até BPI_LLM_TIMEOUT) não segura
    # lock no workflow_run nem bloqueia quem está enviando o check-in.
    draft, draft_fingerprint = _executive_draft(conn, workspace_id, run_id, now)
    refined = llm.refine_executive(draft) if draft is not None else None

    # Fase 2: transação curta com lock; recalcula tudo a partir do banco.
    with workspace_tx(conn, workspace_id):
        run = conn.execute(
            "select r.*, c.params, c.approval_policy from workflow_run r"
            " join blueprint_config c on c.id = r.blueprint_config_id where r.id = %s for update of r",
            (run_id,),
        ).fetchone()
        if run is None:
            raise NotFound("Execução não encontrada.")
        if run["status"] != "collecting":  # idempotente: já compilado
            art = conn.execute("select id from artifact where run_id = %s and kind = 'team_report'"
                               " order by version desc limit 1", (run_id,)).fetchone()
            if art is None:
                raise InvalidState(f"Execução em estado {run['status']} sem relatório.")
            return art["id"]

        params = L.WeeklyParams.model_validate(run["params"])
        cycle = conn.execute("select * from checkin_cycle where run_id = %s", (run_id,)).fetchone()
        if expected_round is not None and cycle["revision_round"] != expected_round:
            return None  # job de uma rodada já superada
        entries = _entries(conn, cycle, params, now)
        executive = L.draft_executive_fallback(entries) if params.executive_version else None
        # O texto do LLM só vale se os dados não mudaram desde a fase 1 (ex.: resposta
        # chegou ou foi corrigida durante a chamada). Senão, vale a versão por regras.
        if (
            executive is not None
            and refined is not None
            and draft_fingerprint == _entries_fingerprint(entries)
        ):
            executive = refined
        content = {
            "week_start": cycle["week_start"].isoformat(),
            "run_number": run["run_number"],
            "kpis": L.kpis(entries),
            "entries": [e.to_dict() for e in entries],
            "markdown": L.render_markdown(cycle["week_start"], run["run_number"], entries, _tz(conn)),
            "executive": executive,
            "schedule": {k: cycle[k].isoformat() for k in ("ask_at", "remind_at", "deadline_at", "close_at")},
        }
        art_id = conn.execute(
            "insert into artifact (workspace_id, run_id, kind, version, content)"
            " select %s, %s, 'team_report', coalesce(max(version), 0) + 1, %s"
            "   from artifact where run_id = %s and kind = 'team_report'"
            " returning id",
            (workspace_id, run_id, J(content), run_id),
        ).fetchone()["id"]

        # Evidência: cada resposta usada no relatório fica com hash e trecho.
        for e in entries:
            if e.response_id:
                conn.execute(
                    "insert into evidence (workspace_id, run_id, source_kind, source_ref, locator, snippet, sha256)"
                    " values (%s, %s, 'checkin_response', %s, %s, %s, %s)",
                    (workspace_id, run_id, e.response_id, f"{e.workstream}/{e.name}", (e.text or "")[:500],
                     L.sha256_text(e.text or "")),
                )

        approval_id = conn.execute(
            "insert into approval_request (workspace_id, run_id, action, payload) values (%s, %s, %s, %s)"
            " returning id",
            (workspace_id, run_id, ACTION_PUBLISH, J({"artifact_id": str(art_id)})),
        ).fetchone()["id"]
        conn.execute("update workflow_run set status = 'awaiting_approval' where id = %s", (run_id,))

        if params.approval_remind_time is not None:
            remind_at = L.approval_reminder_at(now, cycle["deliver_at"], params.approval_remind_time, _tz(conn))
            queue.enqueue(conn, workspace_id, "weekly.approval_remind", {"approval_id": str(approval_id)},
                          remind_at, dedupe_key=f"weekly.approval_remind:{approval_id}")
        k = content["kpis"]
        for email in params.approver_emails:
            queue_message(
                conn, workspace_id, email,
                f"Relatório semanal pronto para revisão — {k['submitted']} de {k['total']}",
                f"{k['needs_decision']} item(ns) precisam de decisão; {k['pending']} pendente(s).\n"
                f"Revisar e aprovar: {base_url()}/w/{workspace_id}/approvals\n",
                related_run=run_id,
            )
        audit.log(conn, workspace_id, "system", "run.compiled", f"workflow_run:{run_id}",
                  after={"artifact_id": art_id, "approval_id": approval_id, "kpis": k,
                         "revision_round": cycle["revision_round"]})
        return art_id


# ----------------------------------------------------------------------------
# 5) Aprovar → publicar no painel no horário de entrega (nada sai antes disso)
#    Devolver → a rodada reabre para quem precisa corrigir e o fluxo recomeça
# ----------------------------------------------------------------------------
PUBLISHED = "published"   # aprovado depois do horário de entrega: publicado na hora
SCHEDULED = "scheduled"   # aprovado antes: publicação agendada para deliver_at
RETURNED = "returned"     # devolvido para correção


def decide(
    conn: psycopg.Connection,
    workspace_id: uuid.UUID,
    approval_id: uuid.UUID | str,
    actor_email: str,
    approve: bool,
    now: datetime,
    comment: str | None = None,
    *,
    return_to: list[str] | None = None,
) -> str:
    """Decide uma aprovação. Devolve PUBLISHED, SCHEDULED ou RETURNED.

    Ao devolver, `comment` é obrigatório (vai para quem corrige) e `return_to` lista
    os participantes que devem corrigir (pelo menos um; só eles podem reenviar).
    """
    try:
        return _decide(conn, workspace_id, approval_id, actor_email, approve, now, comment, return_to or [])
    except Forbidden:
        # A transação da decisão foi desfeita; a tentativa negada é auditada em transação própria.
        with workspace_tx(conn, workspace_id):
            audit.log(conn, workspace_id, actor_email, "approval.denied", f"approval_request:{approval_id}")
        raise


def _decide(
    conn: psycopg.Connection,
    workspace_id: uuid.UUID,
    approval_id: uuid.UUID | str,
    actor_email: str,
    approve: bool,
    now: datetime,
    comment: str | None,
    return_to: list[str],
) -> str:
    comment = (comment or "").strip() or None
    with workspace_tx(conn, workspace_id):
        appr = conn.execute(
            "select a.*, c.approval_policy, c.params from approval_request a"
            " join workflow_run r on r.id = a.run_id join blueprint_config c on c.id = r.blueprint_config_id"
            " where a.id = %s for update of a",
            (approval_id,),
        ).fetchone()
        if appr is None:
            raise NotFound("Aprovação não encontrada.")
        member = member_role(conn, actor_email)
        allowed = appr["approval_policy"].get("approver_roles", ["admin", "gestor"])
        if member is None or member[1] not in allowed:
            raise Forbidden("Seu papel não permite aprovar este relatório.")
        params = L.WeeklyParams.model_validate(appr["params"])
        approvers = {e.strip().lower() for e in params.approver_emails}
        if approvers and actor_email.strip().lower() not in approvers:
            raise Forbidden("Você não está na lista de aprovadores deste relatório.")
        if appr["status"] != "pending":
            raise InvalidState(f"Aprovação já decidida ({appr['status']}).")
        if not approve and not comment:
            raise ValueError("Para devolver, escreva o que precisa ser corrigido.")
        if not approve and not any(n.strip() for n in return_to):
            raise ValueError("Para devolver, marque quem deve corrigir.")
        if comment and len(comment) > 500:
            raise ValueError("O comentário pode ter no máximo 500 caracteres.")

        user_id, _ = member
        decision = "approved" if approve else "rejected"
        conn.execute(
            "update approval_request set status = %s, decided_by = %s, decided_at = %s, comment = %s where id = %s",
            (decision, user_id, now, comment, approval_id),
        )
        audit.log(conn, workspace_id, actor_email, f"approval.{decision}", f"approval_request:{approval_id}",
                  after={"comment": comment, "return_to": return_to or None})

        run_id = appr["run_id"]
        cycle = conn.execute("select * from checkin_cycle where run_id = %s for update", (run_id,)).fetchone()
        if not approve:
            return _return_for_revision(conn, workspace_id, run_id, cycle, params, comment, return_to, now, actor_email)

        conn.execute("update workflow_run set status = 'approved' where id = %s", (run_id,))
        art_id = appr["payload"]["artifact_id"]
        if now >= cycle["deliver_at"]:
            _publish(conn, workspace_id, run_id, art_id, params, now, actor_email)
            return PUBLISHED
        queue.enqueue(conn, workspace_id, "weekly.publish", {"run_id": str(run_id), "artifact_id": art_id},
                      cycle["deliver_at"], dedupe_key=f"weekly.publish:{approval_id}")
        audit.log(conn, workspace_id, actor_email, "artifact.scheduled", f"artifact:{art_id}",
                  after={"publish_at": cycle["deliver_at"]})
        return SCHEDULED


def _publish(
    conn: psycopg.Connection, workspace_id: Any, run_id: Any, art_id: str,
    params: L.WeeklyParams, now: datetime, actor: str,
) -> None:
    content = conn.execute(
        "update artifact set published = true, published_at = %s where id = %s returning content", (now, art_id)
    ).fetchone()["content"]
    conn.execute("update workflow_run set status = 'published', finished_at = %s where id = %s", (now, run_id))
    link = f"{base_url()}/w/{workspace_id}/board"
    subject, body = L.render_publication(content, link)
    # Quem recebe não precisa de conta: o book vai anexo, num arquivo único.
    week = conn.execute("select period_start from workflow_run where id = %s", (run_id,)).fetchone()["period_start"]
    history = _trend([r for r in _published(conn) if r["period_start"] <= week])
    html = book.render(L.build_book(content, now, _tz(conn), history))
    for email in params.recipients:
        queue_message(conn, workspace_id, email, subject, body, related_run=run_id,
                      attachment=(f"relatorio-semanal-{week.isoformat()}.html", html))
    audit.log(conn, workspace_id, actor, "artifact.published", f"artifact:{art_id}", after={"link": link})


def handle_approval_remind(
    conn: psycopg.Connection, workspace_id: uuid.UUID, payload: dict[str, Any], now: datetime
) -> None:
    """Um único lembrete ao gestor se a aprovação continua pendente (nunca publica sozinho)."""
    with workspace_tx(conn, workspace_id):
        appr = conn.execute(
            "select a.status, a.run_id, c.params from approval_request a"
            " join workflow_run r on r.id = a.run_id join blueprint_config c on c.id = r.blueprint_config_id"
            " where a.id = %s",
            (payload["approval_id"],),
        ).fetchone()
        if appr is None or appr["status"] != "pending":
            return
        for email in L.WeeklyParams.model_validate(appr["params"]).approver_emails:
            queue_message(
                conn, workspace_id, email, "Lembrete: relatório semanal aguarda sua revisão",
                f"O relatório só sai depois da sua decisão.\n"
                f"Revisar e aprovar: {base_url()}/w/{workspace_id}/approvals\n",
                related_run=appr["run_id"],
            )
        audit.log(conn, workspace_id, "system", "approval.reminded", f"approval_request:{payload['approval_id']}")


def handle_publish(conn: psycopg.Connection, workspace_id: uuid.UUID, payload: dict[str, Any], now: datetime) -> None:
    """Job agendado para deliver_at: publica a versão aprovada (idempotente)."""
    with workspace_tx(conn, workspace_id):
        run = conn.execute(
            "select r.status, c.params from workflow_run r join blueprint_config c on c.id = r.blueprint_config_id"
            " where r.id = %s for update of r",
            (payload["run_id"],),
        ).fetchone()
        if run is None or run["status"] != "approved":
            return  # já publicado (ou estado mudou): nada a fazer
        params = L.WeeklyParams.model_validate(run["params"])
        _publish(conn, workspace_id, payload["run_id"], payload["artifact_id"], params, now, "system")


def _return_for_revision(
    conn: psycopg.Connection, workspace_id: Any, run_id: Any, cycle: dict[str, Any],
    params: L.WeeklyParams, comment: str, return_to: list[str], now: datetime, actor: str,
) -> str:
    """Reabre a rodada: quem foi escolhido recebe o comentário e corrige pelo mesmo link."""
    requests = conn.execute(
        "select id, participant_name, contact, channel, token from checkin_request where cycle_id = %s",
        (cycle["id"],),
    ).fetchall()
    wanted = {n.strip().lower() for n in return_to if n.strip()}
    chosen = [r for r in requests if r["participant_name"].strip().lower() in wanted]
    unknown = wanted - {r["participant_name"].strip().lower() for r in requests}
    if unknown or not chosen:
        raise ValueError("Escolha participantes desta rodada para corrigir.")

    round_no = cycle["revision_round"] + 1
    revision_deadline = now + timedelta(hours=params.revision_hours)
    conn.execute(
        "update checkin_cycle set revision_round = %s, revision_deadline_at = %s, revision_comment = %s"
        " where id = %s",
        (round_no, revision_deadline, comment, cycle["id"]),
    )
    # Só a rodada atual de devolução vale: marca quem deve corrigir agora.
    conn.execute("update checkin_request set revision_requested_at = null where cycle_id = %s", (cycle["id"],))
    conn.execute(
        "update checkin_request set revision_requested_at = %s where id = any(%s)",
        (now, [r["id"] for r in chosen]),
    )
    conn.execute("update workflow_run set status = 'collecting' where id = %s", (run_id,))

    tz = ZoneInfo(_tz(conn))
    for r in chosen:
        body = (
            f"Olá, {r['participant_name']}! O gestor pediu um ajuste na sua atualização semanal:\n\n"
            f"\u201c{comment}\u201d\n\n"
            f"Corrija pelo mesmo link até {revision_deadline.astimezone(tz):%d/%m às %H:%M}: "
            f"{_checkin_link(r['token'])}\n"
        )
        channel = outbound_channel(r["channel"])
        queue_message(conn, workspace_id, r["contact"], "Ajuste pedido: atualização semanal", body,
                      channel=channel, related_run=run_id)
    queue.enqueue(conn, workspace_id, "weekly.compile", {"run_id": str(run_id), "round": round_no}, revision_deadline,
                  dedupe_key=f"weekly.compile:{run_id}:r{round_no}")
    audit.log(conn, workspace_id, actor, "run.returned", f"workflow_run:{run_id}",
              after={"round": round_no, "participants": [r["participant_name"] for r in chosen],
                     "revision_deadline": revision_deadline})
    return RETURNED


# ----------------------------------------------------------------------------
# Leitura: painel (só semanas aprovadas) e fila de aprovações
# ----------------------------------------------------------------------------
def _published(conn: psycopg.Connection) -> list[dict[str, Any]]:
    """Semanas publicadas, da mais nova para a mais antiga (dentro de workspace_tx)."""
    return conn.execute(
        "select a.id, a.content, a.published_at, r.run_number, r.period_start"
        " from artifact a join workflow_run r on r.id = a.run_id"
        " where a.kind = 'team_report' and a.published order by r.period_start desc"
    ).fetchall()


def board(conn: psycopg.Connection, workspace_id: uuid.UUID) -> list[dict[str, Any]]:
    with workspace_tx(conn, workspace_id):
        return _published(conn)


def _trend(rows: list[dict[str, Any]], weeks: int = 8) -> list[dict[str, Any]]:
    """Envios no prazo por semana, em ordem cronológica, a partir das linhas de `_published`."""
    return [{"week_start": r["period_start"], "on_time": r["content"]["kpis"]["submitted"] - r["content"]["kpis"]["late"],
             "total": r["content"]["kpis"]["total"]} for r in reversed(rows[:weeks])]


def board_book(
    conn: psycopg.Connection, workspace_id: uuid.UUID, weeks: list[dict[str, Any]], selected: dict[str, Any]
) -> dict[str, Any]:
    """Book da semana escolhida no painel, com o histórico até ela (fuso do workspace)."""
    with workspace_tx(conn, workspace_id):
        tz = _tz(conn)
    history = _trend([w for w in weeks if w["period_start"] <= selected["period_start"]])
    return L.build_book(selected["content"], selected["published_at"], tz, history)


def pending_approvals(conn: psycopg.Connection, workspace_id: uuid.UUID) -> list[dict[str, Any]]:
    with workspace_tx(conn, workspace_id):
        return conn.execute(
            "select a.id, a.requested_at, r.run_number, r.period_start, art.content"
            " from approval_request a join workflow_run r on r.id = a.run_id"
            " join artifact art on art.id = (a.payload->>'artifact_id')::uuid"
            " where a.status = 'pending' order by a.requested_at"
        ).fetchall()


def scheduled_publications(conn: psycopg.Connection, workspace_id: uuid.UUID) -> list[dict[str, Any]]:
    """Semanas aprovadas que aguardam o horário de entrega para ir ao painel."""
    with workspace_tx(conn, workspace_id):
        return conn.execute(
            "select r.id, r.run_number, r.period_start, c.deliver_at from workflow_run r"
            " join checkin_cycle c on c.run_id = r.id where r.status = 'approved' order by c.deliver_at"
        ).fetchall()


def in_revision(conn: psycopg.Connection, workspace_id: uuid.UUID) -> list[dict[str, Any]]:
    """Rodadas devolvidas, aguardando correção."""
    with workspace_tx(conn, workspace_id):
        return conn.execute(
            "select r.run_number, r.period_start, c.revision_deadline_at, c.revision_comment,"
            " array_agg(q.participant_name order by q.participant_name)"
            "   filter (where q.revision_requested_at is not null) as participants"
            " from workflow_run r join checkin_cycle c on c.run_id = r.id"
            " join checkin_request q on q.cycle_id = c.id"
            " where r.status = 'collecting' and c.revision_round > 0"
            " group by r.id, c.id order by c.revision_deadline_at"
        ).fetchall()


JOB_HANDLERS = {
    "weekly.ask": handle_ask,
    "weekly.remind": handle_remind,
    "weekly.compile": lambda conn, ws, payload, now: compile_cycle(
        conn, ws, payload["run_id"], now, expected_round=payload.get("round")),
    "weekly.publish": handle_publish,
    "weekly.approval_remind": handle_approval_remind,
}

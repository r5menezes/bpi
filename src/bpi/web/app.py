"""API/Web (FastAPI + Jinja). PT-BR.

Rotas S1:
  GET  /health
  GET  /c/{token}                      formulário privado de check-in (link enviado a cada pessoa)
  POST /c/{token}                      registra a resposta
  GET  /w/{ws}/board[?week=AAAA-MM-DD] painel com histórico (somente semanas aprovadas)
  GET  /w/{ws}/approvals               fila de aprovação (requer login)
  POST /w/{ws}/approvals/{id}          aprovar / devolver

Autenticação: a S2 integra Supabase Auth (JWT). Até lá, só em desenvolvimento
(BPI_DEV_AUTH=1) o usuário é informado pelo cabeçalho/campo X-User-Email.
"""
from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
from fastapi import Depends, FastAPI, Form, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from bpi.blueprints.weekly_report import service as weekly
from bpi.core.workspaces import Forbidden
from bpi.db import connect

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
app = FastAPI(title="BPI — agentes operacionais", docs_url=None, redoc_url=None)


def get_conn() -> Iterator[psycopg.Connection]:
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _dev_auth_enabled() -> bool:
    return os.environ.get("BPI_DEV_AUTH") == "1"


def current_user(request: Request, x_user_email: str | None = Header(default=None)) -> str:
    if not _dev_auth_enabled():
        raise HTTPException(401, "Autenticação ainda não configurada (Supabase Auth na S2).")
    email = x_user_email or request.cookies.get("bpi_dev_user")
    if not email:
        raise HTTPException(401, "Modo desenvolvimento: acesse /dev/login?email=... ou envie X-User-Email.")
    return email.strip().lower()


@app.get("/dev/login")
def dev_login(email: str, next: str = "/health"):
    """Somente desenvolvimento: define o usuário por cookie. Desativado sem BPI_DEV_AUTH=1."""
    if not _dev_auth_enabled() or not next.startswith("/"):
        raise HTTPException(404)
    resp = RedirectResponse(next, status_code=303)
    resp.set_cookie("bpi_dev_user", email.strip().lower(), httponly=True, samesite="lax")
    return resp


def _fmt(dt: datetime | str | None, tz: str) -> str:
    if dt is None:
        return ""
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt)
    return dt.astimezone(ZoneInfo(tz)).strftime("%d/%m %H:%M")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


# ----------------------------------------------------------------------------
# Check-in
# ----------------------------------------------------------------------------
@app.get("/c/{token}", response_class=HTMLResponse)
def checkin_form(request: Request, token: str, conn: psycopg.Connection = Depends(get_conn)):
    try:
        ctx = weekly.checkin_context(conn, token)
    except weekly.NotFound:
        raise HTTPException(404, "Link inválido ou expirado.")
    return templates.TemplateResponse(request, "checkin.html", {
        "ctx": ctx, "deadline": _fmt(ctx["deadline_at"], ctx["timezone"]),
        "closed": ctx["run_status"] != "collecting", "token": token, "error": None,
    })


@app.post("/c/{token}", response_class=HTMLResponse)
async def checkin_submit(request: Request, token: str, conn: psycopg.Connection = Depends(get_conn)):
    form = await request.form()
    numbered = [(int(k.removeprefix("answer_")), str(v)) for k, v in form.multi_items()
                if k.startswith("answer_") and k.removeprefix("answer_").isdigit()]
    answers = [v for _, v in sorted(numbered)]
    attention = str(form.get("attention_item") or "")
    try:
        weekly.record_response(conn, token, answers, attention, now_utc())
    except weekly.NotFound:
        raise HTTPException(404, "Link inválido ou expirado.")
    except (weekly.CycleClosed, ValueError) as exc:
        ctx = weekly.checkin_context(conn, token)
        return templates.TemplateResponse(request, "checkin.html", {
            "ctx": ctx, "deadline": _fmt(ctx["deadline_at"], ctx["timezone"]),
            "closed": isinstance(exc, weekly.CycleClosed), "token": token, "error": str(exc),
        }, status_code=400)
    return templates.TemplateResponse(request, "thanks.html", {})


# ----------------------------------------------------------------------------
# Painel (link fixo; mostra só semanas aprovadas)
# ----------------------------------------------------------------------------
@app.get("/w/{workspace_id}/board", response_class=HTMLResponse)
def board_page(request: Request, workspace_id: uuid.UUID, week: str | None = None,
               conn: psycopg.Connection = Depends(get_conn)):
    weeks = weekly.board(conn, workspace_id)
    selected = next((w for w in weeks if week and str(w["period_start"]) == week), weeks[0] if weeks else None)
    return templates.TemplateResponse(request, "board.html", {
        "weeks": weeks, "selected": selected, "workspace_id": workspace_id,
        "trend": weekly.submission_trend(conn, workspace_id),
    })


# ----------------------------------------------------------------------------
# Aprovações
# ----------------------------------------------------------------------------
@app.get("/w/{workspace_id}/approvals", response_class=HTMLResponse)
def approvals_page(request: Request, workspace_id: uuid.UUID, user: str = Depends(current_user),
                   conn: psycopg.Connection = Depends(get_conn)):
    return templates.TemplateResponse(request, "approvals.html", {
        "items": weekly.pending_approvals(conn, workspace_id), "workspace_id": workspace_id, "user": user,
    })


@app.post("/w/{workspace_id}/approvals/{approval_id}")
def approvals_decide(workspace_id: uuid.UUID, approval_id: uuid.UUID, decision: str = Form(...),
                     comment: str = Form(default=""), user: str = Depends(current_user),
                     conn: psycopg.Connection = Depends(get_conn)):
    if decision not in ("approve", "reject"):
        raise HTTPException(400, "Decisão inválida.")
    try:
        weekly.decide(conn, workspace_id, approval_id, user, decision == "approve", now_utc(), comment or None)
    except Forbidden as exc:
        raise HTTPException(403, str(exc))
    except weekly.NotFound as exc:
        raise HTTPException(404, str(exc))
    except weekly.InvalidState as exc:
        raise HTTPException(409, str(exc))
    target = "board" if decision == "approve" else "approvals"
    return RedirectResponse(f"/w/{workspace_id}/{target}", status_code=303)

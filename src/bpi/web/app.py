"""API/Web (FastAPI + Jinja). PT-BR.

Rotas S1:
  GET  /health                         liveness
  GET  /health/ready                   readiness (checa o banco)
  GET  /                               início: workspaces do usuário (requer login)
  GET  /login                          formulário de login local
  POST /login                          autentica e abre sessão
  POST /logout                         encerra a sessão
  GET  /c/{token}                      formulário privado de check-in (link enviado a cada pessoa)
  POST /c/{token}                      registra a resposta
  GET  /w/{ws}/board[?week=AAAA-MM-DD] painel com histórico (somente semanas aprovadas; requer login + vínculo)
  GET  /w/{ws}/approvals               fila de aprovação (requer login + vínculo)
  POST /w/{ws}/approvals/{id}          aprovar / devolver (requer login + papel)

Autenticação: local (e-mail + senha + sessão). `BPI_DEV_AUTH=1` mantém o atalho
de desenvolvimento por X-User-Email/cookie, bloqueado quando BPI_ENV=production.
Páginas GET sem sessão redirecionam para /login?next=<página>.
"""
from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

import psycopg
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool

from bpi.blueprints.contracts import logic as contracts_logic
from bpi.blueprints.contracts import service as contracts
from bpi.blueprints.campaign import logic as campaign_logic
from bpi.blueprints.campaign import service as campaign
from bpi.blueprints.weekly_report import service as weekly
from bpi.core import workspaces
from bpi.core.workspaces import Forbidden
from bpi.db import connect, workspace_tx
from bpi.web import auth

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
app = FastAPI(title="BPI — agentes operacionais", docs_url=None, redoc_url=None)

if os.environ.get("BPI_ENV", "").lower() == "production" and os.environ.get("BPI_DEV_AUTH") == "1":
    raise RuntimeError("BPI_DEV_AUTH=1 não é permitido com BPI_ENV=production.")


def _is_page_path(path: str) -> bool:
    """Rotas HTML que redirecionam para o login; APIs futuras continuam com 401."""
    return path == "/" or path.startswith("/w/")


@app.exception_handler(HTTPException)
async def login_redirect(request: Request, exc: HTTPException):
    """Navegação sem sessão vai para o login e volta para a página pedida."""
    if exc.status_code == 401 and request.method == "GET" and _is_page_path(request.url.path):
        target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        return RedirectResponse(f"/login?next={quote(target, safe='/')}", status_code=303)
    return await http_exception_handler(request, exc)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; style-src 'self' 'unsafe-inline'; "
        "form-action 'self'; frame-ancestors 'none'; base-uri 'self'",
    )
    if _cookie_secure():
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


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


def _cookie_secure() -> bool:
    return os.environ.get("BPI_ENV", "").lower() == "production"


def _safe_next(next_url: str | None, default: str = "/") -> str:
    """Evita open redirect: só caminhos internos absolutos, sem esquema/host."""
    if not next_url:
        return default
    # Navegadores tratam "\" como "/"; rejeita também caracteres de controle.
    if "\\" in next_url or any(ord(ch) < 0x20 for ch in next_url):
        return default
    parts = urlsplit(next_url)
    if parts.scheme or parts.netloc:
        return default
    if not parts.path.startswith("/") or parts.path.startswith("//"):
        return default
    return next_url


def current_identity(
    request: Request,
    x_user_email: str | None = Header(default=None),
    conn: psycopg.Connection = Depends(get_conn),
) -> dict[str, object]:
    """Identidade da requisição: sessão local ou atalho de desenvolvimento."""
    if _dev_auth_enabled():
        email = x_user_email or request.cookies.get("bpi_dev_user")
        if email:
            return {"email": email.strip().lower(), "csrf": None, "dev": True, "name": email}

    session = auth.get_session(conn, request.cookies.get(auth.SESSION_COOKIE, ""))
    if session is not None:
        return {
            "email": session["email"],
            "csrf": session["csrf_token"],
            "dev": False,
            "name": session["name"],
        }
    raise HTTPException(401, "Faça login para continuar.")


def current_user(identity: dict[str, object] = Depends(current_identity)) -> str:
    return str(identity["email"])


def require_csrf(identity: dict[str, object], received: str | None) -> None:
    """POST autenticado por sessão exige o token CSRF da própria sessão."""
    if identity.get("dev"):
        return  # atalho de desenvolvimento: sem sessão, logo sem CSRF
    if not auth.csrf_ok(str(identity.get("csrf") or ""), received):
        raise HTTPException(403, "Sessão expirada ou token CSRF inválido. Entre novamente.")


def _require_member(conn: psycopg.Connection, workspace_id: uuid.UUID, email: str) -> None:
    if not workspaces.has_role(conn, workspace_id, email, set(workspaces.ROLES)):
        raise HTTPException(403, "Você não participa deste workspace.")


def _fmt(dt: datetime | str | None, tz: str) -> str:
    if dt is None:
        return ""
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt)
    return dt.astimezone(ZoneInfo(tz)).strftime("%d/%m %H:%M")


# ----------------------------------------------------------------------------
# Saúde
# ----------------------------------------------------------------------------
@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready")
def health_ready(conn: psycopg.Connection = Depends(get_conn)) -> dict[str, str]:
    conn.execute("select 1")
    return {"status": "ready"}


# ----------------------------------------------------------------------------
# Login / logout
# ----------------------------------------------------------------------------
@app.get("/login", response_class=HTMLResponse)
def login_form(request: Request, next: str = "/"):
    return templates.TemplateResponse(
        request, "login.html", {"next": _safe_next(next), "error": None}
    )


@app.post("/login", response_class=HTMLResponse)
def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    next: str = Form(default="/"),
    conn: psycopg.Connection = Depends(get_conn),
):
    ip = request.client.host if request.client else None
    user, blocked = auth.attempt_login(conn, email, password, ip)
    if blocked:
        return templates.TemplateResponse(
            request,
            "login.html",
            {"next": _safe_next(next),
             "error": "Muitas tentativas sem sucesso. Aguarde 15 minutos e tente de novo."},
            status_code=429,
        )
    if user is None:
        return templates.TemplateResponse(
            request,
            "login.html",
            {"next": _safe_next(next), "error": "E-mail ou senha inválidos."},
            status_code=401,
        )
    token, _csrf = auth.create_session(conn, user["id"], ip)
    resp = RedirectResponse(_safe_next(next), status_code=303)
    resp.set_cookie(
        auth.SESSION_COOKIE,
        token,
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(),
        max_age=int(auth.SESSION_TTL.total_seconds()),
    )
    return resp


@app.post("/logout")
def logout(
    request: Request,
    csrf: str = Form(default="", alias="_csrf"),
    identity: dict[str, object] = Depends(current_identity),
    conn: psycopg.Connection = Depends(get_conn),
):
    require_csrf(identity, csrf)
    auth.delete_session(conn, request.cookies.get(auth.SESSION_COOKIE, ""))
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(auth.SESSION_COOKIE)
    return resp


# ----------------------------------------------------------------------------
# Início: escolhe o workspace (vai direto se houver só um)
# ----------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
def home(request: Request,
         identity: dict[str, object] = Depends(current_identity),
         conn: psycopg.Connection = Depends(get_conn)):
    items = auth.user_workspaces(conn, str(identity["email"]))
    if len(items) == 1:
        return RedirectResponse(f"/w/{items[0]['workspace_id']}/board", status_code=303)
    return templates.TemplateResponse(request, "home.html", {
        "items": items, "user": identity["email"], "csrf": identity.get("csrf") or "",
    })


# ----------------------------------------------------------------------------
# Atalho de desenvolvimento (desligado em produção)
# ----------------------------------------------------------------------------
@app.get("/dev/login")
def dev_login(email: str, next: str = "/"):
    if not _dev_auth_enabled() or not next.startswith("/") or next.startswith("//"):
        raise HTTPException(404)
    resp = RedirectResponse(next, status_code=303)
    resp.set_cookie("bpi_dev_user", email.strip().lower(), httponly=True, samesite="lax")
    return resp


# ----------------------------------------------------------------------------
# Check-in
# ----------------------------------------------------------------------------
def _checkin_vars(ctx: dict, token: str, error: str | None,
                  submitted: tuple[list[str], str] | None = None) -> dict:
    """Prazo exibido: o da revisão, se a pessoa foi chamada a corrigir; senão, o da rodada.

    O formulário vem preenchido com o que a pessoa acabou de enviar (se deu erro) ou com
    a última resposta registrada (para corrigir sem reescrever tudo).
    """
    now = now_utc()
    deadline = ctx["revision_deadline_at"] if ctx["in_revision"] else ctx["deadline_at"]
    blocked = weekly.response_block(ctx, now)
    in_grace = (blocked is None and not ctx["in_revision"]
                and ctx["deadline_at"] <= now < ctx["close_at"])
    answers, attention = submitted or (ctx["previous_answers"], ctx["previous_attention"])
    answers = (list(answers) + [""] * len(ctx["questions"]))[: len(ctx["questions"])]
    return {
        "ctx": ctx, "deadline": _fmt(deadline, ctx["timezone"]),
        "in_grace": in_grace, "late_until": _fmt(ctx["close_at"], ctx["timezone"]),
        "blocked": blocked, "token": token, "error": error,
        "answers": answers, "attention": attention,
    }


@app.get("/c/{token}", response_class=HTMLResponse)
def checkin_form(request: Request, token: str, conn: psycopg.Connection = Depends(get_conn)):
    try:
        ctx = weekly.checkin_context(conn, token)
    except weekly.NotFound:
        raise HTTPException(404, "Link inválido ou expirado.")
    return templates.TemplateResponse(request, "checkin.html", _checkin_vars(ctx, token, None))


@app.post("/c/{token}", response_class=HTMLResponse)
async def checkin_submit(request: Request, token: str, conn: psycopg.Connection = Depends(get_conn)):
    form = await request.form()
    numbered = [(int(k.removeprefix("answer_")), str(v)) for k, v in form.multi_items()
                if k.startswith("answer_") and k.removeprefix("answer_").isdigit()]
    answers = [v for _, v in sorted(numbered)]
    attention = str(form.get("attention_item") or "")
    # A rota é async só para ler o formulário; o psycopg é síncrono e record_response
    # pode esperar o lock da compilação. No threadpool, isso não trava o event loop.
    try:
        await run_in_threadpool(weekly.record_response, conn, token, answers, attention, now_utc())
    except weekly.NotFound:
        raise HTTPException(404, "Link inválido ou expirado.")
    except (weekly.CycleClosed, ValueError) as exc:
        ctx = await run_in_threadpool(weekly.checkin_context, conn, token)
        return templates.TemplateResponse(
            request, "checkin.html", _checkin_vars(ctx, token, str(exc), (answers, attention)),
            status_code=400)
    return templates.TemplateResponse(request, "thanks.html", {})


# ----------------------------------------------------------------------------
# Painel (link fixo; só semanas aprovadas; login + vínculo com o workspace)
# ----------------------------------------------------------------------------
@app.get("/w/{workspace_id}/board", response_class=HTMLResponse)
def board_page(request: Request, workspace_id: uuid.UUID, week: str | None = None,
               identity: dict[str, object] = Depends(current_identity),
               conn: psycopg.Connection = Depends(get_conn)):
    _require_member(conn, workspace_id, str(identity["email"]))
    weeks = weekly.board(conn, workspace_id)
    selected = next((w for w in weeks if week and str(w["period_start"]) == week), weeks[0] if weeks else None)
    return templates.TemplateResponse(request, "board.html", {
        "weeks": weeks, "selected": selected, "workspace_id": workspace_id,
        "book": weekly.board_book(conn, workspace_id, weeks, selected) if selected else None,
    })


# ----------------------------------------------------------------------------
# Contratos e pagamentos (blueprint 3.3)
# ----------------------------------------------------------------------------
@app.get("/w/{workspace_id}/receivables", response_class=HTMLResponse)
def receivables_page(request: Request, workspace_id: uuid.UUID, run: str | None = None,
                     identity: dict[str, object] = Depends(current_identity),
                     conn: psycopg.Connection = Depends(get_conn)):
    _require_member(conn, workspace_id, str(identity["email"]))
    runs = contracts.board(conn, workspace_id)
    selected = next((r for r in runs if run and str(r["period_start"]) == run),
                    runs[0] if runs else None)
    return templates.TemplateResponse(request, "receivables.html", {
        "workspace_id": workspace_id,
        "runs": runs,
        "selected": selected,
        "book": contracts.board_book(conn, workspace_id, runs, selected) if selected else None,
        "ingests": contracts.latest_ingests(conn, workspace_id),
        "ok": request.query_params.get("ok"),
        "error": request.query_params.get("error"),
        "csrf": identity.get("csrf") or "",
        "user": identity["email"],
    })


@app.post("/w/{workspace_id}/receivables/import")
async def receivables_import(workspace_id: uuid.UUID, kind: str = Form(...),
                             file: UploadFile = File(...),
                             csrf: str = Form(default="", alias="_csrf"),
                             identity: dict[str, object] = Depends(current_identity),
                             conn: psycopg.Connection = Depends(get_conn)):
    require_csrf(identity, csrf)
    user = str(identity["email"])
    _require_member(conn, workspace_id, user)
    content = await file.read()
    try:
        summary = await run_in_threadpool(
            contracts.ingest, conn, workspace_id, kind, file.filename or "arquivo.csv", content, user)
    except ValueError as exc:
        return RedirectResponse(f"/w/{workspace_id}/receivables?error={quote(str(exc))}", status_code=303)
    if summary["duplicate"]:
        msg = "Este arquivo já foi importado; nada foi duplicado."
    else:
        msg = (f"{summary['rows_imported']} linha(s) importada(s)"
               f"{f'; {summary['rows_rejected']} recusada(s)' if summary['rows_rejected'] else ''}.")
    return RedirectResponse(f"/w/{workspace_id}/receivables?ok={quote(msg)}", status_code=303)


@app.post("/w/{workspace_id}/receivables/run")
def receivables_run(workspace_id: uuid.UUID, csrf: str = Form(default="", alias="_csrf"),
                    identity: dict[str, object] = Depends(current_identity),
                    conn: psycopg.Connection = Depends(get_conn)):
    require_csrf(identity, csrf)
    _require_member(conn, workspace_id, str(identity["email"]))
    try:
        contracts.run_now(conn, workspace_id, now_utc())
    except contracts.NotFound as exc:
        return RedirectResponse(f"/w/{workspace_id}/receivables?error={quote(str(exc))}", status_code=303)
    except contracts.InvalidState as exc:
        return RedirectResponse(f"/w/{workspace_id}/receivables?error={quote(str(exc))}", status_code=303)
    return RedirectResponse(f"/w/{workspace_id}/receivables?ok=Posição+calculada.", status_code=303)


# ----------------------------------------------------------------------------
# Campanha (blueprint 3.5)
# ----------------------------------------------------------------------------
@app.get("/w/{workspace_id}/campaign", response_class=HTMLResponse)
def campaign_page(request: Request, workspace_id: uuid.UUID,
                  identity: dict[str, object] = Depends(current_identity),
                  conn: psycopg.Connection = Depends(get_conn)):
    _require_member(conn, workspace_id, str(identity["email"]))
    runs = campaign.board(conn, workspace_id)
    return templates.TemplateResponse(request, "campaign.html", {
        "workspace_id": workspace_id, "runs": runs,
        "csrf": identity.get("csrf") or "", "user": identity["email"],
        "ok": request.query_params.get("ok"), "error": request.query_params.get("error"),
    })


@app.post("/w/{workspace_id}/campaign/import")
async def campaign_import(workspace_id: uuid.UUID, channel: str = Form(...),
                           file: UploadFile = File(...),
                           csrf: str = Form(default="", alias="_csrf"),
                           identity: dict[str, object] = Depends(current_identity),
                           conn: psycopg.Connection = Depends(get_conn)):
    require_csrf(identity, csrf)
    user = str(identity["email"])
    _require_member(conn, workspace_id, user)
    try:
        summary = await run_in_threadpool(
            campaign.ingest, conn, workspace_id, channel, file.filename or "export.csv",
            await file.read(), user)
    except ValueError as exc:
        return RedirectResponse(f"/w/{workspace_id}/campaign?error={quote(str(exc))}", status_code=303)
    msg = "Este arquivo já foi importado; nada foi duplicado." if summary["duplicate"] else (
        f"{summary['rows_imported']} linha(s) importada(s)"
        f"{f'; {summary['rows_rejected']} recusada(s)' if summary['rows_rejected'] else ''}.")
    return RedirectResponse(f"/w/{workspace_id}/campaign?ok={quote(msg)}", status_code=303)


@app.post("/w/{workspace_id}/campaign/run")
def campaign_run(workspace_id: uuid.UUID, csrf: str = Form(default="", alias="_csrf"),
                 identity: dict[str, object] = Depends(current_identity),
                 conn: psycopg.Connection = Depends(get_conn)):
    require_csrf(identity, csrf)
    _require_member(conn, workspace_id, str(identity["email"]))
    try:
        campaign.run_now(conn, workspace_id, now_utc())
    except (campaign.NotFound, campaign.InvalidState, ValueError) as exc:
        return RedirectResponse(f"/w/{workspace_id}/campaign?error={quote(str(exc))}", status_code=303)
    return RedirectResponse(f"/w/{workspace_id}/campaign?ok=Book+calculado.", status_code=303)


# ----------------------------------------------------------------------------
# Aprovações (login + vínculo com o workspace)
# ----------------------------------------------------------------------------
def _workspace_tz(conn: psycopg.Connection, workspace_id: uuid.UUID) -> str:
    with workspace_tx(conn, workspace_id):
        row = conn.execute("select timezone from workspace").fetchone()
    return row["timezone"] if row else "UTC"


@app.get("/w/{workspace_id}/approvals", response_class=HTMLResponse)
def approvals_page(request: Request, workspace_id: uuid.UUID,
                   identity: dict[str, object] = Depends(current_identity),
                   conn: psycopg.Connection = Depends(get_conn)):
    _require_member(conn, workspace_id, str(identity["email"]))
    return templates.TemplateResponse(request, "approvals.html", {
        "items": weekly.pending_approvals(conn, workspace_id),
        "deals_items": contracts.pending_approvals(conn, workspace_id),
        "campaign_items": campaign.pending_approvals(conn, workspace_id),
        "brl": contracts_logic.brl,
        "scheduled": weekly.scheduled_publications(conn, workspace_id),
        "revisions": weekly.in_revision(conn, workspace_id),
        "tz": _workspace_tz(conn, workspace_id),
        "fmt": _fmt,
        "workspace_id": workspace_id,
        "user": identity["email"],
        "csrf": identity.get("csrf") or "",
    })


@app.post("/w/{workspace_id}/approvals/{approval_id}")
def approvals_decide(workspace_id: uuid.UUID, approval_id: uuid.UUID, decision: str = Form(...),
                     comment: str = Form(default=""), csrf: str = Form(default="", alias="_csrf"),
                     return_to: list[str] = Form(default=[]),
                     identity: dict[str, object] = Depends(current_identity),
                     conn: psycopg.Connection = Depends(get_conn)):
    require_csrf(identity, csrf)
    user = str(identity["email"])
    _require_member(conn, workspace_id, user)
    if decision not in ("approve", "reject"):
        raise HTTPException(400, "Decisão inválida.")
    with workspace_tx(conn, workspace_id):
        appr = conn.execute("select action from approval_request where id = %s",
                            (approval_id,)).fetchone()
    if appr is None:
        raise HTTPException(404, "Aprovação não encontrada.")
    try:
        if appr["action"] == contracts_logic.ACTION_SEND:
            outcome = contracts.decide(conn, workspace_id, approval_id, user, decision == "approve",
                                       now_utc(), comment or None)
        elif appr["action"] == campaign_logic.ACTION_SEND:
            outcome = campaign.decide(conn, workspace_id, approval_id, user, decision == "approve",
                                      now_utc(), comment or None)
        else:
            outcome = weekly.decide(conn, workspace_id, approval_id, user, decision == "approve", now_utc(),
                                    comment or None, return_to=return_to)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except Forbidden as exc:
        raise HTTPException(403, str(exc))
    except (weekly.NotFound, contracts.NotFound) as exc:
        raise HTTPException(404, str(exc))
    except (weekly.InvalidState, contracts.InvalidState) as exc:
        raise HTTPException(409, str(exc))
    # Publicado agora → painel da área; agendado, devolvido ou recusado → aprovações.
    if appr["action"] == contracts_logic.ACTION_SEND:
        target = "receivables" if outcome == contracts.PUBLISHED else "approvals"
    elif appr["action"] == campaign_logic.ACTION_SEND:
        target = "campaign" if outcome == campaign.PUBLISHED else "approvals"
    else:
        target = "board" if outcome == weekly.PUBLISHED else "approvals"
    return RedirectResponse(f"/w/{workspace_id}/{target}", status_code=303)

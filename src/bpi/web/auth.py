"""Autenticação local: e-mail + senha (argon2) + sessão opaca em cookie.

A senha nunca é armazenada em claro. O cookie carrega um token aleatório; o banco
guarda apenas o SHA-256. O token CSRF fica atrelado à sessão e é exigido em todo
POST autenticado por sessão.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import psycopg
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

SESSION_COOKIE = "bpi_session"
SESSION_TTL = timedelta(hours=12)

_hasher = PasswordHasher()
# Hash descartável para manter o tempo de resposta parecido quando o e-mail não existe.
_DUMMY_HASH = _hasher.hash("bpi-dummy-password")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    if not password_hash:
        # Mesmo custo de uma verificação real; o resultado é sempre "não confere".
        try:
            _hasher.verify(_DUMMY_HASH, password)
        except VerifyMismatchError:
            pass
        return False
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def set_password(conn: psycopg.Connection, email: str, password: str) -> bool:
    row = conn.execute(
        "select set_password(%s, %s) as ok", (email, hash_password(password))
    ).fetchone()
    return bool(row and row["ok"])


def authenticate(conn: psycopg.Connection, email: str, password: str) -> dict[str, Any] | None:
    row = conn.execute("select * from auth_user(%s)", (email,)).fetchone()
    if row is None:
        verify_password(None, password)
        return None
    if not verify_password(row["password_hash"], password):
        return None
    return {"id": row["id"], "email": row["email"], "name": row["name"]}


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(
    conn: psycopg.Connection, user_id: Any, ip: str | None = None
) -> tuple[str, str]:
    """Cria a sessão e devolve (token_do_cookie, token_csrf)."""
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    ip = _valid_ip(ip)
    conn.execute(
        "insert into user_session (token_hash, user_id, csrf_token, expires_at, ip)"
        " values (%s, %s, %s, %s, %s)",
        (_token_hash(token), user_id, csrf, datetime.now(timezone.utc) + SESSION_TTL, ip),
    )
    return token, csrf


def get_session(conn: psycopg.Connection, token: str) -> dict[str, Any] | None:
    if not token:
        return None
    row = conn.execute("select * from session_lookup(%s)", (_token_hash(token),)).fetchone()
    if row is None:
        return None
    if row["expires_at"] <= datetime.now(timezone.utc):
        conn.execute("delete from user_session where token_hash = %s", (_token_hash(token),))
        return None
    return dict(row)


def delete_session(conn: psycopg.Connection, token: str) -> None:
    if token:
        conn.execute("delete from user_session where token_hash = %s", (_token_hash(token),))


def purge_expired_sessions(conn: psycopg.Connection) -> int:
    """Remove sessões vencidas (chamado pelo housekeeping do worker)."""
    cur = conn.execute("delete from user_session where expires_at <= now()")
    return cur.rowcount


def purge_old_login_attempts(conn: psycopg.Connection, keep: timedelta = timedelta(days=1)) -> int:
    """Remove tentativas de login antigas (só a janela de LOGIN_WINDOW é usada)."""
    cur = conn.execute("delete from login_attempt where at < now() - %s", (keep,))
    return cur.rowcount


# ----------------------------------------------------------------------------
# Limite de tentativas (força bruta). Contado no banco: vale para vários processos.
# ----------------------------------------------------------------------------
LOGIN_WINDOW = timedelta(minutes=15)
MAX_FAILS_PER_EMAIL = 5
MAX_FAILS_PER_IP = 20


def _valid_ip(ip: str | None) -> str | None:
    try:
        ipaddress.ip_address(ip or "")
    except ValueError:
        return None
    return ip


def _email_failures(conn: psycopg.Connection, email: str, since: datetime) -> int:
    """Falhas do e-mail na janela, desconsiderando as anteriores ao último sucesso."""
    row = conn.execute(
        """
        select count(*) as n from login_attempt
         where email = %(email)s and not success and at > %(since)s
           and at > coalesce((select max(at) from login_attempt
                               where email = %(email)s and success), '-infinity')
        """,
        {"email": email, "since": since},
    ).fetchone()
    return row["n"]


def _ip_failures(conn: psycopg.Connection, ip: str, since: datetime) -> int:
    """Falhas do IP na janela. Um sucesso de qualquer conta não apaga este histórico.

    O limite por IP é a defesa contra password spraying (a mesma senha testada em
    muitos e-mails); zerá-lo com um login válido permitiria intercalar tentativas
    e nunca ser bloqueado.
    """
    row = conn.execute(
        "select count(*) as n from login_attempt"
        " where ip = %s and not success and at > %s",
        (ip, since),
    ).fetchone()
    return row["n"]


def login_blocked(conn: psycopg.Connection, email: str, ip: str | None) -> bool:
    """True se o e-mail ou o IP já excederam as falhas na janela."""
    email = email.strip().lower()
    since = datetime.now(timezone.utc) - LOGIN_WINDOW
    if _email_failures(conn, email, since) >= MAX_FAILS_PER_EMAIL:
        return True
    ip = _valid_ip(ip)
    if ip is None:
        return False
    return _ip_failures(conn, ip, since) >= MAX_FAILS_PER_IP


def _too_many_failures(conn: psycopg.Connection, email: str, ip: str | None, since: datetime) -> bool:
    """Como login_blocked, mas a tentativa atual já está registrada (por isso `>`)."""
    if _email_failures(conn, email, since) > MAX_FAILS_PER_EMAIL:
        return True
    if ip is None:
        return False
    return _ip_failures(conn, ip, since) > MAX_FAILS_PER_IP


def attempt_login(
    conn: psycopg.Connection, email: str, password: str, ip: str | None = None
) -> tuple[dict[str, Any] | None, bool]:
    """Verifica a senha e registra a tentativa de forma atômica.

    A tentativa entra como falha **antes** da verificação; se a senha conferir, a
    mesma linha vira sucesso. O bloqueio é decidido com a contagem já incluindo a
    tentativa atual, então requisições simultâneas não passam todas pela janela.
    Um advisory lock por e-mail (e por IP) serializa apenas as tentativas da mesma
    conta/IP; a verificação argon2 pode ficar dentro dele sem afetar outras contas.

    Se a tentativa já chega bloqueada, a linha inserida é removida antes do commit:
    insistir durante o bloqueio não prolonga a janela nem consome o limite do IP
    (o que derrubaria todos atrás do mesmo NAT).

    Devolve `(usuário_ou_None, bloqueado)`. A resposta é a mesma exista ou não a
    conta, para não revelar quais e-mails estão cadastrados.
    """
    email = email.strip().lower()
    ip = _valid_ip(ip)
    since = datetime.now(timezone.utc) - LOGIN_WINDOW
    with conn.transaction():
        conn.execute("select pg_advisory_xact_lock(hashtext(%s))", (f"login:email:{email}",))
        if ip is not None:
            conn.execute("select pg_advisory_xact_lock(hashtext(%s))", (f"login:ip:{ip}",))
        attempt_id = conn.execute(
            "insert into login_attempt (email, ip, success) values (%s, %s, false) returning id",
            (email, ip),
        ).fetchone()["id"]
        if _too_many_failures(conn, email, ip, since):
            # Tentativa recusada sem verificar senha: não conta como falha, senão quem
            # insiste durante o bloqueio o prolonga e infla o contador do IP (NAT).
            conn.execute("delete from login_attempt where id = %s", (attempt_id,))
            return None, True
        user = authenticate(conn, email, password)
        if user is not None:
            conn.execute("update login_attempt set success = true where id = %s", (attempt_id,))
        return user, False


def record_login_attempt(conn: psycopg.Connection, email: str, ip: str | None, success: bool) -> None:
    """Registra uma tentativa já decidida (usado por testes e rotinas administrativas)."""
    conn.execute(
        "insert into login_attempt (email, ip, success) values (%s, %s, %s)",
        (email.strip().lower(), _valid_ip(ip), success),
    )


def user_workspaces(conn: psycopg.Connection, email: str) -> list[dict[str, Any]]:
    return conn.execute("select * from user_workspaces(%s)", (email,)).fetchall()


def csrf_ok(expected: str | None, received: str | None) -> bool:
    return bool(expected and received and hmac.compare_digest(expected, received))

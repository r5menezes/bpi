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
        _hasher.verify(_DUMMY_HASH, password)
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
    try:
        ipaddress.ip_address(ip or "")
    except ValueError:
        ip = None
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
    cur = conn.execute("delete from user_session where expires_at <= now()")
    return cur.rowcount


def csrf_ok(expected: str | None, received: str | None) -> bool:
    return bool(expected and received and hmac.compare_digest(expected, received))

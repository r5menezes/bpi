"""Conector de e-mail via SMTP: serve para Mailpit (dev) e provedores transacionais
(Amazon SES, Postmark, Brevo...) sem mudar código, só variáveis de ambiente.

    BPI_SMTP_HOST=127.0.0.1   BPI_SMTP_PORT=1025          # Mailpit local
    BPI_SMTP_TLS=none|starttls|ssl                        # produção: starttls (587) ou ssl (465)
    BPI_SMTP_USER=...         BPI_SMTP_PASSWORD=...       # se o provedor exigir
    BPI_SMTP_FROM="BPI <nao-responda@exemplo.com.br>"
"""
from __future__ import annotations

import os
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate

from bpi.channels import ConfigError, OutboundMessage, PermanentError

AUTH_CODES = {530, 534, 535}  # autenticação exigida / mecanismo fraco / credenciais inválidas


@dataclass
class SmtpConnector:
    host: str = "127.0.0.1"
    port: int = 1025
    tls: str = "none"
    user: str | None = None
    password: str | None = None
    sender: str = "BPI <nao-responda@localhost>"
    timeout: float = 20.0
    name: str = "smtp"

    @classmethod
    def from_env(cls) -> "SmtpConnector":
        tls = os.environ.get("BPI_SMTP_TLS", "none").strip().lower()
        if tls not in ("none", "starttls", "ssl"):
            raise ConfigError(f"BPI_SMTP_TLS inválido: {tls!r}")
        if os.environ.get("BPI_ENV", "").lower() == "production" and tls == "none":
            raise ConfigError("Em produção use BPI_SMTP_TLS=starttls ou ssl.")
        return cls(
            host=os.environ.get("BPI_SMTP_HOST", "127.0.0.1"),
            port=int(os.environ.get("BPI_SMTP_PORT", "1025")),
            tls=tls,
            user=os.environ.get("BPI_SMTP_USER") or None,
            password=os.environ.get("BPI_SMTP_PASSWORD") or None,
            sender=os.environ.get("BPI_SMTP_FROM", "BPI <nao-responda@localhost>"),
        )

    def _build(self, msg: OutboundMessage) -> EmailMessage:
        em = EmailMessage()
        em["From"] = self.sender
        em["To"] = msg.recipient
        em["Subject"] = msg.subject
        em["Date"] = formatdate(localtime=False)
        # Id estável = id do outbox: rastreável e permite ao provedor deduplicar.
        em["Message-ID"] = f"<{msg.id}@bpi.local>"
        em["X-BPI-Message-Id"] = msg.id
        em["X-BPI-Workspace"] = msg.workspace_id
        em.set_content(msg.body)
        if msg.attachment_html and msg.attachment_name:
            em.add_attachment(msg.attachment_html, subtype="html", filename=msg.attachment_name)
        return em

    def send(self, msg: OutboundMessage) -> str | None:
        if "@" not in msg.recipient or any(c in msg.recipient for c in "\r\n"):
            raise PermanentError(f"Destinatário de e-mail inválido: {msg.recipient!r}")
        em = self._build(msg)
        ctx = ssl.create_default_context()
        try:
            if self.tls == "ssl":
                server: smtplib.SMTP = smtplib.SMTP_SSL(self.host, self.port, timeout=self.timeout, context=ctx)
            else:
                server = smtplib.SMTP(self.host, self.port, timeout=self.timeout)
            with server:
                if self.tls == "starttls":
                    server.starttls(context=ctx)
                if self.user:
                    server.login(self.user, self.password or "")
                server.send_message(em)
        except smtplib.SMTPRecipientsRefused as exc:
            raise PermanentError(f"Destinatário recusado: {exc.recipients}") from exc
        except smtplib.SMTPResponseException as exc:
            # Autenticação (530/534/535) é problema de configuração do servidor, não da
            # mensagem: tratar como definitivo descartaria TODA a fila por uma senha errada.
            # Fica como temporário; depois de corrigida a configuração, o retry entrega.
            if exc.smtp_code in AUTH_CODES or isinstance(exc, smtplib.SMTPAuthenticationError):
                raise
            if 500 <= exc.smtp_code < 600:  # 5xx = definitivo; 4xx = temporário
                raise PermanentError(f"SMTP {exc.smtp_code}: {exc.smtp_error!r}") from exc
            raise
        return em["Message-ID"]

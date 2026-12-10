"""Conectores de saída: como uma mensagem do outbox chega a alguém.

O outbox guarda *o que* enviar e *por qual canal* (email, whatsapp, slack, teams...).
Cada canal é atendido por um conector com a mesma interface (`Connector.send`).
Os blueprints nunca falam com conectores: só o despachante (`bpi.core.dispatcher`).

Configuração (variável de ambiente), canal=conector separados por vírgula:

    BPI_CHANNELS="email=smtp"                 # produção/desenvolvimento com Mailpit
    BPI_CHANNELS="email=smtp,whatsapp=console"

Canal sem conector configurado não é enviado: a mensagem espera na fila (até expirar).
Para um canal novo, implemente um conector e registre com `register_connector`.
"""
from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class OutboundMessage:
    id: str
    workspace_id: str
    channel: str
    recipient: str        # e-mail, telefone, id de usuário/canal no chat... (depende do canal)
    subject: str
    body: str
    attachment_name: str | None = None   # arquivo HTML anexo (ex.: o book); chat pode ignorar
    attachment_html: str | None = None


class Connector(Protocol):
    name: str

    def send(self, msg: OutboundMessage) -> str | None:
        """Entrega a mensagem. Devolve o id do provedor (se houver).

        Levante `PermanentError` quando tentar de novo não adianta (destinatário
        inválido, recusado); qualquer outra exceção é tratada como temporária.
        """
        ...


class PermanentError(Exception):
    """Falha definitiva: a mensagem vai para 'failed' sem novas tentativas."""


class ConfigError(ValueError):
    pass


_FACTORIES: dict[str, Callable[[], Connector]] = {}


def register_connector(kind: str, factory: Callable[[], Connector]) -> None:
    """Registra um tipo de conector (ex.: 'smtp', 'console', 'slack_webhook')."""
    _FACTORIES[kind] = factory


def connectors_from_env(spec: str | None = None) -> dict[str, Connector]:
    """Monta {canal: conector} a partir de BPI_CHANNELS."""
    spec = os.environ.get("BPI_CHANNELS", "") if spec is None else spec
    out: dict[str, Connector] = {}
    for item in filter(None, (p.strip() for p in spec.split(","))):
        channel, sep, kind = item.partition("=")
        channel, kind = channel.strip().lower(), kind.strip().lower()
        if not sep or not channel or not kind:
            raise ConfigError(f"BPI_CHANNELS inválido: {item!r} (use canal=conector)")
        if kind not in _FACTORIES:
            raise ConfigError(f"Conector desconhecido {kind!r}; disponíveis: {', '.join(sorted(_FACTORIES))}")
        out[channel] = _FACTORIES[kind]()
    return out


def _register_builtin() -> None:
    from bpi.channels.console import ConsoleConnector
    from bpi.channels.smtp import SmtpConnector

    register_connector("console", ConsoleConnector)
    register_connector("smtp", SmtpConnector.from_env)


_register_builtin()

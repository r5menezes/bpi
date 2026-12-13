"""Conector de desenvolvimento: só registra no log (não entrega a ninguém)."""
from __future__ import annotations

import logging

from bpi.channels import OutboundMessage

log = logging.getLogger("bpi.channels.console")


class ConsoleConnector:
    name = "console"

    def send(self, msg: OutboundMessage) -> str | None:
        log.info("[%s] para %s: %s\n%s", msg.channel, msg.recipient, msg.subject, msg.body)
        return None

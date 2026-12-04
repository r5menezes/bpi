"""Despachante do outbox e conectores de canal."""
import os
import smtplib
import threading
from datetime import timedelta

import pytest

from bpi.channels import ConfigError, OutboundMessage, PermanentError, connectors_from_env
from bpi.channels.console import ConsoleConnector
from bpi.channels.smtp import SmtpConnector
from bpi.core import dispatcher
from bpi.core.outbox import queue_message
from bpi.db import connect, workspace_tx
from conftest import sp

NOW = sp(11, 9)


class Fake:
    name = "fake"

    def __init__(self, fail=None):
        self.sent, self.fail = [], fail

    def send(self, msg):
        if self.fail:
            raise self.fail
        self.sent.append(msg)
        return f"ref-{len(self.sent)}"


def _queue(conn, ws, channel="email", recipient="maria@exemplo.com.br", n=1):
    with workspace_tx(conn, ws):
        ids = [queue_message(conn, ws, recipient, f"Assunto {i}", "corpo", channel=channel) for i in range(n)]
    # As mensagens nasceram "agora" (relógio real); trazemos para a linha do tempo do teste.
    conn.execute("update outbox_message set created_at = %s, next_attempt_at = %s", (NOW, NOW))
    return ids


def _row(conn, msg_id):
    return conn.execute("select * from outbox_message where id = %s", (msg_id,)).fetchone()


def test_config_de_canais():
    c = connectors_from_env("email=smtp, whatsapp=console")
    assert isinstance(c["email"], SmtpConnector) and isinstance(c["whatsapp"], ConsoleConnector)
    assert connectors_from_env("") == {}
    for bad in ("email", "email=pombo", "=smtp"):
        with pytest.raises(ConfigError):
            connectors_from_env(bad)


def test_envia_e_registra(conn, workspace):
    (mid,) = _queue(conn, workspace)
    fake = Fake()
    assert dispatcher.dispatch_once(conn, {"email": fake}, NOW) == {"sent": 1, "retry": 0, "failed": 0}
    r = _row(conn, mid)
    assert r["status"] == "sent" and r["provider_ref"] == "ref-1" and r["attempts"] == 1
    assert fake.sent[0].recipient == "maria@exemplo.com.br" and fake.sent[0].id == str(mid)
    assert dispatcher.dispatch_once(conn, {"email": fake}, NOW)["sent"] == 0      # não reenvia


def test_canal_sem_conector_espera_e_depois_expira(conn, workspace):
    (mid,) = _queue(conn, workspace, channel="slack", recipient="#diretoria")
    assert dispatcher.dispatch_once(conn, {"email": Fake()}, NOW)["sent"] == 0
    assert _row(conn, mid)["status"] == "queued"
    dispatcher.housekeeping(conn, NOW + timedelta(hours=73))
    r = _row(conn, mid)
    assert r["status"] == "failed" and r["last_error"].startswith("expirada")


def test_falha_temporaria_tenta_de_novo_com_backoff(conn, workspace):
    (mid,) = _queue(conn, workspace)
    flaky = Fake(fail=ConnectionError("smtp fora"))
    t = NOW
    for attempt in range(1, dispatcher.MAX_ATTEMPTS):
        assert dispatcher.dispatch_once(conn, {"email": flaky}, t)["retry"] == 1
        r = _row(conn, mid)
        assert r["status"] == "queued" and r["next_attempt_at"] == t + timedelta(minutes=2 ** (attempt - 1))
        assert dispatcher.dispatch_once(conn, {"email": flaky}, t)["retry"] == 0  # antes do backoff: nada
        t = r["next_attempt_at"]
    assert dispatcher.dispatch_once(conn, {"email": flaky}, t)["failed"] == 1
    assert _row(conn, mid)["status"] == "failed"


def test_falha_definitiva_nao_tenta_de_novo(conn, workspace):
    (mid,) = _queue(conn, workspace)
    assert dispatcher.dispatch_once(conn, {"email": Fake(fail=PermanentError("caixa inexistente"))}, NOW)["failed"] == 1
    r = _row(conn, mid)
    assert r["status"] == "failed" and "caixa inexistente" in r["last_error"]


def test_smtp_recusa_destinatario_invalido_sem_conectar():
    from bpi.channels import OutboundMessage

    with pytest.raises(PermanentError):
        SmtpConnector(port=1).send(OutboundMessage("1", "w", "email", "sem-arroba", "s", "b"))


def test_envio_travado_volta_para_a_fila(conn, workspace):
    (mid,) = _queue(conn, workspace)
    assert len(dispatcher.claim(conn, ["email"], NOW)) == 1            # processo "morre" aqui
    dispatcher.housekeeping(conn, NOW + timedelta(minutes=5))
    assert _row(conn, mid)["status"] == "sending"
    dispatcher.housekeeping(conn, NOW + timedelta(minutes=11))
    assert _row(conn, mid)["status"] == "queued"


def test_dois_despachantes_nao_enviam_a_mesma_mensagem(conn, workspace):
    _queue(conn, workspace, n=40)
    dsn = os.environ["BPI_TEST_DATABASE_URL"]
    sent: list[str] = []
    lock = threading.Lock()

    class Collect:
        name = "collect"

        def send(self, msg):
            with lock:
                sent.append(msg.id)

    def run():
        with connect(dsn) as c:
            while dispatcher.dispatch_once(c, {"email": Collect()}, NOW, limit=3)["sent"]:
                pass

    ts = [threading.Thread(target=run) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(sent) == 40 and len(set(sent)) == 40


def test_publicacao_envia_o_painel_aos_destinatarios(conn, workspace):
    from bpi import worker
    from bpi.blueprints.weekly_report import service as weekly

    worker.tick_schedules(conn, sp(7, 10))
    tk = {r["participant_name"]: r["token"] for r in conn.execute("select participant_name, token from checkin_request")}
    weekly.record_response(conn, tk["Maria"], ["Fechei 2 contratos.", "", ""], "Termos da renovação", sp(11, 10))
    run_id = conn.execute("select id from workflow_run").fetchone()["id"]
    weekly.compile_cycle(conn, workspace, run_id, sp(13, 23, 59))
    appr = weekly.pending_approvals(conn, workspace)[0]
    weekly.decide(conn, workspace, appr["id"], "luiza@exemplo.com.br", True, sp(14, 9))
    msg = conn.execute("select * from outbox_message where recipient = 'diretoria@exemplo.com.br'").fetchone()
    assert msg["subject"].startswith("Relatório semanal — semana de 07/12")
    assert "RESUMO EXECUTIVO" in msg["body"] and "Fechei 2 contratos." in msg["body"]


@pytest.mark.skipif(os.environ.get("BPI_MAILPIT_TEST") != "1", reason="Mailpit não habilitado")
def test_integracao_mailpit(conn, workspace):
    import httpx

    api = os.environ.get("BPI_MAILPIT_API", "http://127.0.0.1:8025")
    (mid,) = _queue(conn, workspace, recipient="maria.jose@exemplo.com.br")
    assert dispatcher.dispatch_once(conn, {"email": SmtpConnector.from_env()}, NOW)["sent"] == 1
    found = httpx.get(f"{api}/api/v1/search", params={"query": f"to:maria.jose@exemplo.com.br"}).json()
    assert any(m["MessageID"] == f"{mid}@bpi.local" for m in found["messages"])


class _FakeSMTP:
    """smtplib.SMTP de mentira: responde ao envio com o erro configurado."""

    error: Exception | None = None

    def __init__(self, *a, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, *a):
        pass

    def send_message(self, msg):
        if self.error:
            raise self.error


@pytest.mark.parametrize("error, permanente", [
    (smtplib.SMTPAuthenticationError(535, b"credenciais invalidas"), False),
    (smtplib.SMTPSenderRefused(530, b"auth required", "nao-responda@exemplo.com.br"), False),
    (smtplib.SMTPDataError(550, b"mailbox unavailable"), True),
    (smtplib.SMTPDataError(451, b"tente depois"), False),
])
def test_smtp_erro_de_autenticacao_nao_descarta_a_mensagem(monkeypatch, error, permanente):
    """Senha SMTP errada é configuração: a mensagem fica para nova tentativa."""
    monkeypatch.setattr(_FakeSMTP, "error", error)
    monkeypatch.setattr(smtplib, "SMTP", _FakeSMTP)
    smtp = SmtpConnector(user="luiza@exemplo.com.br", password="x")
    msg = OutboundMessage(id="1", workspace_id="w", channel="email", recipient="maria@exemplo.com.br",
                          subject="s", body="b")
    with pytest.raises(PermanentError if permanente else smtplib.SMTPException) as info:
        smtp.send(msg)
    assert isinstance(info.value, PermanentError) == permanente

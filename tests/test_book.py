"""Book (entrega final): anexo sem login, escape do texto, horário local e lembrete ao gestor."""
from datetime import time
from email import message_from_bytes

from bpi import worker
from bpi.blueprints.weekly_report import logic as L
from bpi.blueprints.weekly_report import service as weekly
from bpi.channels import OutboundMessage
from bpi.channels.smtp import SmtpConnector
from conftest import sp

APPROVER = "luiza@exemplo.com.br"


def _compiled(conn, text="Fechei 2 contratos."):
    worker.tick_schedules(conn, sp(7, 10))
    token = conn.execute("select token from checkin_request where participant_name = 'Maria'").fetchone()["token"]
    weekly.record_response(conn, token, [text, "", ""], "Desconto do cliente Y", sp(11, 11, 5))
    while worker.run_once(conn, sp(13, 23, 59), "test"):
        pass


def _sent_to(conn, recipient):
    return conn.execute("select * from outbox_message where recipient = %s order by created_at", (recipient,)).fetchall()


def test_book_vai_anexo_com_fonte_e_horario_de_brasilia(conn, workspace):
    _compiled(conn, "Fechei <script>alert(1)</script> contratos.")
    appr = weekly.pending_approvals(conn, workspace)[0]
    weekly.decide(conn, workspace, appr["id"], APPROVER, True, sp(14, 9))
    msg = _sent_to(conn, "diretoria@exemplo.com.br")[0]
    html = msg["attachment_html"]
    assert msg["attachment_name"] == "relatorio-semanal-2026-12-07.html"
    assert "Desconto do cliente Y" in html and 'href="#resposta-1"' in html and 'id="resposta-1"' in html
    assert "14/12 às 09:00 (horário de Brasília)" in html          # e não 12:00 UTC
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html


def test_smtp_anexa_o_book():
    msg = OutboundMessage(id="1", workspace_id="w", channel="email", recipient="diretoria@exemplo.com.br",
                          subject="s", body="corpo", attachment_name="book.html", attachment_html="<p>ação</p>")
    em = message_from_bytes(SmtpConnector()._build(msg).as_bytes())
    anexo = [p for p in em.walk() if p.get_filename() == "book.html"][0]
    assert anexo.get_content_type() == "text/html" and "ação" in anexo.get_payload(decode=True).decode()


def test_lembrete_unico_ao_gestor_na_tarde_da_entrega(conn, workspace):
    _compiled(conn)
    antes = len(_sent_to(conn, APPROVER))
    assert not worker.run_once(conn, sp(14, 13, 59), "test")
    assert worker.run_once(conn, sp(14, 14), "test")
    assert not worker.run_once(conn, sp(15, 14), "test")               # um só
    assert [m["subject"].split(":")[0] for m in _sent_to(conn, APPROVER)[antes:]] == ["Lembrete"]
    assert weekly.board(conn, workspace) == []                          # nunca publica sozinho


def test_sem_lembrete_depois_de_aprovado(conn, workspace):
    _compiled(conn)
    appr = weekly.pending_approvals(conn, workspace)[0]
    weekly.decide(conn, workspace, appr["id"], APPROVER, True, sp(14, 9))
    antes = len(_sent_to(conn, APPROVER))
    while worker.run_once(conn, sp(14, 14), "test"):
        pass
    assert len(_sent_to(conn, APPROVER)) == antes


def test_horario_do_lembrete():
    quando = L.approval_reminder_at(sp(14, 15), sp(14, 8), time(14, 0), "America/Sao_Paulo")
    assert (quando.day, quando.hour) == (15, 14)                        # compilou depois das 14h

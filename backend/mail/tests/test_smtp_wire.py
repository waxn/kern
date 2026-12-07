"""The real SMTP sender against a minimal wire-level SMTP server."""

import base64
import smtplib
import socketserver
import threading

import pytest

from mail.smtp import SmtpSender


class _SMTP(socketserver.StreamRequestHandler):
    def reply(self, line):
        self.wfile.write(line.encode() + b"\r\n")

    def handle(self):
        srv = self.server
        self.reply("220 test ESMTP")
        rcpts, sender = [], None
        while True:
            line = self.rfile.readline()
            if not line:
                return
            cmd = line.decode().strip()
            up = cmd.upper()
            if up.startswith(("EHLO", "HELO")):
                self.reply("250-test")
                self.reply("250 AUTH PLAIN LOGIN")
            elif up.startswith("AUTH PLAIN"):
                creds = base64.b64decode(cmd.split()[2]).split(b"\0")
                ok = creds[1:] == [srv.user.encode(), srv.password.encode()]
                self.reply("235 ok" if ok else "535 bad credentials")
            elif up.startswith("MAIL FROM:"):
                sender = cmd[10:].strip("<> ")
                self.reply("250 ok")
            elif up.startswith("RCPT TO:"):
                rcpt = cmd[8:].strip("<> ")
                if rcpt in srv.reject:
                    self.reply("550 no such user")
                else:
                    rcpts.append(rcpt)
                    self.reply("250 ok")
            elif up == "DATA":
                self.reply("354 go")
                data = b""
                while True:
                    chunk = self.rfile.readline()
                    if chunk in (b".\r\n", b""):
                        break
                    data += chunk[1:] if chunk.startswith(b"..") else chunk
                srv.delivered.append((sender, list(rcpts), data))
                self.reply("250 queued")
            elif up == "QUIT":
                self.reply("221 bye")
                return
            else:
                self.reply("250 ok")


class SMTPServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _SMTP)
        self.user, self.password = "me@manifest.test", "test-mail-password"
        self.reject = {"nobody@x.test"}
        self.delivered = []


@pytest.fixture
def smtpd(settings, monkeypatch):
    from kern import secretbox
    from mail import account
    from mail.models import MailAccount

    srv = SMTPServer()
    MailAccount.objects.filter(pk=1).update(password_enc=secretbox.encrypt(srv.password))
    account.invalidate()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    settings.MAIL = {**settings.MAIL, "SMTP_HOST": "127.0.0.1", "SMTP_PORT": srv.server_address[1],
                     "SMTP_SECURITY": "ssl", "USERNAME": "me@manifest.test"}
    # The test server is plain TCP on 127.0.0.1; production code path (lookup, check, pinned
    # connection) is otherwise unchanged.
    from mail import hosts, smtp

    monkeypatch.setattr(hosts, "local_allowed", lambda: True)
    monkeypatch.setattr(smtp, "_PinnedSMTP_SSL",
                        lambda host, port, addresses, timeout=None, context=None: smtp._PinnedSMTP(host, port, addresses, timeout=timeout))
    yield srv
    srv.shutdown()
    srv.server_close()


RAW = b"From: Me <me@manifest.test>\r\nTo: a@x.test\r\nSubject: hi\r\n\r\nHello\r\n.leading dot line\r\n"


def test_send_delivers_and_reports_partial_refusals(smtpd):
    refused = SmtpSender().send("me@manifest.test", ["a@x.test", "nobody@x.test"], RAW)
    assert list(refused) == ["nobody@x.test"] and refused["nobody@x.test"][0] == 550
    sender, rcpts, data = smtpd.delivered[0]
    assert sender == "me@manifest.test" and rcpts == ["a@x.test"]
    assert b"Subject: hi" in data and b".leading dot line" in data  # dot-stuffing round trip


def test_send_fails_when_everyone_is_refused(smtpd):
    with pytest.raises(smtplib.SMTPRecipientsRefused):
        SmtpSender().send("me@manifest.test", ["nobody@x.test"], RAW)


def test_bad_password_raises(smtpd):
    smtpd.password = "something-else"
    with pytest.raises(smtplib.SMTPAuthenticationError):
        SmtpSender().send("me@manifest.test", ["a@x.test"], RAW)


def test_connects_to_the_address_it_checked(smtpd, settings, monkeypatch):
    """DNS rebinding: the name is looked up once; the connection goes to that answer, never to a
    second lookup that could point somewhere private."""
    import socket

    from mail import hosts

    real = socket.getaddrinfo
    lookups = []

    def fake(host, port, *a, **k):
        if host == "smtp.rebind.test":
            lookups.append(host)
            if len(lookups) > 1:
                raise AssertionError("looked the name up a second time")
            return real("127.0.0.1", port, *a, **k)
        return real(host, port, *a, **k)

    monkeypatch.setattr(socket, "getaddrinfo", fake)
    settings.MAIL = {**settings.MAIL, "SMTP_HOST": "smtp.rebind.test"}
    assert SmtpSender().send("me@manifest.test", ["a@x.test"], RAW) == {}
    assert lookups == ["smtp.rebind.test"] and len(smtpd.delivered) == 1

    monkeypatch.setattr(hosts, "local_allowed", lambda: False)  # 127.0.0.1 is private: refused, nothing sent
    lookups.clear()
    with pytest.raises(hosts.HostNotAllowed):
        SmtpSender().send("me@manifest.test", ["a@x.test"], RAW)
    assert len(smtpd.delivered) == 1


def test_implicit_tls_keeps_the_name_for_sni_and_verification(monkeypatch):
    import ssl

    from mail import hosts, smtp

    seen = {}

    class Ctx:
        def wrap_socket(self, sock, server_hostname=None):
            seen["sni"] = server_hostname
            raise ssl.SSLError("stop here")

    monkeypatch.setattr(hosts, "connect_pinned", lambda addresses, timeout: seen.setdefault("to", addresses) and object())
    with pytest.raises(ssl.SSLError):
        smtp._PinnedSMTP_SSL("smtp.example.test", 465, [(2, ("203.0.113.5", 465))], timeout=5, context=Ctx())
    assert seen == {"to": [(2, ("203.0.113.5", 465))], "sni": "smtp.example.test"}

"""SMTP submission (TLS only)."""

from __future__ import annotations

import smtplib
import ssl

from . import account, hosts


class _PinnedSMTP(smtplib.SMTP):
    """smtplib.SMTP that connects to addresses vetted by hosts.resolve, never to a fresh lookup of
    the name. The name stays the connection's host, so STARTTLS still sends it as SNI and verifies
    the certificate against it."""

    def __init__(self, host: str, port: int, addresses: list[tuple], **kw):
        self._addresses = addresses
        super().__init__(host, port, **kw)

    def _get_socket(self, host, port, timeout):
        return hosts.connect_pinned(self._addresses, timeout)


class _PinnedSMTP_SSL(smtplib.SMTP_SSL):
    """The same for implicit TLS (port 465): TLS over the pinned socket, SNI and certificate check
    against the name."""

    def __init__(self, host: str, port: int, addresses: list[tuple], **kw):
        self._addresses = addresses
        super().__init__(host, port, **kw)

    def _get_socket(self, host, port, timeout):
        sock = hosts.connect_pinned(self._addresses, timeout)
        return self.context.wrap_socket(sock, server_hostname=self._host)


def open_client(host: str, port: int, security: str, context: ssl.SSLContext, timeout: float) -> smtplib.SMTP:
    """A connected, TLS-protected SMTP client for a user-entered server: the host is looked up once,
    every address checked (mail/hosts.py), and the connection goes to the checked address."""
    addresses = hosts.resolve(host, port)
    if security == "starttls":
        client = _PinnedSMTP(host, port, addresses, timeout=timeout)
        try:
            client.starttls(context=context)
        except BaseException:
            client.close()
            raise
        return client
    return _PinnedSMTP_SSL(host, port, addresses, timeout=timeout, context=context)


class SmtpSender:
    """Sends as the account that was active when it was created."""

    def __init__(self):
        self.cfg = account.cfg()
        self.password = account.password()

    def _context(self):
        ctx = ssl.create_default_context()
        if not self.cfg["TLS_VERIFY"]:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        return ctx

    def send(self, envelope_from: str, recipients: list[str], raw: bytes) -> dict:
        """Returns {recipient: (code, msg)} for recipients the server refused
        while accepting others. Raises if nobody accepted it. A "send as" address with a
        server of its own (mail/identities.py) goes out through that server."""
        from . import identities

        ident = identities.own_server(envelope_from)
        if ident is not None:
            return identities.send(ident, envelope_from, recipients, raw)
        client = open_client(self.cfg["SMTP_HOST"], self.cfg["SMTP_PORT"], self.cfg["SMTP_SECURITY"],
                             self._context(), timeout=60)
        try:
            client.login(self.cfg["LOGIN"], self.password)
            refused = client.sendmail(envelope_from, recipients, raw)
            return {k: (v[0], v[1].decode("utf-8", "replace") if isinstance(v[1], bytes) else str(v[1]))
                    for k, v in (refused or {}).items()}
        finally:
            try:
                client.quit()
            except smtplib.SMTPException:
                pass

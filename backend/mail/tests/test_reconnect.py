import socket
import time

import pytest

from mail import hosts
from mail.imap.client import _keepalive
from mail.supervisor import Supervisor
from mail.worker import Worker


def no_dns(*a, **k):
    raise socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution")


def test_failed_lookup_is_a_connection_error(monkeypatch):
    monkeypatch.setattr(hosts, "local_allowed", lambda: False)
    monkeypatch.setattr(socket, "getaddrinfo", no_dns)
    with pytest.raises(OSError) as e:
        hosts.check("imap.example.com", 993)
    assert isinstance(e.value, hosts.HostNotAllowed)


@pytest.mark.parametrize("code, temporary", [(socket.EAI_AGAIN, True), (socket.EAI_NONAME, False)])
def test_worker_notes_only_a_resolver_that_cannot_answer(monkeypatch, code, temporary):
    def lookup(*a, **k):
        raise socket.gaierror(code, "lookup failed")

    monkeypatch.setattr(hosts, "local_allowed", lambda: False)
    monkeypatch.setattr(socket, "getaddrinfo", lookup)

    def connect():
        hosts.check("imap.example.com", 993)

    w = Worker(connect, None, use_idle=False, require_config=False)
    monkeypatch.setattr(w.stop, "wait", lambda *_: w.stop.set())
    w.run_forever()
    assert (w.unresolved_since is not None) is temporary


class Thread:
    def __init__(self, since):
        self.worker = type("W", (), {"unresolved_since": since})()


def test_restart_only_when_every_mailbox_is_stuck():
    s = Supervisor()
    s.dns_restart_after = 600
    old = time.monotonic() - 601
    assert not s.dns_stuck()
    s.threads = {1: Thread(old)}
    assert s.dns_stuck()
    s.threads[2] = Thread(None)
    assert not s.dns_stuck()
    s.threads = {1: Thread(time.monotonic())}
    assert not s.dns_stuck()
    s.threads = {1: Thread(old)}
    s.dns_restart_after = 0
    assert not s.dns_stuck()


def test_idle_connection_sends_keepalives():
    with socket.socket() as sock:
        _keepalive(sock)
        assert sock.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE)

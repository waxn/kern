import pytest

from mail import imgproxy


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "172.16.3.4", "192.168.1.1", "169.254.169.254",
                                "100.64.0.1", "0.0.0.0", "::1", "fc00::1", "fe80::1", "::ffff:127.0.0.1",
                                "224.0.0.1", "240.0.0.1"])
def test_private_addresses_refused(ip):
    assert not imgproxy.is_public_ip(ip)


def test_public_address_allowed():
    assert imgproxy.is_public_ip("93.184.215.14")
    assert imgproxy.is_public_ip("2606:4700::1111")


def test_signature():
    url = "https://img.example/a.png"
    sig = imgproxy.sign(url)
    assert imgproxy.verify(url, sig)
    assert not imgproxy.verify(url + "x", sig)
    assert not imgproxy.verify(url, "")


def test_fetch_refuses_internal_hosts():
    with pytest.raises(imgproxy.ProxyError):
        imgproxy.fetch("http://localhost:8000/healthz")
    with pytest.raises(imgproxy.ProxyError):
        imgproxy.fetch("http://169.254.169.254/latest/meta-data")
    with pytest.raises(imgproxy.ProxyError):
        imgproxy.fetch("file:///etc/passwd")
    with pytest.raises(imgproxy.ProxyError):
        imgproxy.fetch("http://user:pw@example.com/x.png")


def test_dns_rebinding_resolver_is_checked():
    calls = []

    def resolver(host, port):
        calls.append(host)
        raise imgproxy.ProxyError("refusing non-public address")

    with pytest.raises(imgproxy.ProxyError):
        imgproxy.fetch("https://rebind.example/x.png", resolver=resolver)
    assert calls == ["rebind.example"]


# --- a slow-drip server can't hold a request thread ---------------------------------------

import socket  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402


def _drip_server(head: bytes, drip_headers: bool, silent: bool = False):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)

    def serve():
        conn, _ = srv.accept()
        conn.recv(4096)
        try:
            if drip_headers:
                for b in head:  # the status line and headers, one byte at a time
                    conn.sendall(bytes([b]))
                    time.sleep(0.2)
            else:
                conn.sendall(head)
            while silent:  # say nothing, keep the connection open
                time.sleep(0.2)
            while True:  # then the body, forever
                conn.sendall(b"x")
                time.sleep(0.2)
        except OSError:
            pass
        finally:
            conn.close()
            srv.close()

    threading.Thread(target=serve, daemon=True).start()
    return srv.getsockname()[1]


@pytest.mark.parametrize("drip_headers", [False, True])
def test_fetch_has_a_total_deadline(monkeypatch, drip_headers):
    monkeypatch.setattr(imgproxy, "TOTAL_DEADLINE", 1.0)
    port = _drip_server(b"HTTP/1.1 200 OK\r\nContent-Type: image/png\r\n\r\n\x89PNG\r\n\x1a\n", drip_headers)
    start = time.monotonic()
    with pytest.raises(imgproxy.ProxyError, match="too slow"):
        imgproxy.fetch(f"http://img.example:{port}/x.png", resolver=lambda host, p: "127.0.0.1")
    assert time.monotonic() - start < 3


def test_one_click_unsubscribe_has_a_total_deadline(monkeypatch):
    from mail import unsubscribe

    monkeypatch.setattr(imgproxy, "TOTAL_DEADLINE", 1.0)
    port = _drip_server(b"", drip_headers=False, silent=True)  # never answers the TLS handshake
    start = time.monotonic()
    with pytest.raises(imgproxy.ProxyError, match="too long"):
        unsubscribe.one_click(f"https://list.example:{port}/u", resolver=lambda host, p: "127.0.0.1")
    assert time.monotonic() - start < 3

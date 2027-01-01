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


# --- pictures that used to stay broken ----------------------------------------------------

import http.server  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 200


@pytest.fixture
def sender(monkeypatch):
    """A sender's picture server. `plan(path, nth request)` says what it answers: (status, type, body,
    Content-Length), or None to drop the connection. Yields (plan setter, base url, paths asked for)."""
    monkeypatch.setattr(imgproxy, "RETRY_PAUSE", 0.01)
    asked, box = [], {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            asked.append(self.path)
            answer = box["plan"](self.path, len(asked))
            if answer is None:
                self.close_connection = True
                return
            status, ctype, body, length = answer
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(length))
            self.end_headers()
            self.wfile.write(body)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    yield (lambda plan: box.update(plan=plan)), f"http://img.example:{srv.server_port}", asked
    srv.shutdown()
    srv.server_close()


def _local(host, port):
    return "127.0.0.1"


@pytest.mark.parametrize("first", [None, (503, "text/plain", b"", 0), (200, "image/png", PNG[:50], len(PNG))],
                         ids=["dropped", "busy", "broke-off"])
def test_a_passing_problem_is_tried_again(sender, first):
    plan, base, asked = sender
    plan(lambda path, n: first if n == 1 else (200, "image/png", PNG, len(PNG)))
    assert imgproxy.fetch(base + "/a.png", resolver=_local, tries=3).body == PNG
    assert len(asked) == 2


def test_half_a_picture_is_never_passed_on(sender):
    plan, base, asked = sender
    plan(lambda path, n: (200, "image/png", PNG[:50], len(PNG)))
    with pytest.raises(imgproxy.ProxyError, match="broke off"):
        imgproxy.fetch(base + "/a.png", resolver=_local, tries=3)
    assert len(asked) == 3


def test_a_lasting_problem_is_asked_once(sender):
    plan, base, asked = sender
    plan(lambda path, n: (404, "text/plain", b"", 0))
    with pytest.raises(imgproxy.ProxyError) as e:
        imgproxy.fetch(base + "/a.png", resolver=_local, tries=3)
    assert e.value.status == 404 and len(asked) == 1


def test_no_new_try_once_it_took_long(sender, monkeypatch):
    plan, base, asked = sender
    monkeypatch.setattr(imgproxy, "RETRY_UNTIL", 0)
    plan(lambda path, n: None)
    with pytest.raises(imgproxy.ProxyError):
        imgproxy.fetch(base + "/a.png", resolver=_local, tries=3)
    assert len(asked) == 1


@pytest.mark.parametrize("ctype", ["image/pjpeg", "image/x-png", "image/*", "text/plain", "application/octet-stream"])
def test_mislabeled_pictures_go_by_their_bytes(sender, ctype):
    plan, base, _ = sender
    plan(lambda path, n: (200, ctype, PNG, len(PNG)))
    got = imgproxy.fetch(base + "/a", resolver=_local)
    assert got.content_type == "image/png" and got.body == PNG


@pytest.mark.parametrize("ctype", ["text/html", "image/svg+xml", "text/plain"])
def test_what_is_no_raster_picture_is_refused(sender, ctype):
    plan, base, _ = sender
    page = b"<svg xmlns='http://www.w3.org/2000/svg'><script>1</script></svg>"
    plan(lambda path, n: (200, ctype, page, len(page)))
    with pytest.raises(imgproxy.ProxyError, match="not allowed"):
        imgproxy.fetch(base + "/a", resolver=_local)


def test_spaces_and_accents_are_escaped_and_escapes_kept(sender):
    plan, base, asked = sender
    plan(lambda path, n: (200, "image/png", PNG, len(PNG)))
    imgproxy.fetch(base + "/a b/caf\u00e9%20x.png?q=1 2&r=%C3%A9|[x]", resolver=_local)
    assert asked == ["/a%20b/caf%C3%A9%20x.png?q=1%202&r=%C3%A9|[x]"]


def test_the_second_try_uses_another_address(sender):
    plan, base, asked = sender
    plan(lambda path, n: (200, "image/png", PNG, len(PNG)))
    # ::1 is not listening there, like a server whose IPv6 goes nowhere.
    got = imgproxy.fetch(base + "/a.png", resolver=lambda h, p: ["::1", "127.0.0.1"], tries=2)
    assert got.body == PNG and len(asked) == 1


def test_addresses_take_turns_and_one_private_refuses_all(monkeypatch):
    def answers(*ips):
        monkeypatch.setattr(imgproxy.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", (ip, 443)) for ip in ips])

    answers("2606:4700::1", "2606:4700::2", "1.1.1.1", "1.0.0.1", "8.8.8.8")
    assert imgproxy.resolve_all_public("x.example", 443) == ["2606:4700::1", "1.1.1.1", "2606:4700::2", "1.0.0.1", "8.8.8.8"]
    assert imgproxy.resolve_public("x.example", 443) == "2606:4700::1"
    answers("1.1.1.1", "10.0.0.1")
    with pytest.raises(imgproxy.ProxyError, match="non-public"):
        imgproxy.resolve_all_public("x.example", 443)


def test_the_endpoint_tries_again_and_logs_only_the_host(rf, monkeypatch, caplog):
    from mail.api import views

    tries = []

    def fetch(url, **kw):
        tries.append(kw.get("tries"))
        raise imgproxy.ProxyError("upstream status 503", 503)

    monkeypatch.setattr(imgproxy, "fetch", fetch)
    url = "https://img.example/open/reader-token.png"
    r = views.image_proxy(rf.get("/api/mail/img", {"u": url, "s": imgproxy.sign(url)}))
    assert r.status_code == 502 and "immutable" not in r.get("Cache-Control", "")
    assert tries == [3]
    assert "img.example" in caplog.text and "503" in caplog.text and "reader-token" not in caplog.text

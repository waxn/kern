"""The CI Docker guard lets through only what the CI runner needs, and only for its own containers."""
import json
import os
import random
import socket
import socketserver
import subprocess
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from urllib.parse import parse_qsl, quote, urlsplit

from django.test import SimpleTestCase

from notes import ci_runner
from notes import dockerguard as dg

CID = "a" * 64
OTHER = "b" * 64
EID = "c" * 64


class Plans(SimpleTestCase):
    def test_runner_calls_are_allowed(self):
        for method, target in [
            ("GET", "/_ping"), ("GET", "/images/alpine:3/json"), ("POST", "/images/create?fromImage=alpine%3A3"),
            ("POST", "/containers/create?name=kern-ci-1-abcd1234"), ("POST", f"/containers/{CID}/start"),
            ("POST", f"/containers/{CID}/kill"), ("PUT", f"/containers/{CID}/archive?path=/"),
            ("GET", f"/containers/{CID}/archive?path=/workspace"), ("POST", f"/containers/{CID}/exec"),
            ("POST", f"/exec/{EID}/start"), ("GET", f"/exec/{EID}/json"),
            ("DELETE", f"/containers/{CID}?force=true&v=true"), ("GET", "/containers/json?all=1"),
        ]:
            dg.plan(method, target)

    def test_everything_else_is_refused(self):
        for method, target in [
            ("GET", "/containers/json?all=1&filters=%7B%7D&size=1"), ("POST", "/containers/create?name=evil"),
            ("POST", "/volumes/create"), ("POST", "/build"), ("GET", "/info"), ("GET", f"/containers/{CID}/json"),
            ("PUT", f"/containers/{CID}/archive?path=/etc"), ("GET", f"/containers/{CID}/archive?path=/"),
            ("POST", f"/containers/{CID}/update"), ("POST", "/exec/zz/start"), ("POST", "/networks/create?x=1"),
            ("POST", f"/networks/{CID}/connect"), ("DELETE", "/networks/bridge"), ("GET", "/networks/kern-ci-x"),
            ("GET", f"/containers/{CID}/logs"), ("POST", "/images/load"), ("DELETE", "/images/alpine"),
        ]:
            with self.assertRaises(dg.Denied, msg=f"{method} {target}"):
                dg.plan(method, target)

    def test_listing_is_forced_to_ci_containers(self):
        p = dg.plan("GET", "/containers/json?all=1&filters=%7B%22label%22%3A%5B%22other%22%5D%7D")
        self.assertIn("kern.ci%3D1", p.target.replace("%3D", "%3D"))
        self.assertNotIn("other", p.target)


class CreateBody(SimpleTestCase):
    def ok(self, **extra):
        spec = {"Image": "alpine", "Entrypoint": ["sh"], "Cmd": [], "WorkingDir": "/workspace",
                "Labels": {"kern.ci": "1"}, "Env": ["CI=1"], "HostConfig": {}, **extra}
        return json.loads(dg.clean_create(json.dumps(spec).encode()))

    def test_plain_spec_is_kept_and_limited(self):
        out = self.ok()
        self.assertEqual(out["Labels"]["kern.ci"], "1")
        self.assertIs(out["HostConfig"]["Privileged"], False)
        self.assertEqual(out["HostConfig"]["PidsLimit"], dg.PIDS_LIMIT)

    def test_label_is_forced(self):
        self.assertEqual(self.ok(Labels={})["Labels"]["kern.ci"], "1")

    def test_dangerous_options_are_refused(self):
        for bad in [
            {"HostConfig": {"Privileged": True}}, {"HostConfig": {"Binds": ["/:/host"]}}, {"HostConfig": {"Mounts": []}},
            {"HostConfig": {"NetworkMode": "host"}}, {"HostConfig": {"NetworkMode": "container:abc"}},
            {"HostConfig": {"PidMode": "host"}}, {"HostConfig": {"CapAdd": ["SYS_ADMIN"]}}, {"HostConfig": {"Devices": []}},
            {"HostConfig": {"VolumesFrom": ["kern-backend-1"]}}, {"Volumes": {"/x": {}}}, {"User": "root"},
        ]:
            with self.assertRaises(dg.Denied, msg=str(bad)):
                self.ok(**bad)

    def test_services_network_and_health(self):
        out = self.ok(HostConfig={"NetworkMode": "kern-ci-1-ab-net"}, Healthcheck={"Test": ["CMD-SHELL", "true"], "Interval": 5, "Retries": 3},
                      NetworkingConfig={"EndpointsConfig": {"kern-ci-1-ab-net": {"Aliases": ["db"]}}})
        self.assertEqual(out["NetworkingConfig"]["EndpointsConfig"]["kern-ci-1-ab-net"]["Aliases"], ["db"])
        for bad in [
            {"NetworkingConfig": {"EndpointsConfig": {"bridge": {"Aliases": ["db"]}}}, "HostConfig": {"NetworkMode": "bridge"}},
            {"NetworkingConfig": {"EndpointsConfig": {"kern-ci-a": {}}}, "HostConfig": {"NetworkMode": "kern-ci-b"}},
            {"NetworkingConfig": {"EndpointsConfig": {"kern-ci-a": {"IPAddress": "1.2.3.4"}}}, "HostConfig": {"NetworkMode": "kern-ci-a"}},
            {"NetworkingConfig": {"EndpointsConfig": {"kern-ci-a": {}, "kern-ci-b": {}}}, "HostConfig": {"NetworkMode": "kern-ci-a"}},
            {"NetworkingConfig": {"EndpointsConfig": {"kern-ci-a": {"Aliases": ["bad name"]}}}, "HostConfig": {"NetworkMode": "kern-ci-a"}},
            {"Healthcheck": {"Test": ["CMD", "x"], "Interval": "5s"}}, {"Healthcheck": {"Test": "x", "Privileged": True}},
        ]:
            with self.assertRaises(dg.Denied, msg=str(bad)):
                self.ok(**bad)

    def test_network_spec(self):
        dg.plan("POST", "/networks/create")
        self.assertEqual(dg.plan("DELETE", "/networks/kern-ci-1-ab-net").net, "kern-ci-1-ab-net")
        self.assertIn("kern.ci%3D1", dg.plan("GET", "/networks?filters=%7B%7D").target)
        out = json.loads(dg.clean_network(json.dumps({"Name": "kern-ci-1-net", "Driver": "bridge", "Labels": {}}).encode()))
        self.assertEqual(out, {"Name": "kern-ci-1-net", "Driver": "bridge", "Labels": {"kern.ci": "1"}})
        for bad in [{"Name": "evil"}, {"Name": "kern-ci-x", "Driver": "host"}, {"Name": "kern-ci-x", "Driver": "macvlan"},
                    {"Name": "kern-ci-x", "Options": {"com.docker.network.bridge.name": "eth0"}},
                    {"Name": "kern-ci-x", "IPAM": {}}, {"Name": "kern-ci-x", "Internal": False}]:
            with self.assertRaises(dg.Denied, msg=str(bad)):
                dg.clean_network(json.dumps(bad).encode())

    def test_exec_spec(self):
        dg.clean_exec(json.dumps({"AttachStdout": True, "Cmd": ["sh"], "Env": ["A=b"], "WorkingDir": "/workspace"}).encode())
        with self.assertRaises(dg.Denied):
            dg.clean_exec(json.dumps({"Cmd": ["sh"], "Privileged": True}).encode())


class FakeDocker(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, path):
        self.seen = []
        outer = self

        self.raw = []  # every byte of every connection

        class H(socketserver.BaseRequestHandler):
            def handle(self):
                data = b""
                while b"\r\n\r\n" not in data:
                    chunk = self.request.recv(4096)
                    if not chunk:
                        return
                    data += chunk
                line = data.split(b"\r\n", 1)[0].decode()
                outer.seen.append(line)
                method, target, _ = line.split(" ")
                head, _, got = data.partition(b"\r\n\r\n")
                want = 0
                for h in head.split(b"\r\n"):
                    if h.lower().startswith(b"content-length:"):
                        want = int(h.split(b":")[1])
                while len(got) < want:
                    chunk = self.request.recv(65536)
                    if not chunk:
                        break
                    got += chunk
                outer.raw.append(head + b"\r\n\r\n" + got)
                if target.endswith(f"/exec/{EID}/start"):
                    frame = b"\x01\0\0\0" + (6).to_bytes(4, "big") + b"hello\n"
                    self.request.sendall(b"HTTP/1.1 101 UPGRADED\r\nConnection: Upgrade\r\nUpgrade: tcp\r\n\r\n" + frame)
                    # Like a real step: stay open a while, and note anything more that arrives.
                    self.request.settimeout(0.6)
                    try:
                        while chunk := self.request.recv(65536):
                            outer.raw.append(chunk)
                    except OSError:
                        pass
                    return
                if method == "PUT":
                    body = str(len(got)).encode()
                elif target.endswith(f"/exec/{EID}/json"):
                    body = json.dumps({"ContainerID": CID, "Running": False, "ExitCode": 0}).encode()
                elif target.endswith(f"/containers/{CID}/json"):
                    body = json.dumps({"Config": {"Labels": {"kern.ci": "1"}}}).encode()
                elif target.endswith(f"/containers/{OTHER}/json"):
                    body = json.dumps({"Config": {"Labels": {}}}).encode()
                elif target.endswith("/_ping"):
                    body = b"OK"
                else:
                    body = b"{}"
                self.request.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % len(body) + body)

        super().__init__(path, H)


class EndToEnd(SimpleTestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="kern-guard-")
        self.up_path, self.listen = os.path.join(self.d, "up.sock"), os.path.join(self.d, "guard.sock")
        self.up = FakeDocker(self.up_path)
        threading.Thread(target=self.up.serve_forever, daemon=True).start()
        threading.Thread(target=dg.serve, args=(self.listen, self.up_path), daemon=True).start()
        for _ in range(100):
            if os.path.exists(self.listen):
                break
            threading.Event().wait(0.05)

    def tearDown(self):
        self.up.shutdown()
        self.up.server_close()

    def call(self, method, target, body=b""):
        return self.send(f"{method} {target} HTTP/1.1\r\nHost: docker\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body)

    def send(self, data, later=b""):
        s = socket.socket(socket.AF_UNIX)
        s.connect(self.listen)
        s.sendall(data)
        if later:
            time.sleep(0.2)
            try:
                s.sendall(later)
            except OSError:
                pass
        out = b""
        while chunk := s.recv(65536):
            out += chunk
        s.close()
        return out

    def test_ci_container_calls_pass_through(self):
        self.assertIn(b" 200 ", self.call("GET", "/_ping").split(b"\r\n")[0])
        r = self.call("POST", f"/containers/{CID}/start")
        self.assertIn(b" 200 ", r.split(b"\r\n")[0])
        self.assertIn(f"POST /containers/{CID}/start HTTP/1.1", self.up.seen)

    def test_other_containers_are_refused(self):
        r = self.call("DELETE", f"/containers/{OTHER}?force=true")
        self.assertIn(b" 403 ", r.split(b"\r\n")[0])
        self.assertFalse(any(x.startswith("DELETE") for x in self.up.seen))

    def test_privileged_create_never_reaches_docker(self):
        body = json.dumps({"Image": "alpine", "HostConfig": {"Privileged": True}}).encode()
        r = self.call("POST", "/containers/create?name=kern-ci-x", body)
        self.assertIn(b" 403 ", r.split(b"\r\n")[0])
        self.assertFalse(any("create" in x for x in self.up.seen))

    def test_safe_create_is_forwarded(self):
        body = json.dumps({"Image": "alpine", "HostConfig": {"Memory": 1000000}}).encode()
        r = self.call("POST", "/containers/create?name=kern-ci-x", body)
        self.assertIn(b" 200 ", r.split(b"\r\n")[0])

    EVIL = json.dumps({"Image": "alpine", "HostConfig": {"Privileged": True, "Binds": ["/:/host"]}}).encode()

    def smuggled(self, nl):
        return (b"POST /containers/create HTTP/1.1" + nl + b"Host: d" + nl
                + b"Content-Length: %d" % len(self.EVIL) + nl + nl + self.EVIL)

    def assert_nothing_smuggled(self):
        time.sleep(0.8)
        sent = b"".join(self.up.raw)
        self.assertNotIn(b"/:/host", sent)
        self.assertNotIn(b"containers/create", sent)

    def test_bare_newline_in_a_header_cannot_smuggle_a_request(self):
        r = self.send(b"GET /_ping HTTP/1.1\r\nX-A: a\n\n" + self.smuggled(b"\n") + b"\r\n\r\n")
        self.assertIn(b" 400 ", r.split(b"\r\n")[0])
        self.assert_nothing_smuggled()

    def test_nothing_after_an_exec_start_reaches_docker(self):
        body = b'{"Detach": false, "Tty": false}'
        head = b"POST /exec/%s/start HTTP/1.1\r\nContent-Length: %d\r\n\r\n" % (EID.encode(), len(body))
        for first, later in [(head + body + self.smuggled(b"\r\n"), b""), (head + body, self.smuggled(b"\r\n"))]:
            self.assertIn(b"hello", self.send(first, later))
        self.assert_nothing_smuggled()

    def test_detached_exec_start_is_refused(self):
        r = self.call("POST", f"/exec/{EID}/start", b'{"Detach": true}')
        self.assertIn(b" 403 ", r.split(b"\r\n")[0])
        self.assertFalse(any(x.startswith("POST") for x in self.up.seen))

    def test_bodies_on_other_calls_are_refused(self):
        r = self.call("POST", f"/containers/{CID}/start", b'{"Privileged": true}')
        self.assertIn(b" 400 ", r.split(b"\r\n")[0])
        self.assertFalse(any(x.startswith("POST") for x in self.up.seen))

    def test_repeated_query_options_are_refused(self):
        r = self.call("PUT", f"/containers/{CID}/archive?path=/etc&path=/")
        self.assertIn(b" 403 ", r.split(b"\r\n")[0])

    def test_deeply_nested_bodies_do_not_take_the_guard_down(self):
        calls = [("/containers/create?name=kern-ci-x", b'{"Image":"a","Cmd":'), (f"/containers/{CID}/exec", b'{"Tty":'),
                 ("/networks/create", b'{"Labels":'), (f"/exec/{EID}/start", b'{"Tty":')]
        for depth in (100, 126, 127, 128, 5000, 100_000):
            for target, start in calls:
                for opening, closing in ((b"[", b"]"), (b'{"a":', b"}")):
                    body = start + opening * depth + b"1" + closing * depth + b"}"
                    if len(body) <= dg.MAX_JSON:
                        self.call("POST", target, body)
        self.assertIn(b" 200 ", self.call("GET", "/_ping").split(b"\r\n")[0])

    def test_the_ci_runners_own_client(self):
        api = ci_runner.DockerAPI(self.listen)
        api.ping()
        api.call("POST", f"/containers/{CID}/start")
        blob = os.urandom(5 * 1024 * 1024)
        with tempfile.TemporaryFile() as f:
            f.write(blob)
            f.seek(0)
            _, data = api.call("PUT", f"/containers/{CID}/archive?path=/", body=f,
                               headers={"Content-Type": "application/x-tar", "Content-Length": str(len(blob))})
        self.assertEqual(data, str(len(blob)).encode())
        self.assertTrue(self.up.raw[-1].endswith(blob))
        out = []
        self.assertIsNone(api.exec_stream(EID, out.append, timeout=10, cancelled=lambda: False))
        self.assertEqual(out, [b"hello\n"])
        self.assertEqual(api.json("GET", f"/exec/{EID}/json")["ExitCode"], 0)
        api.json("GET", "/containers/json?all=1&filters=" + quote(json.dumps({"id": [CID]})))


# ------------------------------------------------------------------ the Rust guard (dockerguard-rs/)
#
#   cd backend/dockerguard-rs && cargo build --release --locked --bins --examples
#   KERN_GUARD_BIN=$PWD/target/release/kern-docker-guard KERN_GUARD_JUDGE=$PWD/target/release/examples/judge \
#       python manage.py test notes.test_dockerguard

RUST_BIN = os.environ.get("KERN_GUARD_BIN")
RUST_JUDGE = os.environ.get("KERN_GUARD_JUDGE")


class Judge:
    """The Rust policy behind the Python guard's function names, so the same tests run against it."""

    Denied, PIDS_LIMIT, MAX_JSON = dg.Denied, dg.PIDS_LIMIT, dg.MAX_JSON

    def __init__(self):
        self.p = subprocess.Popen([RUST_JUDGE], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.servers = []

    def ask(self, **case):
        self.p.stdin.write(json.dumps(case) + "\n")
        self.p.stdin.flush()
        out = json.loads(self.p.stdout.readline())
        if "denied" in out:
            raise dg.Denied("refused", out["denied"])
        return out

    def plan(self, method, target):
        return SimpleNamespace(**self.ask(op="plan", method=method, target=target))

    def clean_create(self, raw):
        return self.ask(op="create", body=raw.decode())["body"].encode()

    def clean_network(self, raw):
        return self.ask(op="network", body=raw.decode())["body"].encode()

    def clean_exec(self, raw):
        return self.ask(op="exec", body=raw.decode())["body"].encode()

    def clean_exec_start(self, raw):
        return self.ask(op="exec_start", body=raw.decode())["body"].encode()

    def serve(self, listen, upstream):
        env = {**os.environ, "KERN_DOCKER_GUARD_SOCKET": listen, "KERN_DOCKER_UPSTREAM": upstream}
        self.servers.append(subprocess.Popen([RUST_BIN], env=env, stderr=subprocess.DEVNULL))

    def close(self):
        for p in self.servers:
            p.kill()
            p.wait()
        self.p.stdin.close()
        self.p.wait()
        self.p.stdout.close()


class AgainstRust:
    def setUp(self):
        global dg
        python, rust = dg, Judge()

        def restore():
            global dg
            dg = python
            rust.close()

        self.addCleanup(restore)
        dg = rust
        super().setUp()


rust_only = unittest.skipUnless(RUST_BIN and RUST_JUDGE, "the Rust guard is not built (KERN_GUARD_BIN, KERN_GUARD_JUDGE)")


@rust_only
class RustPlans(AgainstRust, Plans):
    pass


@rust_only
class RustCreateBody(AgainstRust, CreateBody):
    pass


@rust_only
class RustEndToEnd(AgainstRust, EndToEnd):
    def test_health_check(self):
        env = {**os.environ, "KERN_DOCKER_GUARD_SOCKET": self.listen}
        self.assertEqual(subprocess.run([RUST_BIN, "--health"], env=env).returncode, 0)
        self.assertEqual(os.stat(self.listen).st_mode & 0o777, 0o660)
        env["KERN_DOCKER_GUARD_SOCKET"] = self.listen + ".none"
        self.assertEqual(subprocess.run([RUST_BIN, "--health"], env=env).returncode, 1)


@rust_only
class RustNeverAllowsMore(SimpleTestCase):
    """Random requests and bodies: whatever Rust lets through, Python lets through, and they send the same."""

    def setUp(self):
        self.rust = Judge()
        self.addCleanup(self.rust.close)

    @staticmethod
    def verdict(fn, *args):
        try:
            return fn(*args)
        except dg.Denied:
            return None

    @staticmethod
    def meaning(target):
        u = urlsplit(target)
        return u.path, [(k, json.loads(v) if k == "filters" and v else v) for k, v in parse_qsl(u.query, keep_blank_values=True)]

    def test_requests(self):
        r = random.Random(1)
        pieces = ["/", "/", "/", "v1.45", "v1.", "containers", "images", "exec", "networks", "json", "create", "start",
                  "kill", "stop", "archive", "_ping", CID, EID, "a" * 11, "A" * 12, "kern-ci-1", "kern-ci-", "..", ".",
                  "%2e%2e", "%2F", "alpine:3", "?", "&", "=", "name", "path", "all", "filters", "force", "v", "signal",
                  "t", "fromImage", "tag", "platform", "/workspace", "kern-ci-x", "%7B%7D", "%7B", "[]", "+", "%", "#", ";", "//"]
        base = ["/_ping", "/images/alpine:3/json", "/images/create?fromImage=alpine", "/containers/create?name=kern-ci-1",
                "/containers/json?all=1", f"/containers/{CID}/archive?path=/", f"/containers/{CID}/archive?path=/workspace",
                f"/containers/{CID}", f"/containers/{CID}/stop?t=1", f"/exec/{EID}/start", f"/exec/{EID}/json",
                "/networks/create", "/networks?filters=%7B%22a%22%3A%5B%22b%22%5D%7D", "/networks/kern-ci-x", f"/containers/{CID}/exec"]
        allowed = 0
        for i in range(60_000):
            t = r.choice(base)
            if i % 3 == 0:
                t = "/" + "".join(r.choice(pieces) for _ in range(r.randint(1, 8)))
            else:
                for _ in range(r.randint(0, 3)):
                    at = r.randint(0, len(t))
                    t = t[:at] + r.choice(pieces) + t[at + r.choice((0, 0, 1, 3)):]
                if r.random() < 0.2:
                    t = "/v1.45" + t
            m = r.choice(["GET", "POST", "PUT", "DELETE", "HEAD", "PATCH", "get"])
            got = self.verdict(self.rust.plan, m, t)
            if got is None:
                continue
            allowed += 1
            ref = self.verdict(dg.plan, m, t)
            self.assertIsNotNone(ref, f"only Rust allows {m} {t!r}")
            self.assertEqual((got.kind, got.cid, got.eid, got.net), (ref.kind, ref.cid, ref.eid, ref.net), t)
            self.assertEqual(self.meaning(got.target), self.meaning(ref.target), f"{m} {t!r}")
        self.assertGreater(allowed, 1000)

    def test_bodies(self):
        r = random.Random(2)
        keys = ["Image", "Entrypoint", "Cmd", "WorkingDir", "Labels", "Env", "HostConfig", "Healthcheck", "NetworkingConfig",
                "Memory", "NetworkMode", "Privileged", "privileged", "Binds", "Test", "Interval", "Retries", "EndpointsConfig",
                "Aliases", "Name", "Driver", "AttachStdout", "Tty", "Detach", "User", "kern.ci", "kern-ci-a", "kern-ci-a\n"]
        leaves = [None, True, False, 0, 1, -1, 1.5, 2**64, "", "x", "alpine", "-x", "host", "bridge", "container:a",
                  "kern-ci-a", "kern-ci-a\n", "db", [], ["sh"], [1], {}]

        def value(key, depth):
            if r.random() < 0.55:
                shapes = {
                    "Image": "alpine", "Cmd": ["sh"], "Env": ["A=b"], "Entrypoint": ["sh"], "WorkingDir": "/w",
                    "Labels": {"a": "b"}, "Memory": 100, "NetworkMode": "kern-ci-a", "Name": "kern-ci-a", "Driver": "bridge",
                    "HostConfig": {"NetworkMode": "kern-ci-a"}, "Detach": False, "Tty": False, "Aliases": ["db"],
                    "Healthcheck": {"Test": ["CMD"], "Interval": 5}, "NetworkingConfig": {"EndpointsConfig": {"kern-ci-a": {}}},
                }
                if key in shapes:
                    return shapes[key]
            if depth < 3 and r.random() < 0.4:
                return {k: value(k, depth + 1) for k in r.sample(keys, r.randint(0, 3))}
            return r.choice(leaves)

        allowed = 0
        for i in range(60_000):
            op = r.choice(["create", "network", "exec", "exec_start"])
            first = {"create": ["Image"], "network": ["Name"], "exec": ["Cmd"], "exec_start": []}[op]
            own = {"create": keys[:9], "network": ["Name", "Driver", "Labels"], "exec": ["Cmd", "Env", "Tty", "User", "AttachStdout"],
                   "exec_start": ["Detach", "Tty"]}[op]
            picked = first + r.sample(own, r.randint(0, min(4, len(own)))) + (r.sample(keys, 1) if r.random() < 0.15 else [])
            raw = json.dumps({k: value(k, 0) for k in picked})
            name = {"create": "clean_create", "network": "clean_network", "exec": "clean_exec", "exec_start": "clean_exec_start"}[op]
            got = self.verdict(getattr(self.rust, name), raw.encode())
            if got is None:
                continue
            allowed += 1
            ref = self.verdict(getattr(dg, name), raw.encode())
            self.assertIsNotNone(ref, f"only Rust allows {op} {raw}")
            self.assertEqual(json.loads(got), json.loads(ref), raw)
        self.assertGreater(allowed, 1000)

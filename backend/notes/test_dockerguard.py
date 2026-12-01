"""The CI Docker guard lets through only what the CI runner needs, and only for its own containers."""
import json
import os
import socket
import socketserver
import tempfile
import threading

from django.test import SimpleTestCase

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
            ("POST", f"/containers/{CID}/update"), ("POST", "/exec/zz/start"), ("POST", "/networks/create"),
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

    def test_exec_spec(self):
        dg.clean_exec(json.dumps({"AttachStdout": True, "Cmd": ["sh"], "Env": ["A=b"], "WorkingDir": "/workspace"}).encode())
        with self.assertRaises(dg.Denied):
            dg.clean_exec(json.dumps({"Cmd": ["sh"], "Privileged": True}).encode())


class FakeDocker(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, path):
        self.seen = []
        outer = self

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
                if target.endswith(f"/containers/{CID}/json"):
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
        s = socket.socket(socket.AF_UNIX)
        s.connect(self.listen)
        s.sendall(f"{method} {target} HTTP/1.1\r\nHost: docker\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body)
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

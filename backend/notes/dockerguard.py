"""A narrow door to the Docker socket for the CI worker (``python -m notes.dockerguard``).

SECURITY: whoever can talk to /var/run/docker.sock is root on the host (start a privileged container,
mount ``/``...). The CI worker handles job output and artifacts from code you did not write, so it must
not hold that socket. Only this small service does: it listens on its own unix socket, which is the one
the worker is given, and passes on only the handful of calls the CI runner makes (notes/ci_runner.py):

* containers can only be created from a plain spec (image, command, env, labels, memory, network mode),
  with no privileged mode, mounts, devices, added capabilities, host namespaces or ``--volumes-from``;
  every container it creates carries the ``kern.ci`` label;
* start, kill, stop, delete, exec and archive calls only work on containers that carry that label, so
  neither Kern's own containers nor anything else on the host can be touched;
* image pulls and inspects, ping and the listing of labelled containers are the only other calls.

The docker-guard service runs the Rust version of this (dockerguard-rs/); this one is the reference it is
tested against and the fallback. Keep the two in step.

Standard library only, so it runs without Django.
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import re
import socket
import socketserver
import sys
import threading
from urllib.parse import parse_qs, quote, urlsplit

LABEL = "kern.ci"
WORKDIR = "/workspace"
MAX_HEAD = 64 * 1024
MAX_JSON = 1024 * 1024
PIDS_LIMIT = 4096  # keeps a fork bomb in a job from taking the host down

log = logging.getLogger("kern.ci.guard")

HEX = r"[0-9a-f]{12,64}"
NAME_RE = re.compile(r"^kern-ci-[A-Za-z0-9_.-]{1,100}$")
VERSION_RE = re.compile(r"^/v[0-9]+\.[0-9]+(?=/)")
CREATE_KEYS = {"Image", "Entrypoint", "Cmd", "WorkingDir", "Labels", "Env", "HostConfig", "Healthcheck",
               "NetworkingConfig"}
HEALTH_KEYS = {"Test", "Interval", "Timeout", "Retries", "StartPeriod"}
NETWORK_KEYS = {"Name", "Driver", "Labels"}
ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,62}$")
HOST_KEYS = {"Memory", "NetworkMode"}
EXEC_KEYS = {"AttachStdout", "AttachStderr", "AttachStdin", "Tty", "WorkingDir", "Env", "Cmd", "User"}
HOP = {"connection", "keep-alive", "proxy-connection", "te", "trailer", "transfer-encoding", "upgrade",
       "proxy-authorization", "proxy-authenticate"}


class Denied(Exception):
    def __init__(self, message: str, status: int = 403):
        super().__init__(message)
        self.status = status


def _strings(value, what: str, limit: int = 100_000) -> list:
    if not isinstance(value, list) or len(value) > limit or not all(isinstance(x, str) for x in value):
        raise Denied(f"{what} must be a list of strings.", 400)
    return value


def clean_create(raw: bytes) -> bytes:
    """Validate a container-create body and return the (re-serialised) body to send on."""
    try:
        spec = json.loads(raw)
    except ValueError:
        raise Denied("The container spec is not JSON.", 400) from None
    if not isinstance(spec, dict):
        raise Denied("The container spec must be an object.", 400)
    extra = set(spec) - CREATE_KEYS
    if extra:
        raise Denied(f"Container option not allowed: {sorted(extra)[0]}")
    if not isinstance(spec.get("Image"), str) or not spec["Image"] or spec["Image"].startswith("-"):
        raise Denied("A container needs an image.", 400)
    for k in ("Entrypoint", "Cmd", "Env"):
        if k in spec:
            _strings(spec[k], k)
    if "WorkingDir" in spec and not isinstance(spec["WorkingDir"], str):
        raise Denied("WorkingDir must be a string.", 400)
    labels = spec.get("Labels") or {}
    if not isinstance(labels, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in labels.items()):
        raise Denied("Labels must map strings to strings.", 400)
    spec["Labels"] = {**labels, LABEL: "1"}
    host = spec.get("HostConfig") or {}
    if not isinstance(host, dict):
        raise Denied("HostConfig must be an object.", 400)
    extra = set(host) - HOST_KEYS
    if extra:
        raise Denied(f"Host option not allowed: {sorted(extra)[0]}")
    if "Memory" in host and (not isinstance(host["Memory"], int) or isinstance(host["Memory"], bool) or host["Memory"] < 0):
        raise Denied("Memory must be a number of bytes.", 400)
    mode = host.get("NetworkMode")
    if mode is not None and (not isinstance(mode, str) or mode.split(":", 1)[0] in ("host", "container", "ns")):
        raise Denied("That network mode is not allowed.")
    hc = spec.get("Healthcheck")
    if hc is not None:
        if not isinstance(hc, dict) or set(hc) - HEALTH_KEYS:
            raise Denied("Healthcheck option not allowed.")
        if "Test" in hc:
            _strings(hc["Test"], "Healthcheck.Test")
        for k in HEALTH_KEYS - {"Test"}:
            if k in hc and (not isinstance(hc[k], int) or isinstance(hc[k], bool) or hc[k] < 0):
                raise Denied(f"Healthcheck.{k} must be a number.", 400)
    nc = spec.get("NetworkingConfig")
    if nc is not None:
        # Only: the job's own kern-ci network (the one in NetworkMode), with aliases for service names.
        eps = nc.get("EndpointsConfig") if isinstance(nc, dict) and set(nc) <= {"EndpointsConfig"} else None
        if not isinstance(eps, dict) or len(eps) != 1:
            raise Denied("NetworkingConfig must name exactly one network.")
        (net, ep), = eps.items()
        if not NAME_RE.match(net) or mode != net:
            raise Denied("Containers may only join their own kern-ci network.")
        if not isinstance(ep, dict) or set(ep) - {"Aliases"}:
            raise Denied("Network option not allowed.")
        aliases = _strings(ep.get("Aliases", []), "Aliases", limit=10)
        if not all(ALIAS_RE.match(a) for a in aliases):
            raise Denied("Invalid network alias.", 400)
    spec["HostConfig"] = {**host, "Privileged": False, "PidsLimit": PIDS_LIMIT}
    return json.dumps(spec).encode()


def clean_network(raw: bytes) -> bytes:
    """A network for one job's services: a bridge named kern-ci-*, labelled, nothing else."""
    try:
        spec = json.loads(raw)
    except ValueError:
        raise Denied("The network spec is not JSON.", 400) from None
    if not isinstance(spec, dict) or set(spec) - NETWORK_KEYS:
        raise Denied("Network option not allowed.")
    if not isinstance(spec.get("Name"), str) or not NAME_RE.match(spec["Name"]):
        raise Denied("Network names must start with kern-ci-.")
    if spec.get("Driver", "bridge") != "bridge":
        raise Denied("Only bridge networks are allowed.")
    labels = spec.get("Labels") or {}
    if not isinstance(labels, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in labels.items()):
        raise Denied("Labels must map strings to strings.", 400)
    return json.dumps({"Name": spec["Name"], "Driver": "bridge", "Labels": {**labels, LABEL: "1"}}).encode()


def clean_exec(raw: bytes) -> bytes:
    try:
        spec = json.loads(raw)
    except ValueError:
        raise Denied("The exec spec is not JSON.", 400) from None
    if not isinstance(spec, dict) or set(spec) - EXEC_KEYS:
        raise Denied("Exec option not allowed.")
    for k in ("Cmd", "Env"):
        if k in spec:
            _strings(spec[k], k)
    return json.dumps(spec).encode()


def clean_exec_start(raw: bytes) -> bytes:
    """Attached starts only: a detached one leaves the connection to Docker open for more requests."""
    try:
        spec = json.loads(raw)
    except ValueError:
        raise Denied("The exec start spec is not JSON.", 400) from None
    if (not isinstance(spec, dict) or set(spec) - {"Detach", "Tty"} or spec.get("Detach", False) is not False
            or not isinstance(spec.get("Tty", False), bool)):
        raise Denied("Only attached exec starts are allowed.")
    return json.dumps(spec).encode()


class Plan:
    """What to do with one request: ``kind`` names the call, ``cid``/``eid`` the container or exec it is about."""

    def __init__(self, kind: str, target: str, cid: str | None = None, eid: str | None = None, net: str | None = None):
        self.kind, self.target, self.cid, self.eid, self.net = kind, target, cid, eid, net


def _query(qs: str, allowed: set[str]) -> dict:
    q = parse_qs(qs, keep_blank_values=True)
    # Once each: Docker reads the first of a repeated option, which would slip past a check of the last.
    if set(q) - allowed or any(len(v) > 1 for v in q.values()):
        raise Denied("That query option is not allowed.")
    return {k: v[-1] for k, v in q.items()}


def plan(method: str, target: str) -> Plan:
    """Decide whether a request is one the CI runner makes; raises Denied if not."""
    if not target.startswith("/") or target.startswith("//"):
        raise Denied("Bad request target.", 400)
    u = urlsplit(target)
    path = VERSION_RE.sub("", u.path)
    m = method.upper()
    if m in ("GET", "HEAD") and path == "/_ping":
        return Plan("ping", target)
    if m == "GET" and (g := re.fullmatch(r"/images/(.+)/json", path)):
        return Plan("image", target)
    if m == "POST" and path == "/images/create":
        q = _query(u.query, {"fromImage", "tag", "platform"})
        if not q.get("fromImage"):
            raise Denied("An image to pull is required.", 400)
        return Plan("pull", target)
    if m == "POST" and path == "/containers/create":
        q = _query(u.query, {"name"})
        if "name" in q and not NAME_RE.match(q["name"]):
            raise Denied("Container names must start with kern-ci-.")
        return Plan("create", target)
    if m == "GET" and path == "/containers/json":
        q = _query(u.query, {"all", "filters"})
        try:
            flt = json.loads(q.get("filters") or "{}")
        except ValueError:
            raise Denied("Bad filters.", 400) from None
        if not isinstance(flt, dict):
            raise Denied("Bad filters.", 400)
        flt["label"] = [LABEL + "=1"]  # only ever list CI containers
        rest = {k: v for k, v in q.items() if k != "filters"}
        qs = "&".join(f"{k}={quote(v)}" for k, v in rest.items())
        return Plan("list", "/containers/json?" + qs + ("&" if qs else "") + "filters=" + quote(json.dumps(flt)))
    if m == "POST" and path == "/networks/create":
        _query(u.query, set())
        return Plan("net_create", target)
    if m == "GET" and path == "/networks":
        q = _query(u.query, {"filters"})
        try:
            flt = json.loads(q.get("filters") or "{}")
        except ValueError:
            raise Denied("Bad filters.", 400) from None
        if not isinstance(flt, dict):
            raise Denied("Bad filters.", 400)
        flt["label"] = [LABEL + "=1"]  # only ever list CI networks
        return Plan("net_list", "/networks?filters=" + quote(json.dumps(flt)))
    if (g := re.fullmatch(rf"/networks/({HEX}|kern-ci-[A-Za-z0-9_.-]{{1,100}})", path)) and m == "DELETE":
        _query(u.query, set())
        return Plan("net_delete", target, net=g.group(1))
    if (g := re.fullmatch(rf"/containers/({HEX})", path)) and m == "DELETE":
        _query(u.query, {"force", "v"})
        return Plan("delete", target, cid=g.group(1))
    if g := re.fullmatch(rf"/containers/({HEX})/(start|kill|stop|exec|archive)", path):
        cid, what = g.groups()
        if what in ("start", "kill", "stop") and m == "POST":
            _query(u.query, {"signal", "t"} if what != "start" else set())
            return Plan(what, target, cid=cid)
        if what == "exec" and m == "POST":
            _query(u.query, set())
            return Plan("exec_create", target, cid=cid)
        if what == "archive" and m in ("PUT", "GET"):
            q = _query(u.query, {"path"})
            if q.get("path") != ("/" if m == "PUT" else WORKDIR):
                raise Denied("That path is not allowed.")
            return Plan("archive_put" if m == "PUT" else "archive_get", target, cid=cid)
    if g := re.fullmatch(rf"/exec/({HEX})/(start|json)", path):
        if (g.group(2) == "start") == (m == "POST") and (g.group(2) == "json") == (m == "GET"):
            return Plan("exec_start" if g.group(2) == "start" else "exec_inspect", target, eid=g.group(1))
    raise Denied(f"{m} {u.path} is not allowed through the CI Docker guard.")


class Upstream:
    def __init__(self, path: str):
        self.path = path
        self._ok: set[str] = set()
        self._lock = threading.Lock()

    def connect(self) -> socket.socket:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(self.path)
        return s

    def get_json(self, path: str):
        class C(http.client.HTTPConnection):
            def connect(c):
                c.sock = self.connect()

        conn = C("docker", timeout=30)
        try:
            conn.request("GET", path)
            r = conn.getresponse()
            data = r.read()
            if r.status != 200:
                raise Denied("No such container.", 404)
            return json.loads(data)
        except (OSError, http.client.HTTPException, ValueError):
            raise Denied("Docker did not answer.", 502) from None
        finally:
            conn.close()

    def is_ci_container(self, cid: str) -> bool:
        """Only containers the CI runner made (they carry the kern.ci label) may be operated on."""
        with self._lock:
            if cid in self._ok:
                return True
        info = self.get_json(f"/containers/{cid}/json")
        labels = ((info or {}).get("Config") or {}).get("Labels") or {}
        if labels.get(LABEL) != "1":
            return False
        with self._lock:
            if len(self._ok) > 5000:
                self._ok.clear()
            self._ok.add(cid)
        return True

    def authorise(self, p: Plan) -> None:
        cid = p.cid
        if p.eid:
            cid = (self.get_json(f"/exec/{p.eid}/json") or {}).get("ContainerID") or ""
            if not re.fullmatch(HEX, cid):
                raise Denied("No such exec.", 404)
        if cid and not self.is_ci_container(cid):
            raise Denied("That container is not a CI container.")
        if p.net:
            labels = (self.get_json(f"/networks/{p.net}") or {}).get("Labels") or {}
            if labels.get(LABEL) != "1":
                raise Denied("That network is not a CI network.")


def _read_head(sock: socket.socket) -> tuple[bytes, bytes]:
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(8192)
        if not chunk:
            raise ConnectionError("closed")
        buf += chunk
        if len(buf) > MAX_HEAD:
            raise Denied("Request head too large.", 431)
    head, _, rest = buf.partition(b"\r\n\r\n")
    return head, rest


def _reply(sock: socket.socket, status: int, message: str) -> None:
    body = json.dumps({"message": message}).encode()
    try:
        sock.sendall(f"HTTP/1.1 {status} Error\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n"
                     "Connection: close\r\n\r\n".encode() + body)
    except OSError:
        pass


def _pump(src: socket.socket, dst: socket.socket) -> None:
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass


def _watch_hangup(client: socket.socket, up: socket.socket) -> None:
    """Throw away anything more the client sends (it must never reach Docker); tell Docker when it hangs up."""
    try:
        while client.recv(4096):
            pass
    except OSError:
        pass
    finally:
        try:
            up.shutdown(socket.SHUT_WR)
        except OSError:
            pass


class Handler(socketserver.BaseRequestHandler):
    upstream: Upstream

    def handle(self):
        client: socket.socket = self.request
        up = None
        try:
            head, rest = _read_head(client)
            lines = head.decode("latin-1").split("\r\n")
            try:
                method, target, _version = lines[0].split(" ", 2)
            except ValueError:
                raise Denied("Bad request.", 400) from None
            headers = []
            for ln in lines[1:]:
                # Docker also ends a line at a bare LF, so one inside a "header" would smuggle in requests.
                if any((c < " " and c != "\t") or c == "\x7f" for c in ln):
                    raise Denied("Bad header.", 400)
                k, sep, v = ln.partition(":")
                if not sep:
                    raise Denied("Bad header.", 400)
                headers.append((k.strip(), v.strip()))
            names = {k.lower() for k, _ in headers}
            if "transfer-encoding" in names:
                raise Denied("Chunked requests are not supported.", 411)
            lens = [v for k, v in headers if k.lower() == "content-length"]
            if len(lens) > 1 or (lens and not lens[0].isdigit()):
                raise Denied("Bad Content-Length.", 400)
            clen = int(lens[0]) if lens else 0
            p = plan(method, target)
            self.upstream.authorise(p)

            body = None
            if p.kind in ("create", "exec_create", "net_create", "exec_start"):
                if clen > MAX_JSON:
                    raise Denied("Body too large.", 413)
                raw = rest[:clen]
                while len(raw) < clen:
                    chunk = client.recv(min(65536, clen - len(raw)))
                    if not chunk:
                        raise ConnectionError("closed")
                    raw += chunk
                clean = {"create": clean_create, "exec_create": clean_exec, "net_create": clean_network,
                         "exec_start": clean_exec_start}
                body = clean[p.kind](raw)
                rest = b""
                clen = len(body)
            elif p.kind != "archive_put" and clen:
                # Older Docker versions take settings from the body of other calls (container start).
                raise Denied("This call takes no body.", 400)

            hijack = p.kind == "exec_start"
            out = [f"{method} {p.target} HTTP/1.1", "Host: docker"]
            for k, v in headers:
                lk = k.lower()
                if lk in HOP or lk in ("host", "content-length"):
                    continue
                out.append(f"{k}: {v}")
            if hijack:
                out += ["Connection: Upgrade", "Upgrade: tcp"]
            else:
                out.append("Connection: close")
            if body is not None or clen:
                out.append(f"Content-Length: {clen}")
            req = ("\r\n".join(out) + "\r\n\r\n").encode("latin-1")

            up = self.upstream.connect()
            up.sendall(req + (body if body is not None else b""))
            if body is None and clen:
                sent = min(len(rest), clen)
                if sent:
                    up.sendall(rest[:sent])
                while sent < clen:
                    chunk = client.recv(min(65536, clen - sent))
                    if not chunk:
                        raise ConnectionError("closed")
                    up.sendall(chunk)
                    sent += len(chunk)
            if hijack:
                # The step's output flows back. The runner sends no input.
                threading.Thread(target=_watch_hangup, args=(client, up), daemon=True).start()
            _pump(up, client)
        except Denied as e:
            log.warning("refused: %s", e)
            _reply(client, e.status, str(e))
        except (ConnectionError, OSError) as e:
            log.info("connection ended: %s", e)
            if up is None:
                _reply(client, 502, "Docker is not reachable.")
        finally:
            if up is not None:
                try:
                    up.close()
                except OSError:
                    pass


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def serve(listen: str, upstream: str) -> None:
    if os.path.exists(listen):
        os.unlink(listen)
    Handler.upstream = Upstream(upstream)
    old = os.umask(0o117)  # rw for the kern user and group only
    try:
        srv = Server(listen, Handler)
    finally:
        os.umask(old)
    log.info("CI Docker guard listening on %s, forwarding to %s", listen, upstream)
    srv.serve_forever()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    listen = os.environ.get("KERN_DOCKER_GUARD_SOCKET", "/run/kern-docker/docker.sock")
    upstream = os.environ.get("KERN_DOCKER_UPSTREAM", "/var/run/docker.sock")
    os.makedirs(os.path.dirname(listen), exist_ok=True)
    serve(listen, upstream)


if __name__ == "__main__":
    sys.exit(main())

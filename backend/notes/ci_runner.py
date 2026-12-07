"""Kern CI: runners that execute one job and know nothing about Django or the database.

``ShellRunner``   runs the steps with bash in a temporary checkout on this machine (development, tests).
``DockerRunner``  talks to the Docker Engine API over its unix socket (standard library only). The
                  worker normally runs in a container itself, so a path of its own filesystem would
                  mean something else for the host's daemon: instead the workspace is copied into a
                  fresh container with ``PUT /containers/{id}/archive``, the steps run as execs, and the
                  artifacts are copied out with ``GET /containers/{id}/archive`` before the container
                  is removed.

Both implement :meth:`Runner.run`, which loops over the steps, enforces the timeouts, honours
cancellation and returns a :class:`JobOutcome`.
"""
from __future__ import annotations

import http.client
import io
import json
import os
import select
import shlex
import shutil
import signal
import socket
import stat
import struct
import subprocess
import tarfile
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import quote

from . import ci_pipeline as pl

WORKDIR = "workspace"
LABEL = "kern.ci"


class RunnerError(Exception):
    """The runner itself failed (not the job's steps)."""


class JobCancelled(RunnerError):
    """The run was cancelled (or the worker is stopping) while the runner was busy outside a step."""


class JobTimedOut(RunnerError):
    """The job's time limit passed while the runner was busy outside a step (e.g. waiting for services)."""


def max_workspace_bytes() -> int:
    """Upper limit for the job's /workspace when it is copied out of the container (artifacts, image
    builds): ``KERN_CI_MAX_WORKSPACE_MB``, 4096 by default."""
    try:
        mb = float(os.environ.get("KERN_CI_MAX_WORKSPACE_MB", 4096))
    except ValueError:
        mb = 4096.0
    return int((mb if mb > 0 else 4096) * 1024 * 1024)


COPY_GRACE = 120  # seconds a copy out of the container may take even when the job's time is nearly up


@dataclass
class StepSpec:
    name: str
    script: str
    timeout: float | None = None  # seconds; None = the job's
    env: dict = field(default_factory=dict)
    # An image build instead of a script: concrete kaniko arguments from ci_image.resolve.
    build: dict | None = None


@dataclass
class JobSpec:
    name: str
    image: str
    env: dict  # everything the steps see: pipeline env, secrets and KERN_* variables
    steps: list[StepSpec]
    timeout: float  # seconds for the whole job
    artifacts: list[str] = field(default_factory=list)
    labels: dict = field(default_factory=dict)  # attached to docker containers
    # Containers started next to the job, reachable by name: [{name, image, env, health: {cmd, interval,
    # timeout, retries, start_period} | None}] (GitHub workflows' services).
    services: list = field(default_factory=list)


@dataclass
class JobOutcome:
    status: str  # success | failed | cancelled | error
    exit_code: int | None = None
    note: str = ""
    artifacts: list[str] = field(default_factory=list)  # paths relative to the job's artifact folder


@dataclass
class ExecResult:
    code: int | None
    reason: str | None = None  # None | "timeout" | "cancelled"


def fmt_duration(s: float) -> str:
    if s >= 120:
        return f"{s / 60:g} min"
    return f"{s:.0f} s" if s >= 10 else f"{s:.1f} s"


# ------------------------------------------------------------------- logs


class LogWriter:
    """Appends job output to a file, replacing secret values with ``***``. A secret split across two
    writes is still caught: the last few bytes are held back until more output (or close) arrives."""

    def __init__(self, path: Path, secrets=(), max_bytes: int | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(self.path, "ab", buffering=0)
        self.lock = threading.Lock()
        self.values: list[bytes] = []
        self.hold = 0
        self.set_secrets(secrets)
        self.buf = b""
        self.max = max_bytes if max_bytes is not None else int(float(os.environ.get("KERN_CI_MAX_LOG_MB", 20)) * 1024 * 1024)
        self.written = 0
        self.truncated = False
        self.at_nl = True

    def set_secrets(self, secrets):
        values = set()
        for s in secrets:
            if not s:
                continue
            values.add(s)
            if "\n" in s:  # multi-line secrets (keys): each line on its own
                values.update(x.strip() for x in s.splitlines() if len(x.strip()) >= 4)
        with self.lock:
            self.values = sorted((v.encode() for v in values if len(v) >= 3), key=len, reverse=True)
            self.hold = max((len(v) for v in self.values), default=1) - 1

    def _mask(self, b: bytes) -> bytes:
        for v in self.values:
            b = b.replace(v, b"***")
        return b

    def mask_text(self, text: str) -> str:
        """``text`` with the secret values replaced by ``***`` (job notes, error messages); a secret cut
        off at the end of the text (a truncated message) is masked as well."""
        with self.lock:
            values = list(self.values)
        b = text.encode()
        for v in values:
            b = b.replace(v, b"***")
        for v in values:
            for k in range(len(v) - 1, 2, -1):
                if b.endswith(v[:k]):
                    b = b[:-k] + b"***"
                    break
        return b.decode(errors="replace")

    def _emit(self, b: bytes):
        if self.truncated or not b:
            return
        if self.written + len(b) > self.max:
            b = b[: max(0, self.max - self.written)] + b"\n[kern-ci] log limit reached, the rest is dropped\n"
            self.truncated = True
        self.written += len(b)
        self.at_nl = b.endswith(b"\n")
        self.f.write(b)

    def write(self, data: bytes):
        with self.lock:
            if not self.values:
                return self._emit(data)
            masked = self._mask(self.buf + data)
            nl = masked.rfind(b"\n") + 1
            cut = max(nl, len(masked) - self.hold)
            self._emit(masked[:cut])
            self.buf = masked[cut:]

    def line(self, text: str):
        """A message from Kern itself (always starts on a fresh line)."""
        with self.lock:
            if self.buf:
                self._emit(self._mask(self.buf))
                self.buf = b""
        self.write(("" if self.at_nl else "\n").encode() + text.encode() + b"\n")

    def close(self):
        with self.lock:
            if self.buf:
                self._emit(self._mask(self.buf))
                self.buf = b""
            self.f.close()


# -------------------------------------------------------------- artifacts


class ArtifactSink:
    """Collects files whose workspace-relative path matches the globs into ``dest``."""

    def __init__(self, dest: Path, patterns: list[str], max_bytes: int | None = None):
        self.dest = Path(dest)
        self.patterns = [(p, pl.glob_regex(p.strip().strip("/").removeprefix("./"))) for p in patterns]
        self.hit = {p: 0 for p, _ in self.patterns}
        self.max = max_bytes if max_bytes is not None else int(float(os.environ.get("KERN_CI_MAX_ARTIFACT_MB", 500)) * 1024 * 1024)
        self.total = 0
        self.files: list[str] = []

    def wants(self, rel: str) -> bool:
        found = False
        for p, rx in self.patterns:
            if pl.matches_path(rx, rel):
                self.hit[p] += 1
                found = True
        return found

    def _too_large(self) -> RunnerError:
        return RunnerError(f"Artifacts are larger than {self.max // (1024 * 1024)} MB (KERN_CI_MAX_ARTIFACT_MB).")

    def add(self, rel: str, src, size: int | None = None):
        """Copy one file in. ``src`` is a path or a binary file object; ``size`` (when known, e.g. from a
        tar header) lets a file that cannot fit be refused before any byte is copied. The limit is
        enforced while copying: the copy stops at the first byte over it, and a file that was not
        copied completely is removed."""
        parts = [x for x in rel.split("/") if x]
        if not parts or any(x in (".", "..") for x in parts):
            return
        rel = "/".join(parts)
        left = self.max - self.total
        if left < 0 or (size is not None and size > left):
            raise self._too_large()
        target = self.dest.joinpath(*parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        f = open(src, "rb") if isinstance(src, (str, Path)) else src
        done = False
        try:
            with open(target, "wb") as out:
                while chunk := f.read(min(1 << 20, left + 1)):
                    left -= len(chunk)
                    if left < 0:
                        raise self._too_large()
                    out.write(chunk)
            done = True
        finally:
            if f is not src:
                f.close()
            if not done:
                target.unlink(missing_ok=True)
        self.total = self.max - left
        self.files.append(rel)

    def report(self, log: LogWriter):
        for p, n in self.hit.items():
            if not n:
                log.line(f"[kern-ci] artifact pattern {p!r} matched no files")
        if self.files:
            log.line(f"[kern-ci] collected {len(self.files)} artifact file(s)")


# ----------------------------------------------------------------- runner


class Runner:
    name = "base"
    # Set by run() for the parts of a job outside its steps (service waits, copying files out).
    deadline: float | None = None
    is_cancelled: Callable[[], bool] = staticmethod(lambda: False)

    def check_stop(self, what: str):
        """Raise JobCancelled / JobTimedOut when the job must not go on with ``what``."""
        if self.is_cancelled():
            raise JobCancelled("cancelled")
        if self.deadline is not None and time.monotonic() > self.deadline:
            raise JobTimedOut(f"the job ran out of time {what}")

    # -- to implement
    def setup(self, job: JobSpec, checkout: Path, log: LogWriter): ...
    def exec(self, job: JobSpec, step: StepSpec, env: dict, timeout: float, log: LogWriter,
             cancelled: Callable[[], bool]) -> ExecResult: ...
    def collect(self, job: JobSpec, sink: ArtifactSink): ...
    def teardown(self): ...

    def build(self, job: JobSpec, step: StepSpec, timeout: float, log: LogWriter,
              cancelled: Callable[[], bool]) -> ExecResult:
        raise RunnerError("image builds need the Docker runner (KERN_CI_RUNNER=docker).")

    # -- shared
    def run(self, job: JobSpec, checkout: Path, log: LogWriter, cancelled: Callable[[], bool],
            artifacts_dir: Path) -> JobOutcome:
        started = time.monotonic()
        deadline = started + job.timeout
        self.deadline, self.is_cancelled = deadline, cancelled
        total = len(job.steps)
        try:
            self.setup(job, checkout, log)
            for i, step in enumerate(job.steps, 1):
                if cancelled():
                    return JobOutcome("cancelled", note="cancelled")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    log.line(f"[kern-ci] job timed out after {fmt_duration(job.timeout)}")
                    return JobOutcome("failed", note=f"timed out after {fmt_duration(job.timeout)}")
                limit = min(step.timeout or job.timeout, remaining)
                log.line(f"##[step {i}/{total}] {step.name}")
                if step.build is not None:
                    res = self.build(job, step, limit, log, cancelled)
                else:
                    res = self.exec(job, step, job.env | step.env, limit, log, cancelled)
                if res.reason == "cancelled":
                    log.line("[kern-ci] cancelled")
                    return JobOutcome("cancelled", note="cancelled")
                if res.reason == "timeout":
                    job_wide = step.timeout is None or limit < step.timeout
                    what = "job" if job_wide else "step"
                    shown = job.timeout if job_wide else step.timeout
                    log.line(f"[kern-ci] {what} timed out after {fmt_duration(shown)}")
                    return JobOutcome("failed", exit_code=res.code, note=f"{what} timed out after {fmt_duration(shown)}")
                if res.code != 0:
                    log.line(f"[kern-ci] step {i} exited with code {res.code}")
                    return JobOutcome("failed", exit_code=res.code, note=f"step {i} failed (exit {res.code})")
            files: list[str] = []
            if job.artifacts:
                self.deadline = max(deadline, time.monotonic() + COPY_GRACE)
                sink = ArtifactSink(artifacts_dir, job.artifacts)
                self.collect(job, sink)
                sink.report(log)
                files = sink.files
            return JobOutcome("success", exit_code=0, artifacts=files)
        except JobCancelled:
            log.line("[kern-ci] cancelled")
            return JobOutcome("cancelled", note="cancelled")
        except JobTimedOut as e:
            log.line(f"[kern-ci] job timed out after {fmt_duration(job.timeout)} ({e})")
            return JobOutcome("failed", note=f"timed out after {fmt_duration(job.timeout)}")
        except RunnerError as e:
            log.line(f"[kern-ci] error: {e}")
            return JobOutcome("error", note=str(e)[:290])
        finally:
            try:
                self.teardown()
            except Exception as e:  # noqa: BLE001
                log.line(f"[kern-ci] cleanup failed: {e}")


def _extract_tar(tar_path: Path, dest: Path):
    """Unpack a `git archive` tar; entries that would leave ``dest`` are skipped."""
    with tarfile.open(tar_path, "r") as tf:
        for m in tf:
            try:
                tarfile.data_filter(m, str(dest))
            except tarfile.FilterError:
                continue
            tf.extract(m, dest, filter="data")


# ------------------------------------------------------------------ shell


class ShellRunner(Runner):
    name = "shell"

    def __init__(self):
        self.tmp: Path | None = None

    def setup(self, job, checkout, log):
        if job.services:
            raise RunnerError("services need the Docker runner (KERN_CI_RUNNER=docker).")
        self.tmp = Path(tempfile.mkdtemp(prefix="kern-ci-"))
        (self.tmp / "home").mkdir()
        _extract_tar(checkout, self.tmp)
        (self.tmp / WORKDIR).mkdir(exist_ok=True)
        if not shutil.which("bash"):
            raise RunnerError("bash is not installed on this machine.")

    @property
    def ws(self) -> Path:
        return self.tmp / WORKDIR

    def exec(self, job, step, env, timeout, log, cancelled):
        full = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(self.tmp / "home"),
                "LANG": "C.UTF-8", "CI": "1", **env}
        try:
            p = subprocess.Popen(["bash", "-e", "-c", step.script], cwd=self.ws, env=full, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as e:
            raise RunnerError(f"Could not start bash: {e}")

        def pump():
            try:
                while chunk := os.read(p.stdout.fileno(), 65536):
                    log.write(chunk)
            except (OSError, ValueError):
                pass

        t = threading.Thread(target=pump, daemon=True)
        t.start()
        deadline = time.monotonic() + timeout
        reason = None
        while True:
            try:
                p.wait(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                pass
            if cancelled():
                reason = "cancelled"
            elif time.monotonic() >= deadline:
                reason = "timeout"
            if reason:
                self._kill(p)
                break
        t.join(5)
        self._kill(p, only_group=True)  # stray background processes of the step
        try:
            p.stdout.close()
        except OSError:
            pass
        return ExecResult(p.returncode, reason)

    @staticmethod
    def _kill(p, only_group=False):
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(p.pid, sig)
            except (ProcessLookupError, PermissionError):
                break
            if only_group:
                break
            try:
                p.wait(timeout=2)
                break
            except subprocess.TimeoutExpired:
                continue
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass

    def collect(self, job, sink):
        base = str(self.ws)
        for dirpath, dirs, files in os.walk(base, followlinks=False):
            for f in files:
                full = os.path.join(dirpath, f)
                try:
                    st = os.lstat(full)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                rel = os.path.relpath(full, base).replace(os.sep, "/")
                if sink.wants(rel):
                    sink.add(rel, full, size=st.st_size)

    def teardown(self):
        if self.tmp:
            shutil.rmtree(self.tmp, ignore_errors=True)
            self.tmp = None


# ----------------------------------------------------------------- docker


class DockerError(RunnerError):
    pass


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout=60):
        super().__init__("docker", timeout=timeout)
        self.unix_path = path

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        try:
            s.connect(self.unix_path)
        except OSError as e:
            s.close()
            raise DockerError(f"Cannot reach Docker at {self.unix_path}: {e}")
        self.sock = s


def docker_socket() -> str:
    p = os.environ.get("KERN_DOCKER_SOCKET") or os.environ.get("DOCKER_HOST", "")
    if p.startswith("unix://"):
        p = p[len("unix://"):]
    return p or "/var/run/docker.sock"


class Demux:
    """Docker's multiplexed stream: 8-byte header (stream, 0, 0, 0, size) then the payload."""

    def __init__(self):
        self.buf = b""

    def feed(self, data: bytes):
        self.buf += data
        while len(self.buf) >= 8:
            size = struct.unpack(">I", self.buf[4:8])[0]
            if len(self.buf) < 8 + size:
                break
            payload, self.buf = self.buf[8:8 + size], self.buf[8 + size:]
            yield payload


class DockerAPI:
    def __init__(self, sock_path: str | None = None):
        self.sock = sock_path or docker_socket()

    def call(self, method, path, body=None, headers=None, timeout=60, ok=(200, 201, 204)):
        conn = _UnixConnection(self.sock, timeout)
        h = dict(headers or {})
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
            h.setdefault("Content-Type", "application/json")
        try:
            conn.request(method, path, body=body, headers=h)
            r = conn.getresponse()
            data = r.read()
        except (OSError, http.client.HTTPException) as e:
            raise DockerError(f"Docker request failed: {e}")
        finally:
            conn.close()
        if r.status not in ok:
            raise DockerError(f"Docker said {r.status} for {method} {path.split('?')[0]}: {_msg(data)}", ) from None
        return r.status, data

    def json(self, method, path, body=None, **kw):
        _, data = self.call(method, path, body, **kw)
        return json.loads(data) if data else None

    def ping(self):
        self.call("GET", "/_ping", timeout=5)

    def ensure_image(self, image: str, log: LogWriter):
        status = None
        try:
            self.call("GET", f"/images/{quote(image, safe='/:@')}/json", timeout=30)
            return
        except DockerError as e:
            if "said 404" not in str(e):
                raise
        log.line(f"[kern-ci] pulling image {image}")
        conn = _UnixConnection(self.sock, 600)
        try:
            conn.request("POST", f"/images/create?fromImage={quote(image, safe='')}")
            r = conn.getresponse()
            body = r.read()
        except (OSError, http.client.HTTPException) as e:
            raise DockerError(f"Could not pull {image}: {e}")
        finally:
            conn.close()
        if r.status != 200:
            raise DockerError(f"Could not pull {image}: {_msg(body)}")
        for line in body.splitlines():
            try:
                j = json.loads(line)
            except ValueError:
                continue
            if isinstance(j, dict) and j.get("error"):
                raise DockerError(f"Could not pull {image}: {j['error']}")

    def exec_stream(self, exec_id, on_data, timeout, cancelled) -> str | None:
        """Run an exec and feed its output to ``on_data`` until it ends. Returns None, "timeout" or
        "cancelled" (the caller then kills the container)."""
        body = json.dumps({"Detach": False, "Tty": False}).encode()
        req = (f"POST /exec/{exec_id}/start HTTP/1.1\r\nHost: docker\r\nContent-Type: application/json\r\n"
               f"Connection: Upgrade\r\nUpgrade: tcp\r\nContent-Length: {len(body)}\r\n\r\n").encode() + body
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(30)
        try:
            try:
                s.connect(self.sock)
                s.sendall(req)
                head = b""
                while b"\r\n\r\n" not in head:
                    chunk = s.recv(4096)
                    if not chunk:
                        raise DockerError("Docker closed the connection while starting a step.")
                    head += chunk
                    if len(head) > 65536:
                        raise DockerError("Unexpected response from Docker.")
            except OSError as e:
                raise DockerError(f"Docker request failed: {e}")
            head, _, rest = head.partition(b"\r\n\r\n")
            lines = head.decode("latin-1").split("\r\n")
            status = int(lines[0].split()[1]) if len(lines[0].split()) > 1 else 0
            if status not in (101, 200):
                raise DockerError(f"Docker said {status} starting a step: {_msg(rest)}")
            if any(x.lower().startswith("transfer-encoding") and "chunked" in x.lower() for x in lines[1:]):
                raise DockerError("Docker answered with a chunked stream, which is not supported.")
            demux = Demux()
            deadline = time.monotonic() + timeout
            if rest:
                for p in demux.feed(rest):
                    on_data(p)
            while True:
                if cancelled():
                    return "cancelled"
                if time.monotonic() >= deadline:
                    return "timeout"
                ready, _, _ = select.select([s], [], [], 0.3)
                if not ready:
                    continue
                try:
                    data = s.recv(65536)
                except OSError:
                    data = b""
                if not data:
                    return None
                for p in demux.feed(data):
                    on_data(p)
        finally:
            s.close()


class _CappedStream(io.RawIOBase):
    """The body of ``GET /containers/{id}/archive`` with a byte limit and a stop check: a job can make
    its workspace look huge for nothing (``truncate -s 2T x``), and the tar stream would otherwise be
    read to the end even for files nobody wants."""

    def __init__(self, resp, cap: int, check: Callable[[], None]):
        super().__init__()
        self.resp, self.cap, self.check, self.total = resp, cap, check, 0

    def readable(self):
        return True

    def readinto(self, b):
        self.check()
        n = self.resp.readinto(b)
        self.total += n or 0
        if self.total > self.cap:
            raise DockerError(f"The workspace is larger than {self.cap // (1024 * 1024)} MB (KERN_CI_MAX_WORKSPACE_MB).")
        return n


def _msg(data: bytes) -> str:
    try:
        j = json.loads(data)
        if isinstance(j, dict) and j.get("message"):
            return str(j["message"])
    except ValueError:
        pass
    return data.decode("utf-8", "replace").strip()[:300]


class DockerRunner(Runner):
    name = "docker"

    def __init__(self, api: DockerAPI | None = None):
        self.api = api or DockerAPI()
        self.cid: str | None = None
        self.net: str | None = None
        self.services: list[str] = []

    def setup(self, job, checkout, log):
        self.api.ensure_image(job.image, log)
        name = f"kern-ci-{job.labels.get('kern.ci.run', 'x')}-{uuid.uuid4().hex[:8]}"
        if job.services:
            self._start_services(job, name, log)
        cfg = {
            "Image": job.image,
            "Entrypoint": ["sh", "-c", "while :; do sleep 1; done"],
            "Cmd": [],
            "WorkingDir": "/" + WORKDIR,
            "Labels": {LABEL: "1", **{k: str(v) for k, v in job.labels.items()}},
            "Env": ["CI=1"],
            "HostConfig": {},
        }
        mem = os.environ.get("KERN_CI_DOCKER_MEMORY_MB")
        if mem and mem.isdigit():
            cfg["HostConfig"]["Memory"] = int(mem) * 1024 * 1024
        if self.net:
            cfg["HostConfig"]["NetworkMode"] = self.net
        elif os.environ.get("KERN_CI_DOCKER_NETWORK"):
            cfg["HostConfig"]["NetworkMode"] = os.environ["KERN_CI_DOCKER_NETWORK"]
        self.cid = self.api.json("POST", f"/containers/create?name={name}", cfg)["Id"]
        self.api.call("POST", f"/containers/{self.cid}/start")
        size = checkout.stat().st_size
        with open(checkout, "rb") as f:
            self.api.call("PUT", f"/containers/{self.cid}/archive?path=/", body=f,
                          headers={"Content-Type": "application/x-tar", "Content-Length": str(size)}, timeout=300)

    def exec(self, job, step, env, timeout, log, cancelled):
        return self._run_in(self.cid, ["sh", "-c", 'exec "$(command -v bash || command -v sh)" -e -c "$0"', step.script],
                            env, "/" + WORKDIR, timeout, log, cancelled)

    def _run_in(self, cid, cmd, env, workdir, timeout, log, cancelled) -> ExecResult:
        create = {
            "AttachStdout": True, "AttachStderr": True, "Tty": False,
            "WorkingDir": workdir,
            "Env": [f"{k}={v}" for k, v in dict(env).items()],
            "Cmd": cmd,
        }
        eid = self.api.json("POST", f"/containers/{cid}/exec", create)["Id"]
        reason = self.api.exec_stream(eid, log.write, timeout, cancelled)
        if reason:
            try:  # the step is stuck or unwanted: the job ends here, so stop the whole container
                self.api.call("POST", f"/containers/{cid}/kill", timeout=15)
            except DockerError:
                pass
            return ExecResult(None, reason)
        code = None
        for _ in range(50):
            info = self.api.json("GET", f"/exec/{eid}/json")
            if not info.get("Running"):
                code = info.get("ExitCode")
                break
            time.sleep(0.1)
        return ExecResult(code if code is not None else 1)

    def build(self, job, step, timeout, log, cancelled):
        """Build (and push) an image with kaniko: a container of its own next to the job (same network),
        the job's workspace copied into it under /kaniko/ctx, then the executor. Nothing else is shared."""
        b = step.build
        image = kaniko_image()
        self.api.ensure_image(image, log)
        for n in b.get("notes", []):
            log.line(f"[kern-ci] {n}")
        name = f"kern-ci-{job.labels.get('kern.ci.run', 'x')}-{uuid.uuid4().hex[:8]}-build"
        cfg = {"Image": image, "Entrypoint": [KANIKO_SHELL, "-c", "while :; do sleep 1; done"], "Cmd": [],
               "WorkingDir": "/", "Labels": {LABEL: "1", **{k: str(v) for k, v in job.labels.items()}},
               "Env": [], "HostConfig": {}}
        mem = os.environ.get("KERN_CI_DOCKER_MEMORY_MB")
        if mem and mem.isdigit():
            cfg["HostConfig"]["Memory"] = int(mem) * 1024 * 1024
        if self.net:
            cfg["HostConfig"]["NetworkMode"] = self.net
        elif os.environ.get("KERN_CI_DOCKER_NETWORK"):
            cfg["HostConfig"]["NetworkMode"] = os.environ["KERN_CI_DOCKER_NETWORK"]
        bid = self.api.json("POST", f"/containers/create?name={name}", cfg)["Id"]
        self.services.append(bid)  # removed with the job's containers, whatever happens
        self.api.call("POST", f"/containers/{bid}/start")
        tmp = tempfile.NamedTemporaryFile(prefix="kern-ci-ctx-", suffix=".tar", delete=False)
        try:
            self._copy_workspace(bid, tmp)
            log.line(f"[kern-ci] building {b['file']} for {b['platform']}" +
                     (f", pushing {', '.join(b['destinations'])}" if b["push"] else " (not pushed)"))
            script = ('R="${PWD%/}"; mkdir -p "$R/kaniko/.docker"; '
                      'printf %s "$KERN_DOCKER_CONFIG" | base64 -d > "$R/kaniko/.docker/config.json"; '
                      'export DOCKER_CONFIG="$R/kaniko/.docker"; unset KERN_DOCKER_CONFIG; '
                      f'exec {KANIKO_EXECUTOR} ' + kaniko_args(b))
            return self._run_in(bid, [KANIKO_SHELL, "-c", script], {"KERN_DOCKER_CONFIG": b["docker_config"]},
                                "/", timeout, log, cancelled)
        finally:
            tmp.close()
            os.unlink(tmp.name)

    def _archive(self, what: str):
        """(connection, capped stream) of the job container's /workspace as a tar."""
        cap = max_workspace_bytes()
        conn = _UnixConnection(self.api.sock, 120)
        try:
            conn.request("GET", f"/containers/{self.cid}/archive?path=/{WORKDIR}")
            r = conn.getresponse()
            if r.status != 200:
                raise DockerError(f"{what}: {_msg(r.read(65536))}")
        except BaseException:
            conn.close()
            raise
        return conn, _CappedStream(r, cap, lambda: self.check_stop("while copying files out of the container"))

    def _copy_workspace(self, bid, tmp):
        """The job's /workspace as a tar, renamed to kaniko/ctx/..., uploaded into the build container."""
        what = "Could not copy the workspace for the build"
        conn = None
        try:
            conn, stream = self._archive(what)
            with tarfile.open(fileobj=stream, mode="r|") as src, tarfile.open(fileobj=tmp, mode="w") as dst:
                top = tarfile.TarInfo("kaniko")
                top.type, top.mode = tarfile.DIRTYPE, 0o755
                dst.addfile(top)
                for m in src:
                    if m.size > stream.cap:
                        raise DockerError(f"{m.name} is larger than {stream.cap // (1024 * 1024)} MB "
                                          f"(KERN_CI_MAX_WORKSPACE_MB).")
                    if m.name != WORKDIR and not m.name.startswith(WORKDIR + "/"):
                        continue
                    if not (m.isreg() or m.isdir() or m.issym()):
                        continue
                    m.name = "kaniko/ctx" + m.name[len(WORKDIR):]
                    dst.addfile(m, src.extractfile(m) if m.isreg() else None)
        except (OSError, http.client.HTTPException, tarfile.TarError) as e:
            raise DockerError(f"{what}: {e}")
        finally:
            if conn is not None:
                conn.close()
        tmp.flush()
        size = os.path.getsize(tmp.name)
        with open(tmp.name, "rb") as f:
            self.api.call("PUT", f"/containers/{bid}/archive?path=/", body=f,
                          headers={"Content-Type": "application/x-tar", "Content-Length": str(size)}, timeout=600)

    def collect(self, job, sink):
        what = "Could not copy artifacts out"
        conn = None
        try:
            conn, stream = self._archive(what)
            with tarfile.open(fileobj=stream, mode="r|") as tf:
                for m in tf:
                    if not m.isreg():
                        continue
                    if m.size > stream.cap:
                        raise DockerError(f"{m.name} is larger than {stream.cap // (1024 * 1024)} MB "
                                          f"(KERN_CI_MAX_WORKSPACE_MB).")
                    rel = m.name.split("/", 1)[1] if "/" in m.name else ""
                    if rel and m.name.startswith(WORKDIR + "/") and sink.wants(rel):
                        sink.add(rel, tf.extractfile(m), size=m.size)
        except (OSError, http.client.HTTPException, tarfile.TarError) as e:
            raise DockerError(f"{what}: {e}")
        finally:
            if conn is not None:
                conn.close()

    def _start_services(self, job, name, log):
        """A network of the job's own, each service on it under its name, then wait until they are healthy."""
        if os.environ.get("KERN_CI_DOCKER_NETWORK"):
            raise RunnerError("services cannot be used while KERN_CI_DOCKER_NETWORK puts jobs on a fixed network.")
        labels = {LABEL: "1", **{k: str(v) for k, v in job.labels.items()}}
        self.net = f"{name}-net"
        self.api.json("POST", "/networks/create", {"Name": self.net, "Driver": "bridge", "Labels": labels})
        mem = os.environ.get("KERN_CI_DOCKER_MEMORY_MB")
        waits = []
        for svc in job.services:
            self.api.ensure_image(svc["image"], log)
            cfg = {"Image": svc["image"], "Labels": labels, "Env": [f"{k}={v}" for k, v in svc["env"].items()],
                   "HostConfig": {"NetworkMode": self.net},
                   "NetworkingConfig": {"EndpointsConfig": {self.net: {"Aliases": [svc["name"]]}}}}
            if mem and mem.isdigit():
                cfg["HostConfig"]["Memory"] = int(mem) * 1024 * 1024
            h = svc.get("health")
            if h:
                ns = 1_000_000_000
                cfg["Healthcheck"] = {"Test": ["CMD-SHELL", h["cmd"]], "Interval": int(h.get("interval", 30) * ns),
                                      "Timeout": int(h.get("timeout", 30) * ns), "Retries": int(h.get("retries", 3)),
                                      "StartPeriod": int(h.get("start_period", 0) * ns)}
            cid = self.api.json("POST", f"/containers/create?name={name}-{svc['name']}", cfg)["Id"]
            self.services.append(cid)
            self.api.call("POST", f"/containers/{cid}/start")
            log.line(f"[kern-ci] service {svc['name']} started ({svc['image']})")
            if h:
                limit = h.get("start_period", 0) + h.get("retries", 3) * (h.get("interval", 30) + h.get("timeout", 30)) + 30
                waits.append((svc["name"], cid, time.monotonic() + min(limit, 900)))
        for sname, cid, deadline in waits:
            while True:
                self.check_stop(f"while waiting for the service {sname}")
                if self._listed(cid, health="healthy"):
                    log.line(f"[kern-ci] service {sname} is healthy")
                    break
                if self._listed(cid, health="unhealthy") or not self._listed(cid, status="running"):
                    raise RunnerError(f"The service {sname} did not become healthy.")
                if time.monotonic() > deadline:
                    raise RunnerError(f"The service {sname} was not healthy in time.")
                time.sleep(0.5)

    def _listed(self, cid, **flt) -> bool:
        q = quote(json.dumps({"id": [cid], **{k: [v] for k, v in flt.items()}}))
        return bool(self.api.json("GET", f"/containers/json?all=1&filters={q}"))

    def teardown(self):
        ids = ([self.cid] if self.cid else []) + self.services
        self.cid, self.services = None, []
        for cid in ids:
            try:
                self.api.call("DELETE", f"/containers/{cid}?force=true&v=true", timeout=30, ok=(200, 204, 404))
            except DockerError:
                pass
        if self.net:
            net, self.net = self.net, None
            try:
                self.api.call("DELETE", f"/networks/{net}", timeout=30, ok=(200, 204, 404))
            except DockerError:
                pass

    def cleanup_stale(self) -> int:
        """Remove containers left behind by a crashed worker (all carry the kern.ci label)."""
        flt = quote(json.dumps({"label": [f"{LABEL}=1"]}))
        n = 0
        for c in self.api.json("GET", f"/containers/json?all=1&filters={flt}") or []:
            try:
                self.api.call("DELETE", f"/containers/{c['Id']}?force=true&v=true", timeout=30, ok=(200, 204, 404))
                n += 1
            except DockerError:
                pass
        try:
            nets = self.api.json("GET", f"/networks?filters={flt}") or []
        except DockerError:
            nets = []
        for nw in nets:
            try:
                self.api.call("DELETE", f"/networks/{nw['Id']}", timeout=30, ok=(200, 204, 404))
            except DockerError:
                pass
        return n


KANIKO_SHELL = "/busybox/sh"  # the shell of kaniko's debug image
KANIKO_EXECUTOR = "/kaniko/executor"


def kaniko_image() -> str:
    from .ci_image import kaniko_image as k
    return k()


def kaniko_args(b: dict) -> str:
    """The kaniko executor's arguments as shell words. Only the two paths start with the build
    container's root, which the script keeps in ``$R``; every other argument (build args, labels, tags,
    target) is quoted as it is, so a ``$R`` or a quote in it reaches kaniko unchanged."""
    ctx = "kaniko/ctx" + ("" if b["context"] == "." else "/" + b["context"])
    words = ['"--context=dir://$R/"' + shlex.quote(ctx), '"--dockerfile=$R/"' + shlex.quote(f"kaniko/ctx/{b['file']}")]
    args = [f"--custom-platform={b['platform']}", "--cache=false"]
    args += [f"--destination={d}" for d in b["destinations"]]
    args += [f"--build-arg={a}" for a in b["build_args"]] + [f"--label={x}" for x in b["labels"]]
    if b.get("target"):
        args.append(f"--target={b['target']}")
    if not b["push"]:
        args.append("--no-push")
    return " ".join(words + [shlex.quote(a) for a in args])


def get_runner() -> Runner:
    kind = os.environ.get("KERN_CI_RUNNER", "docker").strip().lower()
    if kind == "shell":
        return ShellRunner()
    if kind == "docker":
        return DockerRunner()
    raise RunnerError(f"Unknown KERN_CI_RUNNER {kind!r} (use docker or shell).")

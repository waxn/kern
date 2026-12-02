"""Kern CI: building and pushing container images without a Docker daemon (kaniko).

GitHub workflows build images with ``docker/login-action``, ``docker/metadata-action`` and
``docker/build-push-action``. CI jobs have no Docker of their own (see notes/dockerguard.py), so Kern
maps those steps onto kaniko, which builds a Dockerfile and pushes the result from inside an ordinary,
unprivileged container:

* :func:`login` / :func:`metadata` / :func:`build` check a step's ``with`` when the workflow is
  translated and keep its values as templates (``${{ secrets.X }}`` and ``${{ github.* }}`` are only
  known when the job runs).
* :func:`resolve` turns a build step into concrete kaniko arguments when the job runs: image tags
  (metadata-action's rules, see :func:`compute_tags`), registry logins, platforms.
* The Docker runner (``ci_runner.DockerRunner.build``) starts the kaniko container next to the job,
  copies the job's workspace into it and runs the executor.
"""
from __future__ import annotations

import base64
import json
import os
import re
from datetime import datetime, timezone

from .ci_pipeline import PipelineError

LOGIN_ACTION = "docker/login-action"
META_ACTION = "docker/metadata-action"
BUILD_ACTION = "docker/build-push-action"
SETUP_ACTIONS = {"docker/setup-qemu-action", "docker/setup-buildx-action"}

LOGIN_KEYS = {"registry", "username", "password", "logout", "ecr"}
META_KEYS = {"images", "tags", "flavor", "labels", "annotations", "sep-tags", "sep-labels", "context"}
# Inputs whose effect Kern cannot reproduce but that do not change what is built: noted in the log.
BUILD_IGNORED = {"cache-from", "cache-to", "provenance", "sbom", "annotations", "github-token", "builder", "pull",
                 "no-cache", "no-cache-filters", "network", "shm-size", "ulimit", "allow", "attests", "call"}
BUILD_KEYS = {"context", "file", "push", "tags", "labels", "platforms", "build-args", "target"} | BUILD_IGNORED
TEMPLATE_RE = re.compile(r"\$\{\{(.*?)\}\}", re.S)
PATH_RE = re.compile(r"^(?!/)(?!.*(?:^|/)\.\.(?:/|$))[A-Za-z0-9._/@+-]{1,300}$")
TAG_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
IMAGE_RE = re.compile(r"^[a-z0-9][a-z0-9._/:-]{0,254}$")
SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")
GITHUB_REFS = {"ref", "ref_name", "ref_type", "sha", "repository", "event_name", "actor", "run_id", "run_number"}


def kaniko_image() -> str:
    return os.environ.get("KERN_CI_KANIKO_IMAGE", "").strip() or "gcr.io/kaniko-project/executor:v1.24.0-debug"


def host_platform() -> str:
    m = os.uname().machine
    return {"x86_64": "linux/amd64", "amd64": "linux/amd64", "aarch64": "linux/arm64", "arm64": "linux/arm64"}.get(m, f"linux/{m}")


# -------------------------------------------------------------- templates


def _check(value, where: str, secrets: set[str], metas: set[str]) -> str:
    """A ``with`` value as text, its ``${{ }}`` references checked (secrets used are added to ``secrets``)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        raise PipelineError(f"{where} must be text.")
    text = str(value)
    for m in TEMPLATE_RE.finditer(text):
        ref = m.group(1).strip()
        head, _, rest = ref.partition(".")
        if head == "github" and rest in GITHUB_REFS:
            continue
        if head == "secrets" and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", rest):
            if rest != "GITHUB_TOKEN":
                secrets.add(rest)
            continue
        sm = re.fullmatch(r"steps\.([A-Za-z_][A-Za-z0-9_-]*)\.outputs\.(tags|labels|version)", ref)
        if sm and sm.group(1) in metas:
            continue
        raise PipelineError(f"{where}: ${{{{ {ref} }}}} is not supported here (use github.*, secrets.NAME or "
                            f"steps.<metadata step id>.outputs.tags/labels/version).")
    return text


def render(text: str, ctx: dict, outputs: dict | None = None) -> str:
    """Fill in a checked template. ``ctx`` as for ci_gha.evaluate; ``outputs`` {step id: {tags, labels, version}}."""
    def sub(m):
        ref = m.group(1).strip()
        head, _, rest = ref.partition(".")
        if head in ("github", "secrets"):
            return str((ctx.get(head) or {}).get(rest, ""))
        sm = re.fullmatch(r"steps\.([A-Za-z_][A-Za-z0-9_-]*)\.outputs\.(tags|labels|version)", ref)
        if sm:
            return str(((outputs or {}).get(sm.group(1)) or {}).get(sm.group(2), ""))
        return ""
    return TEMPLATE_RE.sub(sub, text or "")


def _lines(text: str) -> list[str]:
    """metadata/build-push list inputs: one per line or comma separated."""
    out = []
    for line in (text or "").splitlines():
        out += [x.strip() for x in line.split(",")] if "type=" not in line and "=" not in line else [line.strip()]
    return [x for x in out if x]


# ---------------------------------------------------------- translation


def login(w: dict, where: str, secrets: set[str]) -> dict:
    extra = set(w) - LOGIN_KEYS
    if extra:
        raise PipelineError(f"{where}.with: {sorted(extra)[0]!r} is not supported for {LOGIN_ACTION}.")
    if w.get("ecr") not in (None, False, "false", "auto"):
        raise PipelineError(f"{where}.with.ecr is not supported.")
    out = {k: _check(w.get(k), f"{where}.with.{k}", secrets, set()) for k in ("registry", "username", "password")}
    if not out["username"] or not out["password"]:
        raise PipelineError(f"{where}: {LOGIN_ACTION} needs username and password.")
    return out


def metadata(w: dict, where: str, secrets: set[str]) -> dict:
    extra = set(w) - META_KEYS
    if extra:
        raise PipelineError(f"{where}.with: {sorted(extra)[0]!r} is not supported for {META_ACTION}.")
    images = _check(w.get("images"), f"{where}.with.images", secrets, set())
    if not images.strip():
        raise PipelineError(f"{where}: {META_ACTION} needs images.")
    tags = _check(w.get("tags"), f"{where}.with.tags", secrets, set())
    for line in tags.splitlines():
        line = line.strip()
        if line:
            _tag_rule(line, f"{where}.with.tags")
    flavor = _check(w.get("flavor"), f"{where}.with.flavor", secrets, set())
    for line in flavor.splitlines():
        k, _, v = line.strip().partition("=")
        if line.strip() and (k not in ("latest", "prefix", "suffix") or (k == "latest" and v not in ("auto", "true", "false"))):
            raise PipelineError(f"{where}.with.flavor: {line.strip()!r} is not supported (latest, prefix, suffix).")
    return {"images": images, "tags": tags, "flavor": flavor}


def build(w: dict, where: str, secrets: set[str], metas: set[str]) -> dict:
    for k in ("load", "outputs", "secrets", "secret-files", "secret-envs", "ssh", "add-hosts", "cgroup-parent"):
        if k in w:
            raise PipelineError(f"{where}.with.{k} is not supported by Kern's image builds.")
    extra = set(w) - BUILD_KEYS
    if extra:
        raise PipelineError(f"{where}.with: {sorted(extra)[0]!r} is not supported for {BUILD_ACTION}.")
    out = {k: _check(w.get(k), f"{where}.with.{k}", secrets, metas)
           for k in ("context", "file", "push", "tags", "labels", "platforms", "build-args", "target")}
    for k in ("context", "file"):
        v = out[k].strip().removeprefix("./")
        if v and v != "." and "${{" not in v and not PATH_RE.match(v):
            raise PipelineError(f"{where}.with.{k} must be a path inside the repository.")
    out["ignored"] = sorted(k for k in w if k in BUILD_IGNORED)
    return out


# ------------------------------------------------------- metadata rules


def _tag_rule(line: str, where: str) -> dict:
    attrs = {}
    for part in line.split(","):
        k, sep, v = part.strip().partition("=")
        if not sep:
            raise PipelineError(f"{where}: {line!r} must be written as type=...,key=value.")
        attrs[k.strip()] = v.strip()
    t = attrs.get("type")
    if t not in ("ref", "semver", "raw", "sha", "schedule", "edge", "match"):
        raise PipelineError(f"{where}: type={t} is not supported (ref, semver, raw, sha).")
    if t in ("match", "edge"):
        raise PipelineError(f"{where}: type={t} is not supported (ref, semver, raw, sha).")
    if t == "ref" and attrs.get("event") not in ("branch", "tag", "pr"):
        raise PipelineError(f"{where}: type=ref needs event=branch, event=tag or event=pr.")
    if t == "semver" and not attrs.get("pattern"):
        raise PipelineError(f"{where}: type=semver needs a pattern.")
    if t == "raw" and not attrs.get("value"):
        raise PipelineError(f"{where}: type=raw needs a value.")
    return attrs


def _sanitize(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "-", name).strip(".-")[:128]


def _enabled(v: str | None, is_default: bool) -> bool:
    if v is None or v == "":
        return True
    v = v.strip()
    if v == "{{is_default_branch}}":
        return is_default
    if v == "{{is_not_default_branch}}":
        return not is_default
    return v.lower() != "false"


def compute_tags(meta: dict, *, branch: str | None, tag: str | None, sha: str, default_branch: str | None) -> list[str]:
    """``image:tag`` names as docker/metadata-action makes them (types ref, semver, raw, sha; flavor latest)."""
    is_default = branch is not None and branch == default_branch
    flavor = dict(x.strip().partition("=")[::2] for x in meta.get("flavor", "").splitlines() if x.strip())
    rules = [ln.strip() for ln in (meta.get("tags") or "").splitlines() if ln.strip()] or \
        ["type=schedule", "type=ref,event=branch", "type=ref,event=tag", "type=ref,event=pr"]
    tags, semver_hit = [], False
    for line in rules:
        a = _tag_rule(line, "tags")
        if not _enabled(a.get("enable"), is_default):
            continue
        t, val = a["type"], None
        if t == "ref" and a["event"] == "branch" and branch is not None:
            val = _sanitize(branch)
        elif t == "ref" and a["event"] == "tag" and tag is not None:
            val = _sanitize(tag)
            semver_hit = semver_hit or bool(SEMVER_RE.match(tag) and not SEMVER_RE.match(tag).group(4))
        elif t == "semver" and tag is not None and (m := SEMVER_RE.match(tag)):
            major, minor, patch, pre = m.groups()
            pat = a["pattern"]
            if pre and pat != "{{version}}":
                continue  # metadata-action: no major/minor tags for pre-releases
            version = f"{major}.{minor}.{patch}" + (f"-{pre}" if pre else "")
            val = (pat.replace("{{version}}", version).replace("{{major}}", major)
                   .replace("{{minor}}", minor).replace("{{patch}}", patch))
            semver_hit = semver_hit or not pre
        elif t == "raw":
            val = a["value"]
        elif t == "sha":
            val = "sha-" + sha[: 40 if a.get("format") == "long" else 7]
        if val:
            val = a.get("prefix", flavor.get("prefix", "")) + val + a.get("suffix", flavor.get("suffix", ""))
            tags.append(val)
    latest = flavor.get("latest", "auto")
    if latest == "true" or (latest == "auto" and semver_hit and tag is not None):
        tags.append(flavor.get("prefix", "") + "latest" + flavor.get("suffix", ""))
    tags = [t for t in dict.fromkeys(tags) if TAG_RE.match(t)]
    images = []
    for item in _lines(meta["images"]):
        if item.startswith("name="):
            parts = dict(p.partition("=")[::2] for p in item.split(","))
            if not _enabled(parts.get("enable"), is_default):
                continue
            item = parts.get("name", "")
        if item:
            images.append(item.lower())
    return [f"{img}:{t}" for img in images for t in tags]


def labels_for(sha: str, version: str) -> list[str]:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return [f"org.opencontainers.image.revision={sha}", f"org.opencontainers.image.version={version}",
            f"org.opencontainers.image.created={now}"]


# ------------------------------------------------------------- running


def resolve(step_build: dict, job: dict, ctx: dict, *, branch, tag, sha, default_branch) -> dict:
    """Concrete kaniko arguments of one build step: {context, file, destinations, push, build_args,
    labels, target, platform, docker_config (base64 JSON), notes}. Raises PipelineError."""
    outputs = {}
    for sid, meta in (job.get("image_metas") or {}).items():
        filled = {k: render(v, ctx) for k, v in meta.items()}
        tags = compute_tags(filled, branch=branch, tag=tag, sha=sha, default_branch=default_branch)
        version = tags[0].rsplit(":", 1)[1] if tags else ""
        outputs[sid] = {"tags": "\n".join(tags), "labels": "\n".join(labels_for(sha, version)), "version": version}
    b = {k: render(v, ctx, outputs) for k, v in step_build.items() if k != "ignored"}
    notes = [f"{k} has no effect on Kern" for k in step_build.get("ignored", [])]

    context = b["context"].strip().removeprefix("./").strip("/") or "."
    dockerfile = b["file"].strip().removeprefix("./") or (f"{context}/Dockerfile" if context != "." else "Dockerfile")
    for what, p in (("context", context), ("file", dockerfile)):
        if p != "." and not PATH_RE.match(p):
            raise PipelineError(f"The build {what} {p!r} is not a path inside the repository.")
    push = b["push"].strip().lower() == "true"
    destinations = [t for t in _lines(b["tags"])]
    for d in destinations:
        if not IMAGE_RE.match(d):
            hint = " (is a secret it is made from not set?)" if d.startswith(("/", ":")) or "/:" in d else ""
            raise PipelineError(f"{d!r} is not a valid image name{hint}.")
    if push and not destinations:
        raise PipelineError("push is true but there are no tags to push.")

    host = host_platform()
    wanted = _lines(b["platforms"]) or [host]
    platform = host
    if any(p != host for p in wanted):
        if host in wanted and os.environ.get("KERN_CI_BUILD_PLATFORMS", "").strip().lower() == "host":
            notes.append(f"builds only {host} (of {', '.join(wanted)}): KERN_CI_BUILD_PLATFORMS=host")
        else:
            raise PipelineError(f"The build asks for {', '.join(wanted)}, but Kern builds only for this server's platform "
                                f"({host}). Set KERN_CI_BUILD_PLATFORMS=host to build just {host}.")

    auths = {}
    for lg in job.get("image_logins") or []:
        user, pw = render(lg["username"], ctx), render(lg["password"], ctx)
        reg = render(lg["registry"], ctx).strip() or "https://index.docker.io/v1/"
        if reg in ("docker.io", "index.docker.io", "registry-1.docker.io"):
            reg = "https://index.docker.io/v1/"
        if user and pw:
            auths[reg] = {"auth": base64.b64encode(f"{user}:{pw}".encode()).decode()}
    build_args = [x.strip() for x in b["build-args"].splitlines() if x.strip()]
    for a in build_args:
        if "=" not in a:
            raise PipelineError(f"build-args: {a!r} must be NAME=value.")
    labels = [x.strip() for x in b["labels"].splitlines() if "=" in x]
    return {"context": context, "file": dockerfile, "destinations": destinations, "push": push,
            "build_args": build_args, "labels": labels, "target": b["target"].strip(), "platform": platform,
            "docker_config": base64.b64encode(json.dumps({"auths": auths}).encode()).decode(), "notes": notes}

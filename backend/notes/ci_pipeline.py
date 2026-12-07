"""Kern CI: reading and validating a pipeline file (``.kern/ci.yml``).

Pure functions, no database: :func:`parse` turns YAML text into a normalized dict or raises
:class:`PipelineError` with a message meant for the person who wrote the file (it is shown as the
error of a failed run). See docs/git-ci.md for the format.
"""
from __future__ import annotations

import os
import re

import yaml

PIPELINE_FILES = (".kern/ci.yml", ".kern/ci.yaml")
MAX_FILE_BYTES = 256 * 1024
MAX_JOBS = 50
MAX_STEPS = 200
MAX_PATTERNS = 50
# Size budgets against amplification (YAML aliases, an env section repeated into every job/step):
MAX_VALUE_BYTES = 64 * 1024  # one text value
MAX_ENV_BYTES = 128 * 1024  # one env mapping, names and values together
MAX_DOC_BYTES = 2 * 1024 * 1024  # a parsed YAML document with every alias expanded
MAX_PIPELINE_BYTES = 4 * 1024 * 1024  # the normalized pipeline stored with a run

JOB_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
IMAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]{0,254}$")

TOP_KEYS = {"on", "image", "env", "timeout", "jobs"}
JOB_KEYS = {"image", "env", "needs", "if", "secrets", "steps", "artifacts", "timeout", "name", "release"}
STEP_KEYS = {"name", "run", "env", "timeout"}


class PipelineError(ValueError):
    pass


def limits() -> dict:
    """Timeouts in seconds, read from the environment every time (so they can be changed without a
    restart in tests)."""
    def num(name, default):
        try:
            v = float(os.environ.get(name, default))
        except ValueError:
            v = float(default)
        return v if v > 0 else float(default)

    return {
        "default": num("KERN_CI_DEFAULT_TIMEOUT_MIN", 30) * 60,
        "max": num("KERN_CI_MAX_TIMEOUT_MIN", 360) * 60,
    }


def default_image() -> str:
    img = os.environ.get("KERN_CI_DEFAULT_IMAGE", "").strip()
    return img if IMAGE_RE.match(img) else "debian:stable-slim"


# ------------------------------------------------------------------ globs
#
# Patterns come from pushed files, so they are matched without regular expressions: a pattern is
# compiled into a small NFA and the name is read once while tracking the set of live states
# (Thompson's construction). That is O(len(name) * len(pattern)) whatever the pattern looks like;
# a backtracking regex for "*a*a*a*a*b" takes exponential time on "aaaa...".

_ANY, _NOSLASH = "any", "noslash"  # character classes besides literals and [...] sets
_ONE, _OPT, _PLUS, _STAR, _DIRS = "one", "opt", "plus", "star", "dirs"  # how often an atom repeats


def _char_ok(cls, c: str) -> bool:
    if cls == _ANY:
        return True
    if cls == _NOSLASH:
        return c != "/"
    if isinstance(cls, str):
        return c == cls
    return c in cls  # frozenset of a [...] class


class Glob:
    """A compiled pattern; :meth:`match` is a full match of the whole name."""

    __slots__ = ("pattern", "trans", "eps", "accept")

    def __init__(self, pattern: str, atoms: list[tuple]):
        self.pattern = pattern
        self.trans: list[list[tuple]] = [[]]  # state -> [(char class, next state)]
        self.eps: list[list[int]] = [[]]  # state -> states reachable without reading a character
        cur = 0
        for cls, quant in atoms:
            nxt = self._state()
            if quant == _ONE:
                self.trans[cur].append((cls, nxt))
            elif quant == _OPT:
                self.trans[cur].append((cls, nxt))
                self.eps[cur].append(nxt)
            elif quant == _PLUS:
                self.trans[cur].append((cls, nxt))
                self.trans[nxt].append((cls, nxt))
            elif quant == _STAR:
                self.eps[cur].append(nxt)
                self.trans[nxt].append((cls, nxt))
            else:  # _DIRS, "**/": nothing, or anything that ends with a slash
                inside = self._state()
                self.eps[cur].append(nxt)
                self.trans[cur] += [(_ANY, inside), ("/", nxt)]
                self.trans[inside] += [(_ANY, inside), ("/", nxt)]
            cur = nxt
        self.accept = cur

    def _state(self) -> int:
        self.trans.append([])
        self.eps.append([])
        return len(self.trans) - 1

    def _closure(self, states: set[int]) -> set[int]:
        todo = list(states)
        while todo:
            for t in self.eps[todo.pop()]:
                if t not in states:
                    states.add(t)
                    todo.append(t)
        return states

    def _step(self, states: set[int], c: str) -> set[int]:
        return self._closure({t for s in states for cls, t in self.trans[s] if _char_ok(cls, c)})

    def match(self, name: str) -> bool:
        states = self._closure({0})
        for c in name:
            states = self._step(states, c)
            if not states:
                return False
        return self.accept in states

    def match_path(self, rel: str) -> bool:
        """True when the path, or any folder above it, matches (one pass over ``rel``)."""
        states = self._closure({0})
        for c in rel:
            if c == "/" and self.accept in states:
                return True
            states = self._step(states, c)
            if not states:
                return False
        return self.accept in states


def _compile_kern(pattern: str, *, path: bool) -> Glob:
    """Kern's own globs. Paths: ``*`` and ``?`` stay inside one folder, ``**`` crosses folders and
    ``**/`` is any number of folders. Refs (``path=False``): ``*`` matches anything, slashes included."""
    one = _NOSLASH if path else _ANY
    atoms, i = [], 0
    while i < len(pattern):
        if path and pattern.startswith("**/", i):
            atoms.append((_ANY, _DIRS))
            i += 3
        elif path and pattern.startswith("**", i):
            atoms.append((_ANY, _STAR))
            i += 2
        else:
            c = pattern[i]
            atoms.append((one, _STAR) if c == "*" else (one, _ONE) if c == "?" else (c, _ONE))
            i += 1
    return Glob(pattern, atoms)


_REQUANT = {(_ONE, "?"): _OPT, (_ONE, "+"): _PLUS, (_OPT, "+"): _STAR, (_PLUS, "?"): _STAR}


def _compile_github(pattern: str) -> Glob:
    """GitHub's filter pattern syntax (branches, tags, paths of ``on.push``): ``*`` is any run of
    characters except ``/``, ``**`` any run at all (``**/`` any number of folders), ``?`` makes the
    character before it optional, ``+`` lets it repeat, ``[...]`` is one character from a list or
    ranges (a-z, A-Z, 0-9), ``\\`` escapes the next character. A leading ``!`` is handled by the caller."""
    atoms: list[list] = []
    i, n = 0, len(pattern)
    while i < n:
        c = pattern[i]
        if pattern.startswith("**/", i):
            atoms.append([_ANY, _DIRS])
            i += 3
        elif pattern.startswith("**", i):
            atoms.append([_ANY, _STAR])
            i += 2
        elif c == "*":
            atoms.append([_NOSLASH, _STAR])
            i += 1
        elif c in "?+" and atoms:
            atoms[-1][1] = _REQUANT.get((atoms[-1][1], c), atoms[-1][1])  # "*?" or "a++" change nothing
            i += 1
        elif c == "\\" and i + 1 < n:
            atoms.append([pattern[i + 1], _ONE])
            i += 2
        elif c == "[" and (end := pattern.find("]", i + 2)) != -1:
            body, chars, j = pattern[i + 1:end], set(), 0
            while j < len(body):
                if j + 2 < len(body) and body[j + 1] == "-" and body[j].isalnum() and body[j + 2].isalnum() \
                        and body[j] <= body[j + 2]:
                    chars.update(chr(x) for x in range(ord(body[j]), ord(body[j + 2]) + 1))
                    j += 3
                else:
                    chars.add(body[j])
                    j += 1
            atoms.append([frozenset(chars), _ONE])
            i = end + 1
        else:
            atoms.append([c, _ONE])
            i += 1
    return Glob(pattern, [tuple(a) for a in atoms])


_CACHE: dict[tuple[str, str], Glob] = {}


def _cached(kind: str, pattern: str) -> Glob:
    key = (kind, pattern)
    g = _CACHE.get(key)
    if g is None:
        if len(_CACHE) > 2048:
            _CACHE.clear()
        g = _CACHE[key] = (_compile_github(pattern) if kind == "github"
                           else _compile_kern(pattern, path=kind == "path"))
    return g


def glob_regex(pattern: str) -> Glob:
    """Path glob (artifacts, release files): ``*`` and ``?`` stay inside one folder, ``**`` crosses
    folders. The result has ``.match(name)`` (whole name) like a compiled regex."""
    return _cached("path", pattern)


def github_glob(pattern: str) -> Glob:
    """A GitHub filter pattern (see :func:`_compile_github`), without its leading ``!``."""
    return _cached("github", pattern)


def matches_path(pattern: Glob, rel: str) -> bool:
    """True when the file, or any folder above it, matches (so ``dist`` collects ``dist/a/b``)."""
    return pattern.match_path(rel)


def ref_match(patterns: list[str], name: str) -> bool:
    """Branch/tag name against globs where ``*`` matches anything, slashes included."""
    return any(_cached("ref", p).match(name) for p in patterns)


# ------------------------------------------------------------- size budget


class BudgetExceeded(PipelineError):
    """The size budget ran out: the whole pipeline fails (never just one job)."""


class Budget:
    """Counts bytes as a pipeline is built and raises BudgetExceeded once ``limit`` is passed, before
    the next piece is even allocated."""

    def __init__(self, limit: int = MAX_PIPELINE_BYTES, what: str = "The pipeline"):
        self.limit, self.used, self.what = limit, 0, what

    def add(self, n: int):
        self.used += n
        if self.used > self.limit:
            raise BudgetExceeded(f"{self.what} is too large once expanded (more than {self.limit // (1024 * 1024)} MB); "
                                f"YAML aliases or a large env section repeated into every job and step add up.")


def check_size(obj, budget: Budget, *, max_value: int = MAX_VALUE_BYTES):
    """Walk ``obj`` (dicts, lists, scalars) without recursion and charge every node to ``budget``.
    Shared objects (YAML aliases) are counted every time they are referenced, which is what they
    cost once expanded; the walk stops as soon as the budget is used up, so it is cheap even for a
    "billion laughs" document. Text values longer than ``max_value`` are refused."""
    stack = [obj]
    while stack:
        x = stack.pop()
        budget.add(16)
        if isinstance(x, str):
            if len(x) > max_value:
                raise PipelineError(f"A value is longer than {max_value // 1024} KB: {x[:40]!r}...")
            budget.add(len(x))
        elif isinstance(x, dict):
            for k, v in x.items():
                stack.append(k)
                stack.append(v)
        elif isinstance(x, (list, tuple)):
            stack.extend(x)


class _NoAliasLoader(yaml.SafeLoader):
    """``.kern/ci.yml`` is Kern's own format: anchors and aliases (and ``<<`` merges of them) are refused,
    so a small file can never stand for a huge one."""

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            event = self.peek_event()
            raise yaml.composer.ComposerError(None, None, "YAML aliases (*name) are not supported in .kern/ci.yml",
                                              event.start_mark)
        return super().compose_node(parent, index)


def load_yaml(text: str, *, aliases: bool):
    """YAML text → Python data; YAML problems, aliases (unless allowed) and absurd nesting become
    PipelineError."""
    try:
        return yaml.load(text, Loader=yaml.SafeLoader if aliases else _NoAliasLoader)  # noqa: S506 (safe loaders)
    except RecursionError:
        raise PipelineError("The file is nested too deeply.")
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" (line {mark.line + 1}, column {mark.column + 1})" if mark else ""
        problem = getattr(e, "problem", None) or "invalid YAML"
        raise PipelineError(f"Invalid YAML{where}: {problem}.")


# ---------------------------------------------------------------- parsing


def _str_list(v, where, *, allow_empty=True, maxlen=200) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v):
        raise PipelineError(f"{where} must be a list of non-empty strings.")
    if len(v) > MAX_PATTERNS:
        raise PipelineError(f"{where} may have at most {MAX_PATTERNS} entries.")
    out = []
    for x in v:
        x = x.strip()
        if len(x) > maxlen or "\0" in x or "\n" in x:
            raise PipelineError(f"{where}: invalid entry {x[:40]!r}.")
        out.append(x)
    if not out and not allow_empty:
        raise PipelineError(f"{where} must not be empty.")
    return out


def _env(v, where) -> dict[str, str]:
    if v is None:
        return {}
    if not isinstance(v, dict):
        raise PipelineError(f"{where} must be a mapping of NAME: value.")
    out, size = {}, 0
    for k, val in v.items():
        k = str(k)
        if not ENV_RE.match(k):
            raise PipelineError(f"{where}: {k!r} is not a valid variable name.")
        if k.startswith("KERN_"):
            raise PipelineError(f"{where}: {k} is reserved (KERN_* variables are set by Kern).")
        if isinstance(val, (dict, list)):
            raise PipelineError(f"{where}.{k} must be a single value.")
        out[k] = "" if val is None else ("true" if val is True else "false" if val is False else str(val))
        size += len(k) + len(out[k])
        if len(out[k]) > MAX_VALUE_BYTES or size > MAX_ENV_BYTES:
            raise PipelineError(f"{where} is too large (at most {MAX_VALUE_BYTES // 1024} KB per value and "
                                f"{MAX_ENV_BYTES // 1024} KB in all).")
    return out


def _timeout(v, where):
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
        raise PipelineError(f"{where} must be a positive number of minutes.")
    return float(v)


def _image(v, where):
    if v is None:
        return None
    if not isinstance(v, str) or not IMAGE_RE.match(v.strip()):
        raise PipelineError(f"{where} is not a valid image name.")
    return v.strip()


def _unknown(d: dict, allowed: set, where: str):
    for k in d:
        if k not in allowed:
            raise PipelineError(f"{where}: unknown key {str(k)!r} (allowed: {', '.join(sorted(allowed))}).")


def _parse_on(v) -> dict:
    on = {"push": {"branches": ["*"], "tags": []}, "manual": True}
    if v is None:
        return on
    if isinstance(v, str):
        v = [v]
    if isinstance(v, list):
        names = _str_list(v, "on")
        for n in names:
            if n not in ("push", "manual"):
                raise PipelineError(f"on: unknown trigger {n!r} (use push or manual).")
        on["push"] = on["push"] if "push" in names else None
        on["manual"] = "manual" in names
        return on
    if not isinstance(v, dict):
        raise PipelineError("on must be a mapping (push, manual).")
    _unknown(v, {"push", "manual"}, "on")
    if "manual" in v:
        if not isinstance(v["manual"], bool):
            raise PipelineError("on.manual must be true or false.")
        on["manual"] = v["manual"]
    if "push" in v:
        p = v["push"]
        if p is False:
            on["push"] = None
        elif p is None or p is True:
            pass
        elif isinstance(p, dict):
            _unknown(p, {"branches", "tags"}, "on.push")
            branches = _str_list(p.get("branches"), "on.push.branches") if "branches" in p else ["*"]
            tags = _str_list(p.get("tags"), "on.push.tags")
            on["push"] = {"branches": branches, "tags": tags}
        else:
            raise PipelineError("on.push must be a mapping with branches and tags.")
    return on


def _parse_if(v, where):
    if v is None:
        return None
    if not isinstance(v, dict) or not v:
        raise PipelineError(f"{where} must be a mapping like {{branch: main}} or {{tag: \"v*\"}}.")
    _unknown(v, {"branch", "tag"}, where)
    cond = {k: _str_list(v[k], f"{where}.{k}", allow_empty=False) for k in ("branch", "tag") if k in v}
    return cond


def _parse_step(s, where, idx) -> dict:
    where = f"{where}.steps[{idx}]"
    if isinstance(s, str):
        s = {"run": s}
    if not isinstance(s, dict):
        raise PipelineError(f"{where} must be a mapping with a run command.")
    _unknown(s, STEP_KEYS, where)
    run = s.get("run")
    if not isinstance(run, str) or not run.strip():
        raise PipelineError(f"{where} needs a non-empty run command.")
    if len(run) > 64 * 1024 or "\0" in run:
        raise PipelineError(f"{where}.run is too long.")
    name = s.get("name")
    if name is not None and not isinstance(name, str):
        raise PipelineError(f"{where}.name must be text.")
    name = (name or run.strip().splitlines()[0])[:120]
    return {"name": name, "run": run, "env": _env(s.get("env"), f"{where}.env"),
            "timeout": _timeout(s.get("timeout"), f"{where}.timeout")}


def parse(text: str | bytes) -> dict:
    """Pipeline YAML → normalized dict (see docs). Raises PipelineError."""
    if isinstance(text, bytes):
        if len(text) > MAX_FILE_BYTES:
            raise PipelineError("The pipeline file is larger than 256 KB.")
        try:
            text = text.decode("utf-8")
        except UnicodeDecodeError:
            raise PipelineError("The pipeline file is not valid UTF-8.")
    if len(text) > MAX_FILE_BYTES:
        raise PipelineError("The pipeline file is larger than 256 KB.")
    raw = load_yaml(text, aliases=False)
    check_size(raw, Budget(MAX_DOC_BYTES, "The pipeline file"))
    if not isinstance(raw, dict):
        raise PipelineError("The pipeline file must be a mapping with a jobs section.")
    # YAML 1.1 reads a bare `on:` key as the boolean true.
    if True in raw and "on" not in raw:
        raw["on"] = raw.pop(True)
    for k in raw:
        if not isinstance(k, str):
            raise PipelineError(f"Unexpected key {k!r}.")
    _unknown(raw, TOP_KEYS, "pipeline")

    top_image = _image(raw.get("image"), "image")
    top_env = _env(raw.get("env"), "env")
    top_timeout = _timeout(raw.get("timeout"), "timeout")
    jobs_raw = raw.get("jobs")
    if not isinstance(jobs_raw, dict) or not jobs_raw:
        raise PipelineError("jobs must be a mapping with at least one job.")
    if len(jobs_raw) > MAX_JOBS:
        raise PipelineError(f"At most {MAX_JOBS} jobs are allowed.")

    jobs, names = [], [str(n) for n in jobs_raw]
    for name, j in jobs_raw.items():
        name = str(name)
        where = f"jobs.{name}"
        if not JOB_RE.match(name):
            raise PipelineError(f"{where}: job names use letters, digits, dots, dashes and underscores (max 64).")
        if not isinstance(j, dict):
            raise PipelineError(f"{where} must be a mapping with steps.")
        _unknown(j, JOB_KEYS, where)
        steps_raw = j.get("steps")
        if not isinstance(steps_raw, list) or not steps_raw:
            raise PipelineError(f"{where}.steps must be a list with at least one step.")
        if len(steps_raw) > MAX_STEPS:
            raise PipelineError(f"{where}: at most {MAX_STEPS} steps are allowed.")
        needs = _str_list(j.get("needs"), f"{where}.needs")
        for n in needs:
            if n not in names:
                raise PipelineError(f"{where}.needs: there is no job named {n!r}.")
            if n == name:
                raise PipelineError(f"{where} cannot need itself.")
        secrets = _str_list(j.get("secrets"), f"{where}.secrets")
        for s in secrets:
            if not ENV_RE.match(s):
                raise PipelineError(f"{where}.secrets: {s!r} is not a valid secret name.")
        jobs.append({
            "name": name,
            "title": str(j["name"])[:120] if j.get("name") else name,
            "image": _image(j.get("image"), f"{where}.image") or top_image,
            "env": top_env | _env(j.get("env"), f"{where}.env"),
            "needs": list(dict.fromkeys(needs)),
            "if": _parse_if(j.get("if"), f"{where}.if"),
            "secrets": list(dict.fromkeys(secrets)),
            "steps": [_parse_step(s, where, i) for i, s in enumerate(steps_raw)],
            "artifacts": _str_list(j.get("artifacts"), f"{where}.artifacts"),
            "timeout": _timeout(j.get("timeout"), f"{where}.timeout") or top_timeout,
            "release": _release_flag(j.get("release"), f"{where}.release"),
        })
    _check_cycles(jobs)
    out = {"on": _parse_on(raw.get("on")), "jobs": jobs}
    check_size(out, Budget())
    return out


def _release_flag(v, where) -> bool:
    """``release: true``: on a tag run, attach this job's artifacts to the tag's release."""
    if v is None:
        return False
    if not isinstance(v, bool):
        raise PipelineError(f"{where}: use true or false.")
    return v


def _check_cycles(jobs: list[dict]):
    needs = {j["name"]: j["needs"] for j in jobs}
    state: dict[str, int] = {}

    def visit(n, path):
        if state.get(n) == 2:
            return
        if state.get(n) == 1:
            cyc = " -> ".join(path[path.index(n):] + [n])
            raise PipelineError(f"Jobs depend on each other in a circle: {cyc}.")
        state[n] = 1
        for m in needs[n]:
            visit(m, path + [n])
        state[n] = 2

    for n in needs:
        visit(n, [])


def order(jobs: list[dict]) -> list[dict]:
    """Jobs in a runnable order: dependencies first, otherwise as written."""
    done, out, pending = set(), [], list(jobs)
    while pending:
        for j in pending:
            if all(n in done for n in j["needs"]):
                out.append(j)
                done.add(j["name"])
                pending.remove(j)
                break
        else:  # unreachable after _check_cycles
            raise PipelineError("Jobs depend on each other in a circle.")
    return out


# ------------------------------------------------------------- triggering


def push_matches(pipeline: dict, branch: str | None, tag: str | None) -> bool:
    push = pipeline["on"]["push"]
    if not push:
        return False
    if branch is not None:
        return ref_match(push["branches"], branch)
    if tag is not None:
        return ref_match(push["tags"], tag)
    return False


def job_enabled(job: dict, branch: str | None, tag: str | None) -> bool:
    cond = job.get("if")
    if not cond:
        return True
    if branch is not None and "branch" in cond and ref_match(cond["branch"], branch):
        return True
    return tag is not None and "tag" in cond and ref_match(cond["tag"], tag)

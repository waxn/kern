"""Kern CI: running GitHub Actions workflows (``.github/workflows/*.yml``).

A repository without a ``.kern/ci.yml`` can keep its GitHub workflows: :func:`select` translates the
ones whose ``on`` matches a push or manual run into the normalized pipeline dict of
:mod:`notes.ci_pipeline`, so the rest of CI (runs, jobs, logs, artifacts, releases) is unchanged.

The translation compiles to plain shell: ``env`` and ``working-directory`` become a prelude of each
step, ``${{ github.* }}`` / ``${{ secrets.X }}`` / ``${{ env.X }}`` become shell variables, and
``$GITHUB_ENV`` / ``$GITHUB_PATH`` are carried from step to step by that prelude. ``if:`` conditions
are evaluated by Kern when the job (or step) is reached (:func:`evaluate`). A few well-known actions
are understood (checkout, upload-artifact, action-gh-release, setup-*); anything else is an error with
a message, never silently ignored. See docs/git-ci.md for the supported subset.
"""
from __future__ import annotations

import hashlib
import os
import re
import shlex

from . import ci_image as img
from . import ci_pipeline as pl
from .ci_pipeline import PipelineError

WORKFLOW_DIR = ".github/workflows"
MAX_WORKFLOWS = 50  # files read per commit; the rest are listed in a notice job (ci._workflows)

TOP_KEYS = {"name", "run-name", "on", "env", "defaults", "jobs", "permissions", "concurrency"}
JOB_KEYS = {"name", "runs-on", "needs", "if", "env", "defaults", "steps", "timeout-minutes", "container", "services",
            "permissions", "concurrency", "environment"}
STEP_KEYS = {"id", "name", "run", "uses", "with", "env", "if", "working-directory", "shell", "timeout-minutes"}
CONTAINER_KEYS = {"image", "env"}
SERVICE_KEYS = {"image", "env", "options", "ports"}
CALLER_KEYS = {"name", "uses", "needs", "if", "secrets", "permissions", "concurrency"}
SERVICE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,62}$")
HEALTH_FLAGS = {"--health-cmd": "cmd", "--health-interval": "interval", "--health-timeout": "timeout",
                "--health-retries": "retries", "--health-start-period": "start_period"}
PUSH_KEYS = {"branches", "branches-ignore", "tags", "tags-ignore", "paths", "paths-ignore"}
GH_JOB_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]{0,99}$")
EXPR_RE = re.compile(r"\$\{\{(.*?)\}\}", re.S)

# github.<name> → the variable Kern sets for it (see ci._kern_env).
GITHUB_VARS = {
    "ref": "GITHUB_REF", "ref_name": "GITHUB_REF_NAME", "ref_type": "GITHUB_REF_TYPE", "sha": "GITHUB_SHA",
    "repository": "GITHUB_REPOSITORY", "workspace": "GITHUB_WORKSPACE", "event_name": "GITHUB_EVENT_NAME",
    "run_id": "GITHUB_RUN_ID", "run_number": "GITHUB_RUN_NUMBER", "run_attempt": "GITHUB_RUN_ATTEMPT",
    "actor": "GITHUB_ACTOR", "triggering_actor": "GITHUB_ACTOR", "job": "GITHUB_JOB",
    "workflow": "GITHUB_WORKFLOW", "server_url": "GITHUB_SERVER_URL",
}
RUNNER_VARS = {"temp": "RUNNER_TEMP", "os": "RUNNER_OS", "arch": "RUNNER_ARCH"}

# Actions that need nothing from Kern: the step only notes that it was skipped.
NOOP_ACTIONS = {
    "actions/checkout": "the commit is already checked out (without a .git folder)",
    "actions/cache": "Kern CI has no cache",
    "actions/setup-node": "the job's image must provide the tool",
    "actions/setup-python": "the job's image must provide the tool",
    "actions/setup-dotnet": "the job's image must provide the tool",
    "gradle/actions/setup-gradle": "the job's image must provide the tool",
    "gradle/gradle-build-action": "the job's image must provide the tool",
}
JAVA_ACTION = "actions/setup-java"  # installed for real: see _setup_java
GO_ACTION = "actions/setup-go"  # installed for real: see _setup_go
JAVA_DISTRIBUTIONS = {"temurin", "adopt", "adopt-hotspot", "zulu", "liberica", "microsoft", "corretto", "semeru",
                      "oracle", "dragonwell", "sapmachine", "graalvm", "jetbrains"}
UPLOAD_ACTIONS = {"actions/upload-artifact"}
RELEASE_ACTIONS = {"softprops/action-gh-release"}


def default_image() -> str:
    img = os.environ.get("KERN_CI_GHA_IMAGE", "").strip()
    return img if pl.IMAGE_RE.match(img) else "catthehacker/ubuntu:act-latest"


# ------------------------------------------------------------ expressions


_TOKEN_RE = re.compile(r"""\s*(?:
    (?P<str>'(?:[^']|'')*')
  | (?P<num>-?\d+(?:\.\d+)?)
  | (?P<op>==|!=|&&|\|\||<=|>=|[!()<>,])
  | (?P<ident>[A-Za-z_][A-Za-z0-9_-]*(?:\.[A-Za-z_*][A-Za-z0-9_-]*)*)
)""", re.X)

FUNCS = {"startswith": 2, "endswith": 2, "contains": 2, "format": -1, "success": 0, "always": 0, "failure": 0,
         "cancelled": 0}  # -1: one or more arguments
STATUS_FUNCS = {"success", "always", "failure", "cancelled"}
JOB_ONLY_FUNCS = {"failure", "cancelled"}  # a step only runs while every step before it succeeded


def _tokens(src: str) -> list[tuple[str, str]]:
    out, i = [], 0
    while i < len(src):
        if src[i:].strip() == "":
            break
        m = _TOKEN_RE.match(src, i)
        if not m or m.end() == i:
            raise PipelineError(f"cannot read the expression {src.strip()!r} near {src[i:].strip()[:20]!r}.")
        kind = m.lastgroup
        out.append((kind, m.group(kind)))
        i = m.end()
    return out


class _Parser:
    """Recursive descent over a small subset of GitHub's expression language. Produces a tuple tree:
    ("lit", v) | ("ctx", "github.ref") | ("not", x) | ("and"/"or", a, b) | ("cmp", op, a, b) | ("call", f, args)."""

    def __init__(self, src: str):
        self.src = src
        self.t = _tokens(src)
        self.i = 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else (None, None)

    def take(self, val=None):
        tok = self.peek()
        if tok[0] is None or (val is not None and tok[1] != val):
            raise PipelineError(f"cannot read the expression {self.src.strip()!r}" + (f" (expected {val!r})." if val else "."))
        self.i += 1
        return tok

    def parse(self):
        node = self.or_()
        if self.i != len(self.t):
            raise PipelineError(f"cannot read the expression {self.src.strip()!r} near {self.t[self.i][1]!r}.")
        return node

    def or_(self):
        a = self.and_()
        while self.peek()[1] == "||":
            self.take()
            a = ("or", a, self.and_())
        return a

    def and_(self):
        a = self.cmp()
        while self.peek()[1] == "&&":
            self.take()
            a = ("and", a, self.cmp())
        return a

    def cmp(self):
        a = self.unary()
        if self.peek()[1] in ("==", "!=", "<", ">", "<=", ">="):
            op = self.take()[1]
            a = ("cmp", op, a, self.unary())
        return a

    def unary(self):
        if self.peek()[1] == "!":
            self.take()
            return ("not", self.unary())
        return self.atom()

    def atom(self):
        kind, val = self.take()
        if val == "(" and kind == "op":
            node = self.or_()
            self.take(")")
            return node
        if kind == "str":
            return ("lit", val[1:-1].replace("''", "'"))
        if kind == "num":
            return ("lit", float(val))
        if kind == "ident":
            low = val.lower()
            if low in ("true", "false"):
                return ("lit", low == "true")
            if low == "null":
                return ("lit", None)
            if self.peek()[1] == "(":
                if low not in FUNCS:
                    raise PipelineError(f"the function {val}() is not supported (supported: startsWith, endsWith, "
                                        f"contains, format, success, always, and in a job's if also failure, "
                                        f"cancelled).")
                self.take("(")
                args = []
                if self.peek()[1] != ")":
                    args.append(self.or_())
                    while self.peek()[1] == ",":
                        self.take()
                        args.append(self.or_())
                self.take(")")
                if FUNCS[low] < 0 and not args:
                    raise PipelineError(f"{val}() takes at least one argument.")
                if FUNCS[low] >= 0 and len(args) != FUNCS[low]:
                    raise PipelineError(f"{val}() takes {FUNCS[low]} argument(s).")
                return ("call", low, args)
            return ("ctx", val)
        raise PipelineError(f"cannot read the expression {self.src.strip()!r} near {val!r}.")


def _strip_wrapper(expr: str) -> str:
    s = expr.strip()
    m = re.fullmatch(r"\$\{\{(.*)\}\}", s, re.S)
    return m.group(1) if m else s


def _status_calls(node) -> set[str]:
    """The status functions (success(), always(), failure(), cancelled()) an expression calls."""
    found, stack = set(), [node]
    while stack:
        n = stack.pop()
        if n[0] == "call" and n[1] in STATUS_FUNCS:
            found.add(n[1])
        for child in n[1:]:
            if isinstance(child, tuple):
                stack.append(child)
            elif isinstance(child, list):
                stack.extend(child)
    return found


def _check_ctx(node, allowed: set[str], where: str):
    if node[0] == "ctx":
        head, _, rest = node[1].partition(".")
        if head == "github" and rest in GITHUB_VARS:
            return
        if head in ("secrets", "env") and head in allowed and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", rest):
            return
        raise PipelineError(f"{where}: {node[1]!r} is not supported in expressions (use github.ref, github.ref_name, "
                            f"github.ref_type, github.event_name, github.sha" +
                            (", secrets.NAME" if "secrets" in allowed else "") +
                            (", env.NAME" if "env" in allowed else "") + ").")
    for child in node[1:]:
        if isinstance(child, tuple):
            _check_ctx(child, allowed, where)
        elif isinstance(child, list):
            for c in child:
                _check_ctx(c, allowed, where)


def _check_if(v, where: str, *, step: bool) -> str | None:
    if v is None:
        return None
    if isinstance(v, bool):
        return "true" if v else "false"
    if not isinstance(v, str) or not v.strip():
        raise PipelineError(f"{where} must be an expression.")
    expr = _strip_wrapper(v)
    if len(expr) > 4096:
        raise PipelineError(f"{where} is too long.")
    try:
        node = _Parser(expr).parse()
    except PipelineError as e:
        raise PipelineError(f"{where}: {e}")
    except RecursionError:
        raise PipelineError(f"{where} is nested too deeply.")
    _check_ctx(node, {"secrets", "env"} if step else set(), where)
    if step and (_status_calls(node) & JOB_ONLY_FUNCS):
        raise PipelineError(f"{where}: failure() and cancelled() are only supported in a job's if (Kern stops a job "
                            f"at its first failing step).")
    return expr


def _num(v):
    if v is None:
        return 0.0
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, float):
        return v
    try:
        return float(str(v).strip() or 0)
    except ValueError:
        return float("nan")


def _str(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() else str(v)
    return str(v)


def _truthy(v) -> bool:
    if isinstance(v, float):
        return v != 0
    return bool(v)


def _eval(node, ctx: dict):
    kind = node[0]
    if kind == "lit":
        return node[1]
    if kind == "ctx":
        head, _, rest = node[1].partition(".")
        return (ctx.get(head) or {}).get(rest, "")
    if kind == "not":
        return not _truthy(_eval(node[1], ctx))
    if kind == "and":
        a = _eval(node[1], ctx)
        return _eval(node[2], ctx) if _truthy(a) else a
    if kind == "or":
        a = _eval(node[1], ctx)
        return a if _truthy(a) else _eval(node[2], ctx)
    if kind == "cmp":
        op, a, b = node[1], _eval(node[2], ctx), _eval(node[3], ctx)
        if isinstance(a, str) and isinstance(b, str):
            a, b = a.lower(), b.lower()  # GitHub compares strings ignoring case
        elif type(a) is not type(b):
            a, b = _num(a), _num(b)
        try:
            return {"==": a == b, "!=": a != b, "<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[op]
        except TypeError:
            return False
    if kind == "call":
        f, args = node[1], [_eval(a, ctx) for a in node[2]]
        if f in STATUS_FUNCS:
            # Jobs: the results of the jobs they need (see job_condition); steps are only reached while
            # every step before them succeeded, so success() and always() are true there.
            status = ctx.get("status") or {}
            return bool(status.get(f, f in ("success", "always")))
        if f == "format":
            return _format(_str(args[0]), [_str(a) for a in args[1:]])
        a, b = _str(args[0]).lower(), _str(args[1]).lower()
        return {"startswith": a.startswith(b), "endswith": a.endswith(b), "contains": b in a}[f]
    raise PipelineError("invalid expression")


def _format(template: str, args: list[str]) -> str:
    """GitHub's format(): ``{N}`` is the N-th argument after the template, ``{{`` and ``}}`` are braces."""
    out, i, n = [], 0, len(template)
    while i < n:
        c = template[i]
        if c in "{}" and template[i + 1:i + 2] == c:
            out.append(c)
            i += 2
            continue
        if c == "{":
            m = re.match(r"\{(\d+)\}", template[i:])
            if not m:
                raise PipelineError(f"format(): cannot read {template!r}.")
            k = int(m.group(1))
            if k >= len(args):
                raise PipelineError(f"format(): {{{k}}} has no argument.")
            out.append(args[k])
            i += m.end()
            continue
        if c == "}":
            raise PipelineError(f"format(): cannot read {template!r}.")
        out.append(c)
        i += 1
    return "".join(out)


def value(expr: str, ctx: dict) -> str:
    """Text of a (validated) expression used inside a value: env, run or working-directory."""
    return _str(_eval(_Parser(expr).parse(), ctx))


def render(text: str, ctx: dict) -> str:
    """A value with ``${{ ... }}`` in it (as written in a workflow's env), worked out with ``ctx``."""
    return EXPR_RE.sub(lambda m: value(m.group(1).strip(), ctx), text)


def step_context(ctx: dict, step: dict) -> dict:
    """``ctx`` plus the ``env`` a step's condition sees: the workflow's, the job's and the step's own env
    (values written to $GITHUB_ENV by earlier steps are not known before the job runs)."""
    raw = step.get("env_ctx")
    if not raw:
        return ctx
    return ctx | {"env": {k: render(v, ctx) for k, v in raw.items()}}


def evaluate(expr: str | None, ctx: dict) -> bool:
    """Truth of a (validated) ``if:`` expression. ``ctx`` is {"github": {...}, "secrets": {...}} and,
    for a job's condition, "status": {success, failure, cancelled, always}."""
    if expr is None:
        return True
    return _truthy(_eval(_Parser(expr).parse(), ctx))


def job_condition(expr: str | None, ctx: dict, needs: dict[str, str]) -> bool:
    """Should a job start, given its ``if:`` and the results of the jobs it needs (directly or not):
    {job name: "success" | "failed" | "error" | "skipped" | "cancelled"}. As on GitHub, a condition
    without a status function means ``success() && (...)``: every needed job must have succeeded.
    ``always()`` runs it whatever happened, ``failure()`` when a needed job failed. The run itself is
    never cancelled here: once a run is cancelled, no further job starts."""
    failed = any(r in ("failed", "error") for r in needs.values())
    ok = all(r == "success" for r in needs.values())
    status = {"success": ok, "failure": failed, "cancelled": False, "always": True}
    node = _Parser(expr).parse() if expr is not None else None
    if node is None or not _status_calls(node):
        if not ok:
            return False
        return node is None or _truthy(_eval(node, ctx))
    return _truthy(_eval(node, ctx | {"status": status}))


def uses_status(expr: str | None) -> bool:
    """True when a job condition decides for itself what failed needs mean (always(), failure(), ...)."""
    return expr is not None and bool(_status_calls(_Parser(expr).parse()))


# ------------------------------------------------------- shell rendering


def _shell_var(ref: str, secrets: set[str], where: str) -> str:
    head, _, rest = ref.partition(".")
    if head == "github" and rest in GITHUB_VARS:
        return GITHUB_VARS[rest]
    if head == "runner" and rest in RUNNER_VARS:
        return RUNNER_VARS[rest]
    if head in ("secrets", "env") and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", rest):
        if head == "secrets" and rest != "GITHUB_TOKEN":
            secrets.add(rest)
        return rest
    raise PipelineError(f"{where}: ${{{{ {ref} }}}} is not supported (use github.*, runner.temp, secrets.NAME "
                        f"or env.NAME).")


def _expr_var(expr: str, secrets: set[str], exprs: dict, where: str) -> str:
    """A whole expression (``github.ref_type == 'tag' && github.ref_name || format(...)``): checked now,
    worked out by Kern when the job starts (:func:`value`) and handed to the step as an environment
    variable, so its text never becomes part of the script. Returns that variable's name."""
    if len(expr) > 4096:
        raise PipelineError(f"{where}: the expression is too long.")
    try:
        node = _Parser(expr).parse()
    except PipelineError as e:
        raise PipelineError(f"{where}: {e}")
    except RecursionError:
        raise PipelineError(f"{where}: the expression is nested too deeply.")
    _check_ctx(node, {"secrets"}, where)
    if _status_calls(node):
        raise PipelineError(f"{where}: success(), always(), failure() and cancelled() only belong in if.")
    secrets.update(n for n in re.findall(r"\bsecrets\.([A-Za-z_][A-Za-z0-9_]*)", expr) if n != "GITHUB_TOKEN")
    for name, e in exprs.items():
        if e == expr:
            return name
    name = f"KERN_EXPR_{len(exprs) + 1}"
    exprs[name] = expr
    return name


def _substitute(text: str, secrets: set[str], where: str, *, quoted: bool, exprs: dict) -> str:
    """``${{ ref }}`` → ``${VAR}``. With ``quoted`` the literal parts are escaped for a double-quoted
    shell string (environment values); in ``run`` scripts they are left as written. Any other
    expression becomes ``${KERN_EXPR_n}``, recorded in ``exprs`` (see :func:`_expr_var`)."""
    out, pos = [], 0
    for m in EXPR_RE.finditer(text):
        lit = text[pos:m.start()]
        out.append(_dq(lit) if quoted else lit)
        ref = m.group(1).strip()
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*\.[A-Za-z_][A-Za-z0-9_-]*", ref):
            out.append("${" + _shell_var(ref, secrets, where) + "}")
        else:
            out.append("${" + _expr_var(ref, secrets, exprs, where) + "}")
        pos = m.end()
    tail = text[pos:]
    out.append(_dq(tail) if quoted else tail)
    return "".join(out)


def _dq(s: str) -> str:
    return re.sub(r'([\\"$`])', r"\\\1", s)


def _sq(s: str) -> str:
    return "'" + s.replace("'", "'\"'\"'") + "'"


def _cond_str(v) -> str:
    """An env value as the ``env`` context of a condition sees it (before ``${{ }}`` is worked out)."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (dict, list)):
        raise PipelineError("an env value must be a single value.")
    return str(v)


def _env_ctx(cond: str | None, base: dict, own, secrets: set[str], where: str) -> dict | None:
    """The env a step's condition reads (only when it reads env), each value checked now."""
    if not cond or not re.search(r"\benv\.", cond):
        return None
    out = base | {k: _cond_str(v) for k, v in _env_map(own, f"{where}.env").items()}
    for k, v in out.items():
        _substitute(v, secrets, f"{where}.env.{k}", quoted=True, exprs={})  # same checks as the env itself
    return out


def _env_exports(env: dict, secrets: set[str], where: str, exprs: dict) -> list[str]:
    """``export NAME="value"`` lines. Sizes are checked before anything is built (see _env_map)."""
    lines = []
    for k, v in env.items():
        if v is None:
            v = ""
        elif isinstance(v, bool):
            v = "true" if v else "false"
        elif isinstance(v, (dict, list)):
            raise PipelineError(f"{where}.{k} must be a single value.")
        v = str(v)
        lines.append(f'export {k}="{_substitute(v, secrets, f"{where}.{k}", quoted=True, exprs=exprs)}"')
    return lines


# Runs before every step: GitHub's workspace and temp folder, then whatever earlier steps wrote to
# $GITHUB_ENV (NAME=value or NAME<<DELIMITER blocks) and $GITHUB_PATH.
PRELUDE = r"""export GITHUB_WORKSPACE="$(pwd)"
export RUNNER_TEMP="${GITHUB_WORKSPACE%/*}/.kern-gha"
mkdir -p "$RUNNER_TEMP" 2>/dev/null || { RUNNER_TEMP="${TMPDIR:-/tmp}/kern-gha-$KERN_RUN_ID"; mkdir -p "$RUNNER_TEMP"; }
# As on GitHub's runners: an Android SDK folder (the Android Gradle plugin downloads what a build needs
# into it once the licenses are accepted), unless the image has one.
export ANDROID_HOME="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$RUNNER_TEMP/android-sdk}}"
export ANDROID_SDK_ROOT="${ANDROID_SDK_ROOT:-$ANDROID_HOME}"
mkdir -p "$ANDROID_HOME" 2>/dev/null || true
export GITHUB_ENV="$RUNNER_TEMP/env" GITHUB_PATH="$RUNNER_TEMP/path" GITHUB_OUTPUT="$RUNNER_TEMP/output" GITHUB_STEP_SUMMARY="$RUNNER_TEMP/summary" GITHUB_STATE="$RUNNER_TEMP/state"
touch "$GITHUB_ENV" "$GITHUB_PATH" "$GITHUB_OUTPUT" "$GITHUB_STEP_SUMMARY" "$GITHUB_STATE"
__kd=; __kn=; __kv=; __kf=
while IFS= read -r __kl || [ -n "$__kl" ]; do
  if [ -n "$__kd" ]; then
    if [ "$__kl" = "$__kd" ]; then export "$__kn=$__kv"; __kd=
    elif [ -n "$__kf" ]; then __kv="$__kv
$__kl"
    else __kv="$__kl"; __kf=1; fi
  else
    case "$__kl" in
      *"<<"*) __kn="${__kl%%<<*}"; __kd="${__kl#*<<}"; __kv=; __kf= ;;
      *=*) export "${__kl%%=*}=${__kl#*=}" ;;
    esac
  fi
done < "$GITHUB_ENV"
while IFS= read -r __kl || [ -n "$__kl" ]; do if [ -n "$__kl" ]; then PATH="$__kl:$PATH"; fi; done < "$GITHUB_PATH"
export PATH
unset __kd __kn __kv __kf __kl
"""


# Installs the JDK a setup-java step asks for (Eclipse Temurin, from adoptium.net) into the job's temp
# folder and hands JAVA_HOME and its bin folder to the later steps through $GITHUB_ENV / $GITHUB_PATH.
SETUP_JAVA = r"""case "$(uname -m)" in
  x86_64|amd64) __ka=x64 ;;
  aarch64|arm64) __ka=aarch64 ;;
  *) echo "[kern-ci] setup-java: no JDK download for $(uname -m)"; exit 1 ;;
esac
__kj="$RUNNER_TEMP/jdk-$KERN_JAVA_VERSION"
__ku="https://api.adoptium.net/v3/binary/latest/$KERN_JAVA_VERSION/ga/linux/$__ka/jdk/hotspot/normal/eclipse"
echo "[kern-ci] setup-java: downloading Temurin JDK $KERN_JAVA_VERSION ($__ka)"
mkdir -p "$__kj"
if command -v curl >/dev/null 2>&1; then curl -fsSL --retry 3 -o "$RUNNER_TEMP/jdk.tar.gz" "$__ku"
elif command -v wget >/dev/null 2>&1; then wget -q -O "$RUNNER_TEMP/jdk.tar.gz" "$__ku"
else echo "[kern-ci] setup-java: the image has neither curl nor wget"; exit 1; fi
tar -xzf "$RUNNER_TEMP/jdk.tar.gz" -C "$__kj" --strip-components=1
rm -f "$RUNNER_TEMP/jdk.tar.gz"
echo "JAVA_HOME=$__kj" >> "$GITHUB_ENV"
echo "JAVA_HOME_${KERN_JAVA_VERSION}_$(echo "$__ka" | tr a-z A-Z)=$__kj" >> "$GITHUB_ENV"
echo "$__kj/bin" >> "$GITHUB_PATH"
"$__kj/bin/java" -version
"""


# Installs the Go a setup-go step asks for (from go.dev) into the job's temp folder; its bin folder and
# GOPATH/bin reach the later steps through $GITHUB_PATH. KERN_GO_SPEC: stable, oldstable, 1.22, 1.22.x
# or 1.22.3; KERN_GO_FILE instead: a go.mod (or go.work) whose go line gives it.
SETUP_GO = r"""case "$(uname -m)" in
  x86_64|amd64) __ka=amd64 ;;
  aarch64|arm64) __ka=arm64 ;;
  *) echo "[kern-ci] setup-go: no Go download for $(uname -m)"; exit 1 ;;
esac
__kf() { if command -v curl >/dev/null 2>&1; then curl -fsSL --retry 3 "$@"; elif command -v wget >/dev/null 2>&1; then
  if [ "$1" = -o ]; then wget -q -O "$2" "$3"; else wget -q -O - "$1"; fi
  else echo "[kern-ci] setup-go: the image has neither curl nor wget" >&2; return 1; fi; }
if [ -n "${KERN_GO_FILE:-}" ]; then
  KERN_GO_SPEC="$(sed -n 's/^go[[:space:]]\{1,\}\([0-9][0-9.]*\).*/\1/p' "$KERN_GO_FILE" | head -n 1)"
  [ -n "$KERN_GO_SPEC" ] || { echo "[kern-ci] setup-go: no go line in $KERN_GO_FILE"; exit 1; }
fi
__kv=
case "$KERN_GO_SPEC" in
  stable|oldstable)
    __kl="$(__kf 'https://go.dev/dl/?mode=json' | grep -o '"version": *"go[0-9.]*"' | grep -o 'go[0-9.]*' | uniq)"
    if [ "$KERN_GO_SPEC" = stable ]; then __kv="$(echo "$__kl" | head -n 1)"; else __kv="$(echo "$__kl" | sed -n 2p)"; fi ;;
  *.*.*[0-9]) case "$KERN_GO_SPEC" in *x*) ;; *) __kv="go$KERN_GO_SPEC" ;; esac ;;
esac
if [ -z "$__kv" ]; then
  __kp="$(echo "${KERN_GO_SPEC%.x}" | sed 's/\./\\./g')"
  __kv="$(__kf 'https://go.dev/dl/?mode=json&include=all' | grep -o '"version": *"go[0-9.]*"' | grep -o 'go[0-9.]*' \
    | grep -E "^go${__kp}(\.[0-9]+)?$" | head -n 1)"
fi
[ -n "$__kv" ] || { echo "[kern-ci] setup-go: no Go release matches $KERN_GO_SPEC"; exit 1; }
__kg="$RUNNER_TEMP/$__kv"
echo "[kern-ci] setup-go: downloading $__kv ($__ka)"
mkdir -p "$__kg"
__kf -o "$RUNNER_TEMP/go.tar.gz" "https://go.dev/dl/$__kv.linux-$__ka.tar.gz"
tar -xzf "$RUNNER_TEMP/go.tar.gz" -C "$__kg" --strip-components=1
rm -f "$RUNNER_TEMP/go.tar.gz"
echo "$__kg/bin" >> "$GITHUB_PATH"
echo "$("$__kg/bin/go" env GOPATH)/bin" >> "$GITHUB_PATH"
"$__kg/bin/go" version
"""


def _setup_go(w: dict, where: str) -> list[str]:
    """Shell assignments for SETUP_GO from an actions/setup-go step's with."""
    ver, vfile = w.get("go-version"), w.get("go-version-file")
    if ver is not None and not isinstance(ver, bool) and str(ver).strip():
        ver = str(ver).strip()
        if not re.fullmatch(r"stable|oldstable|\d+(?:\.(?:\d+|x))*", ver):
            raise PipelineError(f"{where}.with.go-version {ver!r} is not supported by Kern CI (use stable, oldstable, "
                                f"1.22, 1.22.x or 1.22.3).")
        return [f"KERN_GO_SPEC={ver}"]
    if isinstance(vfile, str) and vfile.strip():
        f = vfile.strip()
        if "${{" in f or f.startswith("/") or ".." in f.split("/"):
            raise PipelineError(f"{where}.with.go-version-file must be a path in the repository.")
        return ["KERN_GO_FILE=" + _sq(f)]
    raise PipelineError(f"{where}.with: give go-version or go-version-file.")


def _setup_java(w: dict, where: str) -> tuple[str, str | None]:
    """(major version, note) of an actions/setup-java step. The note says what Kern does differently."""
    for k in ("java-version-file", "jdk-file", "mvn-toolchain-id"):
        if w.get(k):
            raise PipelineError(f"{where}.with.{k} is not supported by Kern CI; give java-version.")
    raw = w.get("java-version")
    if isinstance(raw, bool) or raw is None or str(raw).strip() == "":
        raise PipelineError(f"{where}.with.java-version is missing.")
    ver = str(raw).strip()
    m = re.fullmatch(r"(\d{1,3})(?:\.[0-9x*]+)*(?:\+\d+)?", ver)
    if not m:
        raise PipelineError(f"{where}.with.java-version {ver!r} is not supported by Kern CI (use a version like 17).")
    major = m.group(1)
    notes = []
    if ver != major:
        notes.append(f"the latest {major} instead of exactly {ver}")
    dist = str(w.get("distribution") or "temurin").strip().lower()
    if dist not in JAVA_DISTRIBUTIONS:
        raise PipelineError(f"{where}.with.distribution {dist!r} is not known.")
    if dist != "temurin":
        notes.append(f"Temurin instead of {dist}")
    pkg = str(w.get("java-package") or "jdk").strip().lower()
    if pkg != "jdk":
        notes.append(f"a JDK instead of {pkg}")
    return major, ", ".join(notes) or None


# --------------------------------------------------------------- triggers


def _filter(patterns: list[str], name: str) -> bool:
    """GitHub filter patterns (see ci_pipeline._compile_github: ``*``, ``**``, ``?``, ``+``, ``[...]``),
    in order: a leading ``!`` excludes again what an earlier pattern matched, and a later pattern can
    include it once more."""
    hit = False
    for p in patterns:
        neg = p.startswith("!")
        if pl.github_glob(p[1:] if neg else p).match(name):
            hit = not neg
    return hit


def _list(v, where) -> list[str]:
    return pl._str_list(v, where)


def _parse_on(raw) -> dict:
    """GitHub ``on`` → {"push": None | {branches, branches_ignore, tags, tags_ignore, paths, paths_ignore},
    "manual": bool}. Events Kern cannot fire (pull_request, schedule, ...) are dropped."""
    if raw is None:
        raise PipelineError("on is missing.")
    if isinstance(raw, str):
        raw = [raw]
    if isinstance(raw, list):
        raw = {str(e): None for e in raw}
    if not isinstance(raw, dict):
        raise PipelineError("on must be an event name, a list or a mapping.")
    on = {"push": None, "manual": "workflow_dispatch" in raw, "call": "workflow_call" in raw}
    if "push" in raw:
        p = raw["push"]
        if p is None:
            p = {}
        if not isinstance(p, dict):
            raise PipelineError("on.push must be a mapping.")
        pl._unknown(p, PUSH_KEYS, "on.push")
        for a, b in (("branches", "branches-ignore"), ("tags", "tags-ignore"), ("paths", "paths-ignore")):
            if a in p and b in p:
                raise PipelineError(f"on.push cannot have both {a} and {b}.")
        f = {k.replace("-", "_"): _list(p[k], f"on.push.{k}") for k in PUSH_KEYS if k in p}
        has_b = "branches" in f or "branches_ignore" in f
        has_t = "tags" in f or "tags_ignore" in f
        # Only branch filters: no tags. Only tag filters: no branches. Neither: both.
        f["want_branches"] = has_b or not has_t
        f["want_tags"] = has_t or not has_b
        on["push"] = f
    return on


def push_matches(on: dict, branch: str | None, tag: str | None, changed: list[str] | None) -> bool:
    p = on["push"]
    if p is None:
        return False
    if branch is not None:
        if not p["want_branches"]:
            return False
        if "branches" in p and not _filter(p["branches"], branch):
            return False
        if "branches_ignore" in p and _filter(p["branches_ignore"], branch):
            return False
    elif tag is not None:
        if not p["want_tags"]:
            return False
        if "tags" in p and not _filter(p["tags"], tag):
            return False
        if "tags_ignore" in p and _filter(p["tags_ignore"], tag):
            return False
        return True  # path filters do not apply to tags
    else:
        return False
    if changed is None:  # new branch, or the diff could not be read: run
        return True
    if "paths" in p and not any(_filter(p["paths"], f) for f in changed):
        return False
    if "paths_ignore" in p and changed and all(_filter(p["paths_ignore"], f) for f in changed):
        return False
    return True


# -------------------------------------------------------------- workflows


def load(text: str | bytes, fname: str) -> dict:
    """YAML of one workflow → {"file", "stem", "raw", "on"} (``on`` parsed, jobs not yet translated)."""
    if isinstance(text, bytes):
        try:
            text = text.decode("utf-8")
        except UnicodeDecodeError:
            raise PipelineError("not valid UTF-8.")
    if len(text) > pl.MAX_FILE_BYTES:
        raise PipelineError("larger than 256 KB.")
    # GitHub accepts anchors and aliases, so they are kept; the expanded size is bounded instead.
    raw = pl.load_yaml(text, aliases=True)
    pl.check_size(raw, pl.Budget(pl.MAX_DOC_BYTES, "The workflow"))
    if not isinstance(raw, dict):
        raise PipelineError("a workflow must be a mapping with on and jobs.")
    if True in raw and "on" not in raw:  # YAML 1.1 reads a bare `on:` key as true
        raw["on"] = raw.pop(True)
    for k in raw:
        if not isinstance(k, str):
            raise PipelineError(f"unexpected key {k!r}.")
    pl._unknown(raw, TOP_KEYS, "workflow")
    stem = re.sub(r"[^A-Za-z0-9_.-]", "-", fname.rsplit("/", 1)[-1].rsplit(".", 1)[0]).strip(".-") or "workflow"
    if not stem[0].isalnum():
        stem = "w" + stem
    return {"file": fname, "stem": stem, "raw": raw, "on": _parse_on(raw.get("on"))}


def _defaults_run(v, where) -> dict:
    if v is None:
        return {}
    if not isinstance(v, dict):
        raise PipelineError(f"{where} must be a mapping.")
    pl._unknown(v, {"run"}, where)
    run = v.get("run") or {}
    if not isinstance(run, dict):
        raise PipelineError(f"{where}.run must be a mapping.")
    pl._unknown(run, {"shell", "working-directory"}, f"{where}.run")
    return run


def _shell(v, where) -> str:
    if v is None:
        return "bash"
    if v not in ("bash", "sh"):
        raise PipelineError(f"{where}: only bash and sh are supported, not {v!r}.")
    return v


def _with_paths(v, where) -> list[str]:
    if not isinstance(v, str) or not v.strip():
        raise PipelineError(f"{where} needs at least one path.")
    out = []
    for line in v.splitlines():
        line = line.strip()
        if line and not line.startswith("!"):  # exclusions cannot be expressed; extra files are kept
            out.append(line.removeprefix("./"))
    if not out:
        raise PipelineError(f"{where} needs at least one path.")
    return out


def _env_map(v, where) -> dict:
    if v is None:
        return {}
    if not isinstance(v, dict):
        raise PipelineError(f"{where} must be a mapping of NAME: value.")
    size = 0
    for k, val in v.items():
        if not pl.ENV_RE.match(str(k)):
            raise PipelineError(f"{where}: {str(k)!r} is not a valid variable name.")
        n = len(val) if isinstance(val, str) else 0 if isinstance(val, (dict, list)) else len(str(val))
        size += len(str(k)) + n
        if n > pl.MAX_VALUE_BYTES or size > pl.MAX_ENV_BYTES:
            raise PipelineError(f"{where} is too large (at most {pl.MAX_VALUE_BYTES // 1024} KB per value and "
                                f"{pl.MAX_ENV_BYTES // 1024} KB in all).")
    return {str(k): val for k, val in v.items()}


def _timeout(v, where):
    if v is None:
        return None
    if isinstance(v, str) and "${{" in v:
        raise PipelineError(f"{where} must be a number.")
    return pl._timeout(v, where)


def _job(wf: dict, jid: str, j, names: dict, budget: pl.Budget) -> dict:
    raw = wf["raw"]
    where = f"jobs.{jid}"
    if not isinstance(j, dict):
        raise PipelineError(f"{where} must be a mapping.")
    if "uses" in j:
        raise PipelineError(f"{where}: a workflow called with uses cannot call another one (nested reusable workflows).")
    for k in ("strategy", "outputs", "continue-on-error"):
        if k in j:
            raise PipelineError(f"{where}.{k} is not supported by Kern CI.")
    pl._unknown(j, JOB_KEYS, where)

    container = j.get("container")
    image, cont_env = None, {}
    if isinstance(container, str):
        image = container
    elif isinstance(container, dict):
        pl._unknown(container, CONTAINER_KEYS, f"{where}.container")
        image, cont_env = container.get("image"), _env_map(container.get("env"), f"{where}.container.env")
    elif container is not None:
        raise PipelineError(f"{where}.container must be an image name or a mapping with image.")
    if image is not None:
        image = pl._image(image, f"{where}.container.image")
    else:
        labels = j.get("runs-on")
        if isinstance(labels, dict):
            labels = labels.get("labels")
        labels = _list(labels, f"{where}.runs-on")
        if not labels:
            raise PipelineError(f"{where}: runs-on is missing.")
        for lab in labels:
            low = lab.lower()
            if not (low.startswith("ubuntu-") or low in ("linux", "x64")):
                raise PipelineError(f"{where}: runs-on {lab!r} is not available; Kern runs Linux jobs in containers "
                                    f"(use ubuntu-latest, or container: <image>).")
        image = default_image()

    services = _services(j.get("services"), f"{where}.services")
    secrets: set[str] = set()
    job_exprs: dict = {}  # expressions in the env every step repeats
    cond_env = {k: _cond_str(v) for k, v in (_env_map(raw.get("env"), "env") | _env_map(j.get("env"), f"{where}.env")).items()}
    dflt = _defaults_run(raw.get("defaults"), "defaults") | _defaults_run(j.get("defaults"), f"{where}.defaults")
    env_lines = (_env_exports(_env_map(raw.get("env"), "env"), secrets, "env", job_exprs)
                 + _env_exports(cont_env, secrets, f"{where}.container.env", job_exprs)
                 + _env_exports(_env_map(j.get("env"), f"{where}.env"), secrets, f"{where}.env", job_exprs))
    env_size = sum(len(x) + 1 for x in env_lines)

    steps_raw = j.get("steps")
    if not isinstance(steps_raw, list) or not steps_raw:
        raise PipelineError(f"{where}.steps must be a list with at least one step.")
    if len(steps_raw) > pl.MAX_STEPS:
        raise PipelineError(f"{where}: at most {pl.MAX_STEPS} steps are allowed.")
    steps, artifacts, release_files, release_if = [], [], [], None
    logins, metas = [], {}
    for i, s in enumerate(steps_raw):
        sw = f"{where}.steps[{i}]"
        if not isinstance(s, dict):
            raise PipelineError(f"{sw} must be a mapping.")
        pl._unknown(s, STEP_KEYS, sw)
        uses_name = s["uses"].strip().split("@", 1)[0].lower() if isinstance(s.get("uses"), str) else None
        dropped_if = None
        if uses_name in UPLOAD_ACTIONS and isinstance(s.get("if"), str) and "hashfiles(" in s["if"].lower():
            # Kern keeps the job's matching files when it ends, and nothing when none exist: the
            # usual hashFiles(...) != '' guard is what it does anyway.
            dropped_if, cond = s["if"], None
        else:
            cond = _check_if(s.get("if"), f"{sw}.if", step=True)
        if cond:
            secrets.update(n for n in re.findall(r"\bsecrets\.([A-Za-z_][A-Za-z0-9_]*)", cond) if n != "GITHUB_TOKEN")
        name = s.get("name")
        if name is not None and not isinstance(name, (str, int, float)):
            raise PipelineError(f"{sw}.name must be text.")
        if ("run" in s) == ("uses" in s):
            raise PipelineError(f"{sw} needs either run or uses.")
        if "uses" in s:
            uses = s["uses"]
            if not isinstance(uses, str) or not uses.strip():
                raise PipelineError(f"{sw}.uses must be an action like owner/name@version.")
            action = uses.strip().split("@", 1)[0].lower()
            w = s.get("with") or {}
            if not isinstance(w, dict):
                raise PipelineError(f"{sw}.with must be a mapping.")
            build = None
            if action in NOOP_ACTIONS:
                script = "echo " + _sq(f"[kern-ci] {uses.strip()}: skipped, {NOOP_ACTIONS[action]}")
            elif action == GO_ACTION:
                script = "\n".join([PRELUDE.rstrip("\n")] + _setup_go(w, sw)) + "\n" + SETUP_GO
            elif action == JAVA_ACTION:
                major, note = _setup_java(w, sw)
                lines = [PRELUDE.rstrip("\n"), f"KERN_JAVA_VERSION={major}"]
                if note:
                    lines.append("echo " + _sq(f"[kern-ci] setup-java: {note}"))
                script = "\n".join(lines) + "\n" + SETUP_JAVA
            elif action in img.SETUP_ACTIONS:
                script = "echo " + _sq(f"[kern-ci] {uses.strip()}: skipped, Kern builds images with kaniko (no Docker needed)")
            elif action == img.LOGIN_ACTION:
                logins.append(img.login(w, sw, secrets))
                script = "echo '[kern-ci] the login is used by the image builds of this job'"
            elif action == img.META_ACTION:
                sid = s.get("id")
                if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", sid):
                    raise PipelineError(f"{sw}: give {img.META_ACTION} an id so a build step can use its outputs.")
                metas[sid] = img.metadata(w, sw, secrets)
                script = "echo '[kern-ci] image tags are worked out when the image is built'"
            elif action == img.BUILD_ACTION:
                build = img.build(w, sw, secrets, set(metas))
                script = "echo '[kern-ci] image build'"
            elif action in UPLOAD_ACTIONS:
                artifacts += _with_paths(w.get("path"), f"{sw}.with.path")
                script = "echo '[kern-ci] the files are kept as artifacts of this job when it ends'"
                if dropped_if:
                    script += "\necho " + _sq(f"[kern-ci] (if: {dropped_if.strip()[:200]} is left to Kern: files "
                                               f"that do not exist are not kept)")
            elif action in RELEASE_ACTIONS:
                if release_files:
                    raise PipelineError(f"{sw}: a job can attach files to a release only once.")
                release_files = _with_paths(w.get("files"), f"{sw}.with.files")
                artifacts += release_files
                release_if = cond
                cond = None
                script = "echo '[kern-ci] the files are attached to the release of the tag when the run succeeds'"
            else:
                raise PipelineError(f"{sw}: the action {uses.strip()!r} is not supported by Kern CI (supported: "
                                    f"actions/checkout, actions/upload-artifact, softprops/action-gh-release, "
                                    f"docker/login-, metadata- and build-push-action and setup actions); write it "
                                    f"as a run step.")
            budget.add(len(script) + 256)
            if build is not None:
                pl.check_size(build, budget)
            step = {"name": str(name or uses.strip())[:120], "run": script, "env": {}, "timeout": None, "if": cond}
            if env_ctx := _env_ctx(cond, cond_env, s.get("env"), secrets, sw):
                step["env_ctx"] = env_ctx
            if build is not None:
                step["build"] = build
                step["timeout"] = _timeout(s.get("timeout-minutes"), f"{sw}.timeout-minutes")
            steps.append(step)
            continue
        if "with" in s:
            raise PipelineError(f"{sw}.with only belongs to uses steps.")
        run = s["run"]
        if not isinstance(run, str) or not run.strip():
            raise PipelineError(f"{sw}.run must be a non-empty script.")
        shell = _shell(s.get("shell", dflt.get("shell")), f"{sw}.shell")
        wd = s.get("working-directory", dflt.get("working-directory"))
        # Charged before the script is put together: every step repeats the job's env section.
        budget.add(len(PRELUDE) + env_size + len(run))
        exprs = dict(job_exprs)
        lines = [PRELUDE.rstrip("\n")]
        if shell == "bash":
            lines.append("set -o pipefail 2>/dev/null || true")
        lines += env_lines + _env_exports(_env_map(s.get("env"), f"{sw}.env"), secrets, f"{sw}.env", exprs)
        if wd:
            if not isinstance(wd, str):
                raise PipelineError(f"{sw}.working-directory must be a path.")
            lines.append(f'cd -- "{_substitute(wd, secrets, f"{sw}.working-directory", quoted=True, exprs=exprs)}"')
        lines.append(_substitute(run, secrets, f"{sw}.run", quoted=False, exprs=exprs))
        budget.add(sum(len(k) + len(v) + 8 for k, v in exprs.items()))
        script = "\n".join(lines) + "\n"
        if len(script) > 64 * 1024:
            raise PipelineError(f"{sw}.run is too long.")
        step = {"name": str(name or run.strip().splitlines()[0])[:120], "run": script, "env": {},
                "timeout": _timeout(s.get("timeout-minutes"), f"{sw}.timeout-minutes"), "if": cond}
        if env_ctx := _env_ctx(cond, cond_env, s.get("env"), secrets, sw):
            step["env_ctx"] = env_ctx
        if exprs:
            step["exprs"] = exprs
        steps.append(step)

    title = str(j.get("name") or jid)
    wf_name = _wf_name(wf)
    return {
        "name": names[jid][0],
        "title": f"{wf_name} / {title}"[:120],
        "image": image,
        "env": {"GITHUB_JOB": jid, "GITHUB_WORKFLOW": wf_name[:200]},
        "needs": _needs(j, jid, names, where),
        "if": None,
        "gh_if": _check_if(j.get("if"), f"{where}.if", step=False),
        "services": services,
        "secrets": sorted(secrets),
        "optional_secrets": True,
        "steps": steps,
        "artifacts": list(dict.fromkeys(artifacts)),
        "timeout": _timeout(j.get("timeout-minutes"), f"{where}.timeout-minutes"),
        "release": bool(release_files),
        "release_files": release_files,
        "release_if": release_if,
        "image_logins": logins,
        "image_metas": metas,
    }


def _wf_name(wf: dict) -> str:
    return str(wf["raw"].get("name") or wf["file"].rsplit("/", 1)[-1])


def _needs(j, jid: str, names: dict, where: str) -> list[str]:
    """Kern job names a job waits for. A needed job that calls another workflow stands for all its jobs."""
    needs = _list(j.get("needs"), f"{where}.needs") if isinstance(j, dict) else []
    for n in needs:
        if n not in names:
            raise PipelineError(f"{where}.needs: there is no job named {n!r}.")
        if n == jid:
            raise PipelineError(f"{where} cannot need itself.")
    return list(dict.fromkeys(x for n in needs for x in names[n]))


def _seconds(v: str, flag: str) -> float:
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(ms|s|m|h)?", v.strip())
    if not m:
        raise PipelineError(f"{flag} must be a duration like 5s.")
    return float(m.group(1)) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600, None: 1}[m.group(2)]


def _services(v, where) -> list[dict]:
    """``services`` → [{name, image, env, health}]. Kern starts them next to the job's container on a
    network of their own, reachable by their name (ports are not published)."""
    if v is None:
        return []
    if not isinstance(v, dict) or not v:
        raise PipelineError(f"{where} must be a mapping of name: service.")
    if len(v) > 10:
        raise PipelineError(f"{where}: at most 10 services are allowed.")
    out = []
    for name, svc in v.items():
        name, sw = str(name), f"{where}.{name}"
        if not SERVICE_RE.match(name):
            raise PipelineError(f"{sw}: service names use letters, digits, dashes and underscores.")
        if isinstance(svc, str):
            svc = {"image": svc}
        if not isinstance(svc, dict):
            raise PipelineError(f"{sw} must be a mapping with an image.")
        for k in ("volumes", "credentials"):
            if k in svc:
                raise PipelineError(f"{sw}.{k} is not supported by Kern CI.")
        pl._unknown(svc, SERVICE_KEYS, sw)
        image = pl._image(svc.get("image"), f"{sw}.image")
        if not image:
            raise PipelineError(f"{sw} needs an image.")
        env = {}
        for k, val in _env_map(svc.get("env"), f"{sw}.env").items():
            if isinstance(val, (dict, list)):
                raise PipelineError(f"{sw}.env.{k} must be a single value.")
            val = _str(val)
            if "${{" in val:
                raise PipelineError(f"{sw}.env.{k}: expressions are not supported in service environments.")
            env[k] = val
        health = {}
        opts = svc.get("options")
        if opts is not None:
            if not isinstance(opts, str):
                raise PipelineError(f"{sw}.options must be text.")
            try:
                words = shlex.split(opts)
            except ValueError as e:
                raise PipelineError(f"{sw}.options: {e}.")
            i = 0
            while i < len(words):
                flag, _, val = words[i].partition("=")
                if flag not in HEALTH_FLAGS:
                    raise PipelineError(f"{sw}.options: {flag!r} is not supported (only --health-* options).")
                if not _:
                    i += 1
                    if i >= len(words):
                        raise PipelineError(f"{sw}.options: {flag} needs a value.")
                    val = words[i]
                key = HEALTH_FLAGS[flag]
                if key == "cmd":
                    health["cmd"] = val
                elif key == "retries":
                    if not val.isdigit():
                        raise PipelineError(f"{sw}.options: --health-retries must be a number.")
                    health["retries"] = min(int(val), 1000)
                else:
                    health[key] = min(_seconds(val, flag), 3600)
                i += 1
            if health and "cmd" not in health:
                raise PipelineError(f"{sw}.options: --health-* options need --health-cmd.")
        out.append({"name": name, "image": image, "env": env, "health": health or None})
    return out


def _stub(names: dict, jid: str, j, title: str, reason: str) -> list[dict]:
    """Stand-ins for a job Kern cannot run: they end as errors with ``reason``; other jobs still run."""
    try:
        needs = _needs(j, jid, names, f"jobs.{jid}")
    except PipelineError:
        needs = []
    return [{"name": n, "title": title[:120], "image": None, "env": {}, "needs": needs, "if": None, "gh_if": None,
             "services": [], "secrets": [], "optional_secrets": True, "steps": [], "artifacts": [], "timeout": None,
             "release": False, "release_files": [], "release_if": None, "unsupported": reason[:280]}
            for n in names[jid]]


def _callee(wf: dict, jid: str, j: dict, workflows: list[dict]) -> dict:
    where = f"jobs.{jid}"
    pl._unknown(j, CALLER_KEYS, where)
    uses = j.get("uses")
    if not isinstance(uses, str) or not uses.strip().startswith("./"):
        raise PipelineError(f"{where}: only workflows of this repository can be called (uses: ./.github/workflows/x.yml), "
                            f"not {uses!r}.")
    path = uses.strip()[2:].split("@", 1)[0]
    callee = next((w for w in workflows if w["file"] == path), None)
    if callee is None:
        raise PipelineError(f"{where}: there is no workflow {path!r}.")
    if callee is wf:
        raise PipelineError(f"{where}: a workflow cannot call itself.")
    if not callee["on"].get("call"):
        raise PipelineError(f"{where}: {path} cannot be called (it has no on: workflow_call).")
    sec = j.get("secrets")
    if sec is not None and sec != "inherit":
        raise PipelineError(f"{where}.secrets: only secrets: inherit is supported (every job sees the repository's "
                            f"secrets it uses).")
    jobs = callee["raw"].get("jobs")
    if not isinstance(jobs, dict) or not jobs:
        raise PipelineError(f"{path}: jobs must be a mapping with at least one job.")
    return callee


def job_id(*parts: str) -> str:
    """Kern's name of a workflow job, ``<file stem>.<job id>[.<called job id>]``. Kern job names are at
    most 64 characters (they name log files and artifact folders); a longer one keeps its start and
    ends in a hash of the whole name, so it stays unique and the same on every run. The job's title
    (shown in the UI) keeps the full names."""
    full = ".".join(parts)
    if len(full) <= 64:
        return full
    return full[:55].rstrip(".-_") + "-" + hashlib.sha1(full.encode()).hexdigest()[:8]


def translate(wf: dict, workflows: list[dict] | None = None, budget: pl.Budget | None = None) -> list[dict]:
    """Jobs of one loaded workflow in Kern's normalized form, named ``<file stem>.<job id>`` (see
    :func:`job_id`). A job that calls a workflow of the repository (``uses: ./.github/workflows/x.yml``)
    becomes that workflow's jobs, named ``<file stem>.<job id>.<called job id>``. A job Kern cannot run
    becomes an error job with the reason (``unsupported``) instead of failing the whole run."""
    workflows = workflows if workflows is not None else [wf]
    budget = budget or pl.Budget()
    jobs_raw = wf["raw"].get("jobs")
    if not isinstance(jobs_raw, dict) or not jobs_raw:
        raise PipelineError("jobs must be a mapping with at least one job.")
    names, callees, errors = {}, {}, {}
    for jid, j in jobs_raw.items():
        jid = str(jid)
        if not GH_JOB_RE.match(jid):
            raise PipelineError(f"jobs.{jid}: job ids use letters, digits, dashes and underscores.")
        full = [job_id(wf["stem"], jid)]
        if isinstance(j, dict) and "uses" in j:
            try:
                callees[jid] = _callee(wf, jid, j, workflows)
                full = [job_id(wf["stem"], jid, str(c)) for c in callees[jid]["raw"]["jobs"]]
            except PipelineError as e:
                errors[jid] = str(e)
        for f in full:
            if not pl.JOB_RE.match(f):  # a called job id that is not a valid id: its stub says so below
                full = [x if pl.JOB_RE.match(x) else job_id(wf["stem"], jid, "invalid", str(i))
                        for i, x in enumerate(full)]
        names[jid] = full

    out = []
    for jid, j in jobs_raw.items():
        jid = str(jid)
        title = f"{_wf_name(wf)} / {(j.get('name') if isinstance(j, dict) else None) or jid}"
        if jid in errors:
            out += _stub(names, jid, j, title, f"{wf['file']}: {errors[jid]}")
            continue
        if jid not in callees:
            try:
                out.append(_job(wf, jid, j, names, budget))
            except pl.BudgetExceeded:
                raise
            except PipelineError as e:
                out += _stub(names, jid, j, title, f"{wf['file']}: {e}")
            continue
        callee = callees[jid]
        try:
            caller_needs = _needs(j, jid, names, f"jobs.{jid}")
            caller_if = _check_if(j.get("if"), f"jobs.{jid}.if", step=False)
        except PipelineError as e:
            out += _stub(names, jid, j, title, f"{wf['file']}: {e}")
            continue
        cnames = {str(c): [n] for c, n in zip(callee["raw"]["jobs"], names[jid])}
        for cid, cj in callee["raw"]["jobs"].items():
            cid = str(cid)
            ctitle = f"{title} / {(cj.get('name') if isinstance(cj, dict) else None) or cid}"
            if not GH_JOB_RE.match(cid):
                out += _stub(cnames, cid, None, ctitle, f"{callee['file']}: jobs.{cid}: invalid job id.")
                continue
            try:
                job = _job(callee, cid, cj, cnames, budget)
            except pl.BudgetExceeded:
                raise
            except PipelineError as e:
                job = _stub(cnames, cid, cj, ctitle, f"{callee['file']}: {e}")[0]
            job["title"] = ctitle[:120]
            job["needs"] = list(dict.fromkeys(caller_needs + job["needs"]))
            if caller_if:
                job["gh_if"] = f"({caller_if}) && ({job['gh_if']})" if job.get("gh_if") else caller_if
            out.append(job)
    return out


NOTICE_JOB = "kern-workflows-not-read"  # never a workflow job's name: those always contain a dot


def select(workflows: list[dict], *, event: str, branch: str | None = None, tag: str | None = None,
           changed: list[str] | None = None, unread: list[str] | None = None) -> dict | None:
    """Pipeline of the workflows that ``event`` ("push" or "manual") starts, or None if none does.
    For "manual" with no workflow_dispatch anywhere, a pipeline with ``on.manual`` false (and no jobs).
    ``unread``: workflow files left out because there were too many (see ci._workflows); a run that
    happens gets an extra error job that names them, so they are never dropped without a word."""
    if event == "manual":
        chosen = [w for w in workflows if w["on"]["manual"]]
    else:
        chosen = [w for w in workflows if push_matches(w["on"], branch, tag, changed)]
    if not chosen:
        if event == "manual":
            return {"format": "github", "event": "workflow_dispatch", "on": {"push": None, "manual": False},
                    "workflows": [], "jobs": []}
        return None
    jobs, budget = [], pl.Budget()
    for w in chosen:
        try:
            jobs += translate(w, workflows, budget)
        except PipelineError as e:
            raise PipelineError(f"{w['file']}: {e}")
    if unread:
        shown = ", ".join(unread[:10]) + (f" and {len(unread) - 10} more" if len(unread) > 10 else "")
        jobs.append({"name": NOTICE_JOB, "title": "Workflow files Kern did not read", "image": None, "env": {},
                     "needs": [], "if": None, "gh_if": None, "services": [], "secrets": [], "optional_secrets": True,
                     "steps": [], "artifacts": [], "timeout": None, "release": False, "release_files": [],
                     "release_if": None,
                     "unsupported": (f"Kern reads at most {MAX_WORKFLOWS} workflow files per commit; these were not "
                                     f"read and did not run: {shown}")[:280]})
    if len(jobs) > pl.MAX_JOBS:
        raise PipelineError(f"At most {pl.MAX_JOBS} jobs are allowed (all workflows together).")
    seen = set()
    for j in jobs:
        if j["name"] in seen:
            raise PipelineError(f"Two workflow files make a job named {j['name']!r}; rename one of the files.")
        seen.add(j["name"])
    pl._check_cycles(jobs)
    out = {"format": "github", "event": "workflow_dispatch" if event == "manual" else "push",
            "on": {"push": {"branches": ["*"], "tags": ["*"]}, "manual": any(w["on"]["manual"] for w in chosen)},
            "workflows": [w["file"] for w in chosen], "jobs": jobs}
    pl.check_size(out, pl.Budget())  # backstop: everything above was charged as it was built
    return out


def context(run, pipeline: dict, secrets: dict | None = None) -> dict:
    """What ``github.*`` (and ``secrets.*``) mean for conditions of this run."""
    ref_type = "tag" if run.tag else "branch"
    return {
        "github": {
            "ref": run.ref, "ref_name": run.tag or run.branch or "", "ref_type": ref_type, "sha": run.sha,
            "repository": run.repo, "event_name": pipeline.get("event") or "push", "run_id": str(run.id),
            "run_number": str(run.id), "run_attempt": "1", "actor": run.pusher, "triggering_actor": run.pusher,
            "workspace": "", "job": "", "workflow": "", "server_url": "",
        },
        "secrets": secrets or {},
    }


def env(run, pipeline: dict) -> dict:
    """The GITHUB_* / RUNNER_* variables of a job of this run (GITHUB_WORKSPACE and RUNNER_TEMP are
    set by the step prelude)."""
    g = context(run, pipeline)["github"]
    return {
        "GITHUB_ACTIONS": "true", "GITHUB_REF": g["ref"], "GITHUB_REF_NAME": g["ref_name"],
        "GITHUB_REF_TYPE": g["ref_type"], "GITHUB_SHA": g["sha"], "GITHUB_REPOSITORY": g["repository"],
        "GITHUB_EVENT_NAME": g["event_name"], "GITHUB_RUN_ID": g["run_id"], "GITHUB_RUN_NUMBER": g["run_number"],
        "GITHUB_RUN_ATTEMPT": "1", "GITHUB_ACTOR": g["actor"], "RUNNER_OS": "Linux",
        "RUNNER_ARCH": "ARM64" if os.uname().machine in ("aarch64", "arm64") else "X64",
    }

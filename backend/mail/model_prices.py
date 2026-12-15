"""What a private model costs, per million tokens in and out, and where that price came from.

Prices are looked up when a model is saved or its price is refreshed in Settings, and stored on the model
(mail/private_ai.py), so nothing here runs while mail is delivered. In order:

- ``openrouter``: the model is on OpenRouter; its listed price (OpenRouter also reports each call's exact
  cost, which always wins over any estimate).
- ``endpoint``: the server's own /models list carries prices (Together, DeepInfra and others do).
- ``local``: the server is on this machine or your own network: it costs nothing. The matching hosted
  model's price is kept as ``ref``, so Settings can say what the same calls would have cost on OpenRouter.
- ``catalog``: a hosted server that lists no prices: OpenRouter's price for the same model, as an estimate.
- ``unknown``: no match; set a price by hand.

An OpenRouter preset ("@preset/name", or "model@preset/name") or router ("openrouter/auto") has no price
ahead of time: the model it picks is only known once it answers. Those are ``openrouter`` with ``perCall``,
priced from each call's reported cost (mail/private_ai.py asks OpenRouter for it when an answer leaves it out).

The catalog is OpenRouter's public model list (no key, no user data sent), cached for a day.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

log = logging.getLogger("kern.mail.model_prices")

CATALOG_URL = "https://openrouter.ai/api/v1/models"
CATALOG_SECONDS = 24 * 3600
CATALOG_MAX = 20_000_000  # bytes
_catalog: dict = {"at": 0.0, "items": None}


def _per_million(v, scale: float) -> float | None:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    if n < 0:  # OpenRouter lists routers ("openrouter/auto") at -1: the price depends on the model it picks
        return None
    return round(n * scale, 6)


def _price_from(item: dict) -> tuple[float, float] | None:
    """(in, out) dollars per million tokens from one entry of a /models list, in any of the shapes
    providers use: OpenRouter's per-token strings, Together's per-million numbers, DeepInfra's metadata."""
    p = item.get("pricing")
    if isinstance(p, dict):
        if "prompt" in p or "completion" in p:
            got = _per_million(p.get("prompt"), 1e6), _per_million(p.get("completion"), 1e6)
        else:
            got = _per_million(p.get("input"), 1.0), _per_million(p.get("output"), 1.0)
        if got[0] is not None and got[1] is not None:
            return got
    meta = item.get("metadata")
    if isinstance(meta, dict) and isinstance(meta.get("pricing"), dict):
        mp = meta["pricing"]
        got = _per_million(mp.get("input_tokens"), 1.0), _per_million(mp.get("output_tokens"), 1.0)
        if got[0] is not None and got[1] is not None:
            return got
    return None


def endpoint_prices(models_json) -> dict[str, tuple[float, float]]:
    """{model id: (in, out)} for every model a server's own /models answer gives a price for."""
    rows = models_json.get("data") if isinstance(models_json, dict) else models_json
    out = {}
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and isinstance(row.get("id"), str):
            got = _price_from(row)
            if got:
                out[row["id"]] = got
    return out


def catalog(*, fetch: bool = True) -> list[dict]:
    """OpenRouter's public models: [{id, name, hf, in, out}], cached for a day. [] when it can't be had."""
    from kern import tenancy

    now = time.monotonic()
    if _catalog["items"] is not None and (now - _catalog["at"] < CATALOG_SECONDS or not fetch):
        return _catalog["items"]
    if not fetch or tenancy.testing():  # tests never reach the network: they fill _catalog themselves
        return _catalog["items"] or []
    from kern import openrouter

    req = urllib.request.Request(CATALOG_URL, headers={"Accept": "application/json", **openrouter.headers(CATALOG_URL)})
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            raw = res.read(CATALOG_MAX + 1)
        if len(raw) > CATALOG_MAX:
            raise ValueError("catalog too large")
        data = json.loads(raw.decode("utf-8", "replace"))
    except (urllib.error.URLError, OSError, ValueError) as e:
        log.info("could not fetch the OpenRouter model list: %s", e)
        _catalog["at"] = now - CATALOG_SECONDS + 600  # try again in ten minutes, keep what we had
        return _catalog["items"] or []
    items = []
    for row in (data.get("data") if isinstance(data, dict) else None) or []:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            continue
        got = _price_from(row)
        if got is None:
            continue
        items.append({"id": row["id"], "name": str(row.get("name") or row["id"])[:120],
                      "hf": str(row.get("hugging_face_id") or ""), "in": got[0], "out": got[1]})
    _catalog.update(at=now, items=items)
    return items


# --- matching a local model's name to a hosted one -----------------------------------------------

_QUANT = re.compile(r"([-_.@](q\d[\w]*|iq\d[\w]*|\d+bit|\d+-bit|fp16|bf16|fp8|f16|f32|int[48]|awq|gptq|exl2|gguf|mlx|ggml|"
                    r"dwq|mxfp4|nvfp4)\b)+", re.I)


def norm(name: str) -> str:
    """A model name reduced to what tells models apart: no owner, no quantization, no file type, Ollama's
    "name:size" as "name-size". "lmstudio-community/Qwen3.8-27B-GGUF", "qwen3.8:27b" and
    "qwen/qwen3.8-27b" all become "qwen3.8-27b"."""
    s = (name or "").strip().lower()
    s = s.rsplit("/", 1)[-1]
    s = re.sub(r"\.gguf$", "", s)
    if ":" in s:
        base, _, tag = s.partition(":")
        tag = _QUANT.sub("", "-" + tag).strip("-")
        s = base if tag in ("", "latest", "free") else f"{base}-{tag}"
    s = s.split("@", 1)[0]
    s = _QUANT.sub("", s)
    s = s.replace("_", "-").replace(" ", "-")
    return re.sub(r"-+", "-", s).strip("-")


_FLAVOUR = {"instruct", "it", "chat", "hf"}


def compact(name: str) -> str:
    """norm without dashes or the instruct/chat suffixes, so "llama3.3:70b" meets "llama-3.3-70b-instruct"."""
    return "".join(t for t in norm(name).split("-") if t not in _FLAVOUR)


def match(model: str, items: list[dict] | None = None) -> dict | None:
    """The catalog entry for a model name: the same id, else the same name once both are reduced (norm, then
    compact), else the closest whose name starts with it. Variants (":free", ":batch") only when nothing
    else fits."""
    items = catalog() if items is None else items
    if not model or not items:
        return None
    low = model.strip().lower()
    for it in items:
        if it["id"].lower() == low:
            return it
    want = norm(model)
    if not want:
        return None
    plain = [it for it in items if ":" not in it["id"]] or items
    for pool in (plain, items):
        for it in pool:
            if norm(it["id"]) == want or (it["hf"] and norm(it["hf"]) == want):
                return it
    tight = compact(model)
    for pool in (plain, items):
        for it in pool:
            if compact(it["id"]) == tight or (it["hf"] and compact(it["hf"]) == tight):
                return it
    close = [it for it in plain if norm(it["id"]).startswith(want + "-") or want.startswith(norm(it["id"]) + "-")]
    if close:
        return min(close, key=lambda it: abs(len(norm(it["id"])) - len(want)))
    return None


# --- where a server is ------------------------------------------------------------------------------

LOCAL_NAMES = ("localhost", "host.docker.internal", "gateway.docker.internal")


def is_local(base_url: str) -> bool:
    """A server on this machine or the owner's own network: a private address, or a name that only
    resolves there (no dots, .local, .lan, .home, .internal)."""
    host = (urlsplit(base_url or "").hostname or "").lower()
    if not host:
        return False
    if host in LOCAL_NAMES or "." not in host or host.endswith((".local", ".lan", ".home", ".internal", ".localhost")):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local


PRESET = re.compile(r"(?:^|@)preset/([\w.-]+)", re.I)
ROUTERS = ("openrouter/auto",)


def per_call(model: str) -> str | None:
    """What an OpenRouter model name leaves to OpenRouter, so it has no price before a call: "preset" for a
    preset ("@preset/name", "model@preset/name"), "router" for openrouter/auto. None for a plain model."""
    m = (model or "").strip().lower()
    if PRESET.search(m):
        return "preset"
    if m.split(":", 1)[0] in ROUTERS:
        return "router"
    return None


def lookup(base_url: str, model: str, listed: dict[str, tuple[float, float]] | None = None,
           items: list[dict] | None = None) -> dict:
    """The automatic price of one model: {kind, in, out, ref, refIn, refOut, refName}, dollars per million.
    ``listed`` is what the server's own /models answer priced (endpoint_prices)."""
    from kern import openrouter

    on_or = openrouter.is_openrouter(base_url)
    pc = per_call(model) if on_or else None
    base = (model or "").split("@", 1)[0] if pc == "preset" else ("" if pc else model)
    hit = match(base, items) if base else None
    ref = {"ref": hit["id"], "refName": hit["name"], "refIn": hit["in"], "refOut": hit["out"]} if hit else {}
    if pc:  # the preset may route anywhere: the base model's price (if it names one) is only a reference
        return {"kind": "openrouter", "in": None, "out": None, "perCall": pc, **ref}
    if on_or:
        if listed and model in listed:
            return {"kind": "openrouter", "in": listed[model][0], "out": listed[model][1], **ref}
        if hit:
            return {"kind": "openrouter", "in": hit["in"], "out": hit["out"], **ref}
        return {"kind": "openrouter", "in": None, "out": None}  # each call's cost is still reported
    if listed and model in listed:
        return {"kind": "endpoint", "in": listed[model][0], "out": listed[model][1], **ref}
    if is_local(base_url):
        return {"kind": "local", "in": 0.0, "out": 0.0, **ref}
    if hit:
        return {"kind": "catalog", "in": hit["in"], "out": hit["out"], **ref}
    return {"kind": "unknown", "in": None, "out": None}

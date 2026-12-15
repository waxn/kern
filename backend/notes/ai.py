"""Optional AI assistant.

Claude is called through the official Anthropic SDK. Other providers are reached through
their OpenAI-compatible chat endpoint. Nothing here runs unless a provider is configured.
"""
import json
import re
import urllib.error
import urllib.request

from kern import openrouter, tenancy

from .models import Chat, Setting

PROVIDERS = {
    "anthropic": {"label": "Anthropic (Claude)", "base_url": "", "model": "claude-opus-5-5"},
    "openai": {"label": "OpenAI", "base_url": "https://api.openai.com/v1", "model": ""},
    "gemini": {"label": "Google Gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "model": ""},
    "openrouter": {"label": "OpenRouter", "base_url": "https://openrouter.ai/api/v1", "model": ""},
    "ollama": {"label": "Ollama (local)", "base_url": "http://host.docker.internal:11434/v1", "model": ""},
    "lmstudio": {"label": "LM Studio (local)", "base_url": "http://host.docker.internal:1234/v1", "model": ""},
    "custom": {"label": "Other OpenAI-compatible", "base_url": "", "model": ""},
}
NEEDS_KEY = {"anthropic", "openai", "gemini", "openrouter"}
# A private model (mail/private_ai.py, Settings → Mail → Private models): its address, key and price live
# there, and a chat names it by id. Never in PROVIDERS, so it is never offered in the add-a-model form.
PRIVATE = "private"
MAX_TOKENS = 16000
EFFORT_MODELS = ("claude-opus-5", "claude-fable-5", "claude-sonnet-5", "claude-haiku-5-5", "claude-opus-4-8", "claude-opus-4-7")


class AIError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


LIST_MODELS_MAX = 5_000_000  # bytes of a provider's model list read into memory


def local_ai_allowed() -> bool:
    """Whether users may point AI at a private address (Ollama or LM Studio on the host).

    The administrator's "allow_local_ai" server setting (Settings → Server); on unless turned off,
    since a local model server is the usual self-hosted setup."""
    try:
        from accounts import site
        value = site.get_all().get("allow_local_ai", True)
    except Exception:  # no server settings table (a bare test database): the default
        return True
    return value is not False


def check_base_url(base: str) -> str:
    """Validate an AI base URL the server will connect to; returns it.

    SECURITY: the server connects to this address and reports what it found, so with local AI
    turned off, an address on the private network (the database, cloud metadata, a router) is
    refused, like git remotes (remote_guard.py)."""
    from urllib.parse import urlsplit
    from . import remote_guard
    base = (base or "").strip().rstrip("/")
    if not re.match(r"^https?://", base):
        raise AIError("The base URL must start with http:// or https://.")
    try:
        u = urlsplit(base)
        port = u.port or (443 if u.scheme == "https" else 80)
    except ValueError:
        raise AIError("That base URL isn't valid.")
    if not u.hostname or any(c.isspace() or ord(c) < 32 for c in base):
        raise AIError("That base URL isn't valid.")
    if local_ai_allowed():
        return base
    import ipaddress
    try:
        addrs = remote_guard.resolve(u.hostname, port)
    except remote_guard.RemoteNotAllowed as e:
        raise AIError(str(e))
    if not all(remote_guard._is_public(ipaddress.ip_address(a)) for a in addrs):
        raise AIError(f"{u.hostname} is on a private network. An administrator can allow local AI servers "
                      "in Settings → Server.")
    return base


# ----------------------------------------------------------------- config


def _setting(key: str) -> dict:
    v = Setting.objects.filter(key=key).values_list("value", flat=True).first()
    return v if isinstance(v, dict) else {}


def _app_key(app_slug: str) -> str:
    return f"app:{app_slug}:ai"


def _app_secret_key(app_slug: str) -> str:
    return f"app:{app_slug}:ai_secret"


def _get(key: str, app_slug: str | None = None) -> dict:
    """The setting under ``key``; for an app its own provider wins over the workspace one."""
    if app_slug:
        own = _setting(_app_key(app_slug))
        if own.get("provider"):
            return own
    return _setting(key)


def has_override(app_slug: str) -> bool:
    return bool(_setting(_app_key(app_slug)).get("provider"))


def _provider_secret_key(provider: str) -> str:
    return f"ai_secret:{provider}"


def is_secret_key(key: str) -> bool:
    """Setting rows that hold an API key. They are never returned or written by the generic settings API."""
    return key.startswith("ai_secret") or (key.startswith("app:") and key.endswith(":ai_secret"))


def api_key(app_slug: str | None = None, provider: str | None = None) -> str:
    """The key for ``provider`` (default: the app's or the workspace's). An app's own key wins. Each
    provider has its own saved key, so a chat can use another provider without its key being
    borrowed. The older single workspace key still covers the workspace provider."""
    if app_slug:
        own = _setting(_app_secret_key(app_slug))
        if own.get("api_key"):
            return own["api_key"]
    provider = provider or config(app_slug)["provider"]
    if not provider:
        return ""
    return _setting(_provider_secret_key(provider)).get("api_key", "")


# ------------------------------------------------------- private models


def _pa():
    from mail import private_ai

    return private_ai


def private_models() -> list[dict]:
    """The private models, as Intelligence lists them: [{id, name, model, base_url}]."""
    try:
        pa = _pa()
        raw = pa._raw()
        return [{"id": m["id"], "name": pa.display_name(pa._merge(raw, m)), "model": m.get("model") or "",
                 "base_url": m["base_url"].rstrip("/")} for m in pa._models(raw)]
    except Exception:  # noqa: BLE001 - mail's settings can't be read: Intelligence works without them
        import logging

        logging.getLogger("kern.ai").exception("could not read the private models")
        return []


def private_role(role: str) -> str:
    """The id of the private model chosen for ``role`` ("intelligence" or "questions"), or ""."""
    try:
        return _pa().role_model(role)
    except Exception:  # noqa: BLE001
        return ""


def private_config(private_id: str, fallback: dict | None = None) -> dict:
    """A chat's provider settings for the private model ``private_id``; "missing" when it was removed."""
    c = _pa().model_cfg(private_id) if private_id else None
    if c is None:
        o = fallback or {}
        return {"provider": PRIVATE, "model": o.get("model") or "", "base_url": o.get("base_url") or "",
                "private_id": private_id or "", "missing": True}
    return {"provider": PRIVATE, "model": c.get("model") or "", "base_url": c["base_url"].rstrip("/"),
            "private_id": private_id, "name": _pa().display_name(c)}


def private_settings(cfg: dict) -> dict | None:
    """mail/private_ai's own settings for a private chat config (key, price, limits), or None."""
    if cfg.get("provider") != PRIVATE or not cfg.get("private_id"):
        return None
    return _pa().model_cfg(cfg["private_id"])


def key_for(cfg: dict) -> str:
    """The API key a resolved chat config is called with."""
    if cfg.get("provider") == PRIVATE:
        pc = private_settings(cfg)
        return _pa()._api_key(pc) if pc else ""
    return api_key(None, cfg.get("provider"))


def _start_private(purpose: str = "") -> str:
    """The id of the private model a new chat starts on: the one chosen for questions about an email
    (``purpose`` "mail") or for Intelligence; with neither chosen and no workspace model that can run,
    the first private model; else "" (the workspace default)."""
    pid = (private_role("questions") if purpose == "mail" else "") or private_role("intelligence")
    if pid:
        return pid
    d = default_entry()
    if d and is_ready(d):
        return ""
    first = private_models()
    return first[0]["id"] if first else ""


def new_chat_override(purpose: str = "") -> dict:
    """The model a new chat starts with when none was picked (_start_private), or {} for the workspace default."""
    pid = _start_private(purpose)
    if not pid:
        return {}
    cfg = private_config(pid)
    if cfg.get("missing"):
        return {}
    return {"provider": PRIVATE, "private_id": pid, "model": cfg["model"], "base_url": cfg["base_url"]}


def config(app_slug: str | None = None) -> dict:
    cfg = _get("ai", app_slug)
    provider = cfg.get("provider") if cfg.get("provider") in PROVIDERS else ""
    return {
        "provider": provider,
        "model": cfg.get("model") or (PROVIDERS[provider]["model"] if provider else ""),
        "base_url": cfg.get("base_url") or (provider_url(provider) if provider else ""),
    }


# ------------------------------------------------------- provider URLs

URLS_KEY = "ai_urls"


def provider_url(provider: str) -> str:
    """The address last saved for ``provider``, else its standard one."""
    saved = _setting(URLS_KEY).get(provider)
    if saved:
        return saved
    # Models saved before addresses were remembered per provider still carry theirs.
    rows = [_setting("ai"), *(_setting("ai_models").get("items") or [])]
    for row in rows:
        if isinstance(row, dict) and row.get("provider") == provider and row.get("base_url"):
            return row["base_url"]
    return PROVIDERS.get(provider, {}).get("base_url", "")


def remember_url(provider: str, base_url: str) -> None:
    base = (base_url or "").strip().rstrip("/")[:500]
    if provider not in PROVIDERS or provider == "anthropic" or not re.match(r"^https?://", base):
        return
    Setting.objects.update_or_create(key=URLS_KEY, defaults={"value": {**_setting(URLS_KEY), provider: base}})


def public_config(app_slug: str | None = None) -> dict:
    """What the browser may see: never the key itself."""
    cfg = config(app_slug)
    key = api_key(app_slug)
    p = cfg["provider"]
    ready = is_ready(cfg, key)
    out = {
        **cfg, "configured": ready, "has_key": bool(key), "key_hint": key[-4:] if len(key) > 8 else "",
        "web_search": ready,
        "providers": {k: {**v, "base_url": provider_url(k), "needs_key": k in NEEDS_KEY} for k, v in PROVIDERS.items()},
    }
    if app_slug:
        out["inherited"] = not has_override(app_slug)
        out["own_key"] = bool(_setting(_app_secret_key(app_slug)).get("api_key"))
    else:
        out["models"] = all_models()
        out["keys"] = [p for p in PROVIDERS if _setting(_provider_secret_key(p)).get("api_key")]
        # Chats can run on a private model even with no provider set up here.
        out["chat_ready"] = ready or any(m.get("private") for m in out["models"])
    return out


# ------------------------------------------------------- saved models
# The workspace default lives in the "ai" setting (so every reader of config() is unchanged). The
# other models the user saved live in "ai_models". Keys are per provider, in the ai_secret rows.

MODELS_KEY = "ai_models"


def _entry(provider: str, model: str, base_url: str = "") -> dict:
    return {"provider": provider, "model": model, "base_url": (base_url or provider_url(provider)).rstrip("/")}


def _eid(e: dict) -> str:
    return f"{e['provider']}|{e['model']}|{e['base_url']}"


def default_entry() -> dict | None:
    cfg = config()
    if not cfg["provider"] or not cfg["model"]:
        return None
    return {"provider": cfg["provider"], "model": cfg["model"], "base_url": cfg["base_url"]}


def _saved_items() -> list[dict]:
    rows = _setting(MODELS_KEY).get("items")
    out, seen = [], set()
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or row.get("provider") not in PROVIDERS or not str(row.get("model") or "").strip():
            continue
        e = _entry(row["provider"], str(row["model"]).strip()[:200], str(row.get("base_url") or ""))
        if _eid(e) not in seen:
            seen.add(_eid(e))
            out.append(e)
    return out


def _store_items(items: list[dict]) -> None:
    Setting.objects.update_or_create(key=MODELS_KEY, defaults={"value": {"items": items}})


def _store_default(e: dict) -> None:
    Setting.objects.update_or_create(key="ai", defaults={"value": {"provider": e["provider"], "model": e["model"], "base_url": e["base_url"]}})


def all_models() -> list[dict]:
    """Every model in the list, the default first, then the private models. ``ready`` says whether it can
    be called now; ``newChats`` marks the one a new chat starts with, ``mailChats`` the one a new chat about
    an email starts with (new_chat_override), ``askMail`` the private model Ask mail answers with by default."""
    d = default_entry()
    rows = [{**d, "default": True}] if d else []
    rows += [{**e, "default": False} for e in _saved_items() if not d or _eid(e) != _eid(d)]
    out = [
        {**r, "id": _eid(r), "label": PROVIDERS[r["provider"]]["label"], "ready": is_ready(r, api_key(None, r["provider"]))}
        for r in rows
    ]
    out += [{"provider": PRIVATE, "model": p["model"], "base_url": p["base_url"], "private_id": p["id"], "name": p["name"],
             "id": f"{PRIVATE}|{p['id']}", "label": "Private model", "default": False, "ready": True, "private": True}
            for p in private_models()]
    intel, questions = _start_private(), _start_private("mail")
    ask = private_role("chat")
    for m in out:
        m["askMail"] = bool(ask) and m.get("private_id") == ask
        m["newChats"] = m.get("private_id") == intel if intel else m["default"]
        m["mailChats"] = m.get("private_id") == questions if questions else m["default"]
    return out


def _form_entry(data: dict) -> dict:
    """Validate the add/edit form; saves the typed key and address for the provider."""
    p = str(data.get("provider") or "").strip()
    if p not in PROVIDERS:
        raise AIError("Choose a provider first.")
    model = str(data.get("model") or "").strip()[:200]
    if not model:
        raise AIError("Choose or type a model name.")
    base = str(data.get("base_url") or "").strip().rstrip("/")[:500]
    if base:
        check_base_url(base)
    e = _entry(p, model, base)
    key_val = str(data.get("api_key") or "").strip()
    if key_val:
        Setting.objects.update_or_create(key=_provider_secret_key(p), defaults={"value": {"api_key": key_val}})
    remember_url(p, e["base_url"])
    return e


def add_model(data: dict) -> None:
    """Save a model to the list. The first one becomes the default; ``default`` makes this one the default."""
    e = _form_entry(data)
    d = default_entry()
    if d is None:
        _store_default(e)
    elif _eid(e) != _eid(d):
        _store_items([x for x in _saved_items() if _eid(x) != _eid(e)] + [e])
        if data.get("default"):
            make_default(_eid(e))


def edit_model(entry_id: str, data: dict) -> None:
    """Change a listed model in place. Chats that picked it follow the change."""
    with tenancy.atomic():  # the user's own database
        d = default_entry()
        items = _saved_items()
        old = next((x for x in ([d] if d else []) + items if _eid(x) == entry_id), None)
        if old is None:
            raise AIError("That model is not in your list any more.", 404)
        # Resolve the chats first: one without its own address resolves through the provider's.
        chats = [c for c in Chat.objects.exclude(ai_override={}) if _eid(config_for_chat(c.ai_override)) == entry_id]
        e = _form_entry(data)
        others = {_eid(x) for x in ([d] if d else []) + items} - {entry_id}
        if _eid(e) in others:
            raise AIError("That model is already in your list.", 409)
        if d and _eid(d) == entry_id:
            _store_default(e)
            _store_items([x for x in items if _eid(x) != entry_id])
        else:
            _store_items([e if _eid(x) == entry_id else x for x in items])
            if data.get("default"):
                make_default(_eid(e))
        for c in chats:
            Chat.objects.filter(pk=c.pk).update(ai_override=e)


def make_default(entry_id: str) -> None:
    """Make a listed model the default; the old default goes back into the list."""
    items = _saved_items()
    target = next((x for x in items if _eid(x) == entry_id), None)
    if target is None:
        raise AIError("That model is not in your list any more.", 404)
    d = default_entry()
    rest = [x for x in items if _eid(x) != entry_id]
    if d and _eid(d) != entry_id:
        rest.append(d)
    _store_default(target)
    _store_items(rest)


def remove_model(entry_id: str) -> None:
    d = default_entry()
    if d and _eid(d) == entry_id:
        if not _saved_items():
            Setting.objects.filter(key="ai").delete()
            return
        raise AIError("Make another model the default before you remove this one.", 409)
    _store_items([x for x in _saved_items() if _eid(x) != entry_id])


def remove_key(provider: str) -> None:
    if provider not in PROVIDERS:
        raise AIError("Unknown provider.")
    Setting.objects.filter(key=_provider_secret_key(provider)).delete()


def save_config(data: dict, app_slug: str | None = None) -> dict:
    if app_slug and data.get("inherit"):
        Setting.objects.filter(key__in=(_app_key(app_slug), _app_secret_key(app_slug))).delete()
        return public_config(app_slug)
    key = _app_key(app_slug) if app_slug else "ai"
    current = _setting(key)
    provider = data.get("provider", current.get("provider", ""))
    if provider and provider not in PROVIDERS:
        raise AIError("Unknown provider.")
    new = {
        "provider": provider,
        "model": str(data.get("model", current.get("model", "")) or "").strip()[:200],
        "base_url": str(data.get("base_url", current.get("base_url", "")) or "").strip().rstrip("/")[:500],
    }
    if new["base_url"]:
        check_base_url(new["base_url"])
    Setting.objects.update_or_create(key=key, defaults={"value": new})
    if not app_slug:
        remember_url(provider, new["base_url"])
    secret_key = _app_secret_key(app_slug) if app_slug else (_provider_secret_key(provider) if provider else None)
    if secret_key is None:
        return public_config(app_slug)
    if "api_key" in data:
        key_val = str(data["api_key"] or "").strip()
        if key_val:
            Setting.objects.update_or_create(key=secret_key, defaults={"value": {"api_key": key_val}})
    if data.get("clear_key"):
        Setting.objects.filter(key=secret_key).delete()
    return public_config(app_slug)


def is_ready(cfg: dict, key: str | None = None) -> bool:
    """Whether a provider config (provider, model, base_url) can be called right now."""
    p = cfg.get("provider")
    if p == PRIVATE:  # its model name may be empty: the server answers with whichever model it has loaded
        return bool(cfg.get("base_url")) and not cfg.get("missing")
    if not p or not cfg.get("model"):
        return False
    if p == "anthropic":
        return bool(key if key is not None else api_key(None, p))
    if not cfg.get("base_url"):
        return False
    return p not in NEEDS_KEY or bool(key if key is not None else api_key(None, p))


def config_for_chat(override: dict | None) -> dict:
    """The provider, model and address one chat uses: its own choice where it made one, else the
    workspace's. A chat may pick any provider; its key is the one saved for that provider."""
    base = config()
    o = override or {}
    if o.get("provider") == PRIVATE:
        return private_config(str(o.get("private_id") or ""), o)
    p = o.get("provider") or base["provider"]
    if p == base["provider"]:
        return {"provider": p, "model": o.get("model") or base["model"], "base_url": o.get("base_url") or base["base_url"]}
    d = PROVIDERS.get(p, {"model": "", "base_url": ""})
    return {"provider": p, "model": o.get("model") or d["model"], "base_url": o.get("base_url") or provider_url(p)}


def chat_override(data: dict | None) -> dict:
    """Validate a chat's model choice from the browser: {provider, model, base_url}; empty means the workspace's."""
    data = data or {}
    p = str(data.get("provider") or "").strip()
    if p == PRIVATE:
        pid = str(data.get("private_id") or "")
        if not pid:  # named by model and address instead
            pid = next((m["id"] for m in private_models() if m["model"] == str(data.get("model") or "")
                        and m["base_url"] == str(data.get("base_url") or "").rstrip("/")), "")
        cfg = private_config(pid)
        if cfg.get("missing"):
            raise AIError("That private model is not in your list any more. Pick another, or add it in Settings → Mail.", 409)
        return {"provider": PRIVATE, "private_id": pid, "model": cfg["model"], "base_url": cfg["base_url"]}
    if p and p not in PROVIDERS:
        raise AIError("Unknown provider.")
    model = str(data.get("model") or "").strip()[:200]
    base_url = str(data.get("base_url") or "").strip().rstrip("/")[:500]
    if base_url and not re.match(r"^https?://", base_url):
        raise AIError("The base URL must start with http:// or https://.")
    out = {k: v for k, v in {"provider": p, "model": model, "base_url": base_url}.items() if v}
    if out:
        resolved = config_for_chat(out)
        if not is_ready(resolved, api_key(None, resolved["provider"])):
            name = PROVIDERS.get(resolved["provider"], {}).get("label", "That provider")
            raise AIError(f"{name} is not set up yet. Add its API key in Settings → AI first, or pick a provider that is.", 409)
    return out


# -------------------------------------------------------------- providers


def list_models(provider: str, base_url: str = "", key_value: str = "", app_slug: str | None = None) -> list[str]:
    """The models a provider offers, so the browser can show a list instead of a blank field.

    Uses the values typed in the form (before they are saved); a missing key falls back to
    the one already stored for the app or the workspace.
    """
    provider = provider if provider in PROVIDERS else ""
    if not provider:
        raise AIError("Choose a provider first.")
    if provider != "anthropic":
        typed = (base_url or "").strip().rstrip("/")
        if typed and typed != provider_url(provider).strip().rstrip("/") and not key_value:
            # The stored key only goes to the address it was saved for, never to one just typed in.
            key = ""
        else:
            key = key_value or api_key(app_slug, provider)
    else:
        key = key_value or api_key(app_slug, provider)
    if provider == "anthropic":
        url = "https://api.anthropic.com/v1/models?limit=1000"
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    else:
        base = (base_url or provider_url(provider)).strip().rstrip("/")
        if not base:
            raise AIError("Enter the base URL first.")
        url = check_base_url(base) + "/models"
        headers = {"Authorization": f"Bearer {key}"} if key else {}
    req = urllib.request.Request(url, headers={"Accept": "application/json", **headers, **openrouter.headers(url)})
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            raw = res.read(LIST_MODELS_MAX + 1)
        if len(raw) > LIST_MODELS_MAX:
            raise AIError("The provider's model list is too large.")
        data = json.loads(raw.decode())
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise AIError("The provider rejected the API key.")
        if e.code == 404:
            raise AIError("This endpoint has no model list. Type the model name instead.")
        raise AIError(f"The provider returned an error ({e.code}).")
    except (urllib.error.URLError, TimeoutError, ValueError):
        raise AIError(f"Could not reach {url}. Check the URL and that the server is running.")
    rows = data.get("data") if isinstance(data, dict) else data
    if not isinstance(rows, list) and isinstance(data, dict):
        rows = data.get("models")
    names = []
    for row in rows if isinstance(rows, list) else []:
        mid = row.get("id") if isinstance(row, dict) else row
        if isinstance(mid, str) and mid.strip():
            names.append(mid.strip())
    return sorted(dict.fromkeys(names), key=str.lower)


def complete(system: str, prompt: str, app_slug: str | None = None) -> str:
    cfg = config(app_slug)
    key = api_key(app_slug)
    if not public_config(app_slug)["configured"]:
        raise AIError("The AI assistant is not set up yet. Choose a provider in Settings → AI.", 409)
    if cfg["provider"] == "anthropic":
        return _anthropic(cfg, key, system, prompt)
    return _openai_compatible(cfg, key, system, prompt)


def _anthropic(cfg: dict, key: str, system: str, prompt: str) -> str:
    import anthropic

    client = anthropic.Anthropic(api_key=key, timeout=300.0, max_retries=2)
    kwargs = dict(
        model=cfg["model"], max_tokens=MAX_TOKENS, system=system,
        messages=[{"role": "user", "content": prompt}],
    )
    # Current models think adaptively by default; effort is set explicitly
    # (Claude Opus 5.5 defaults to medium). Server-side fallbacks re-run a request
    # the safety classifiers decline on a suitable model instead of failing.
    if cfg["model"].startswith(EFFORT_MODELS):
        kwargs["output_config"] = {"effort": "medium"}
    use_fallbacks = cfg["model"] in ("claude-opus-5-5", "claude-opus-5", "claude-fable-5-1", "claude-sonnet-5-5")
    try:
        if use_fallbacks:
            msg = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
        else:
            msg = client.messages.create(**kwargs)
    except anthropic.AuthenticationError:
        raise AIError("Anthropic rejected the API key. Check it in Settings → AI.", 401)
    except anthropic.PermissionDeniedError:
        raise AIError("This API key is not allowed to use that model.", 403)
    except anthropic.NotFoundError:
        raise AIError(f"Model “{cfg['model']}” was not found. Check the model name in Settings → AI.", 404)
    except anthropic.RateLimitError:
        raise AIError("Anthropic's rate limit was reached. Try again in a minute.", 429)
    except anthropic.BadRequestError as e:
        raise AIError(f"Anthropic refused the request: {e.message}", 400)
    except anthropic.APIStatusError as e:
        raise AIError(f"Anthropic returned an error ({e.status_code}). Try again shortly.", 502)
    except anthropic.APIConnectionError:
        raise AIError("Could not reach Anthropic. Check the server's internet connection.", 502)
    if msg.stop_reason == "refusal":
        raise AIError("The model declined this request.", 422)
    text = "".join(b.text for b in msg.content if b.type == "text").strip()
    if msg.stop_reason == "max_tokens":
        text += "\n\n(The answer was cut off at the length limit.)"
    return text


def _openai_compatible(cfg: dict, key: str, system: str, prompt: str) -> str:
    body = json.dumps({
        "model": cfg["model"],
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        "max_tokens": MAX_TOKENS,
    }).encode()
    headers = {"Content-Type": "application/json", **openrouter.headers(cfg["base_url"])}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(check_base_url(cfg["base_url"]) + "/chat/completions", data=body, headers=headers,
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=300) as res:
            data = json.loads(res.read().decode())
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            err = json.loads(e.read().decode())
            detail = (err.get("error") or {}).get("message") if isinstance(err.get("error"), dict) else err.get("error") or err.get("message") or ""
        except Exception:
            pass
        if e.code in (401, 403):
            raise AIError(f"The provider rejected the API key{': ' + detail if detail else '.'}", e.code)
        if e.code == 404:
            raise AIError(f"Not found — check the base URL and model name{': ' + detail if detail else '.'}", 404)
        if e.code == 429:
            raise AIError("The provider's rate limit was reached. Try again in a minute.", 429)
        raise AIError(f"The provider returned an error ({e.code}){': ' + detail if detail else '.'}", 502)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise AIError(f"Could not reach {cfg['base_url']} ({getattr(e, 'reason', e)}).", 502)
    try:
        return (data["choices"][0]["message"]["content"] or "").strip()
    except (KeyError, IndexError, TypeError):
        raise AIError("The provider sent an answer Kern could not read.", 502)


# ------------------------------------------------------------------ tasks

WRITE_SYSTEM = """You are the writing assistant inside Kern, a personal notes app.
Reply with content to insert into the user's page, written in Markdown: headings (#, ##, ###),
paragraphs, "- " bullets (indent two spaces to nest), "1. " lists, "- [ ] " to-dos, > quotes,
``` code fences, $inline math$ and tables. Link to other pages with [[Page title]] only when the
user's notes mention that page. Write the content itself, with no preamble such as "Here is" and no
closing remarks. Match the language and tone of the user's notes."""

CARDS_SYSTEM = """You write flashcards for spaced repetition.
Return only a JSON array, no other text. Each item is one card:
{"kind": "basic", "front": "question", "back": "answer"}
or {"kind": "cloze", "front": "A sentence where the {{key term}} is hidden.", "back": ""}
or {"kind": "concept", "front": "Term", "back": "Definition"}.
Make each card test one idea, keep answers short, and avoid trivia the source does not support.
Write in the language of the source material."""

TEMPLATE_SYSTEM = """You design reusable page templates for a notes app.
Return only a JSON object, no other text:
{"title": "short template name", "icon": "one emoji", "markdown": "the template body"}
The body is Markdown: headings, bullets, "- [ ] " to-dos and short placeholder hints in
parentheses, e.g. "(what was decided)". Keep it practical and compact."""


def page_context(doc) -> tuple[str, bool]:
    from .porting import Exporter
    if doc is None:
        return "", False
    text = "\n".join(Exporter().md_blocks(list(doc.blocks.all())))
    limit = 400_000
    truncated = len(text) > limit
    return f"Current page: {doc.title or 'Untitled'}\n\n{text[:limit]}", truncated


def parse_json(text: str):
    """Find the first JSON array/object in a model reply (tolerates code fences)."""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    pairs = [("[", "]"), ("{", "}")]
    # Start with whichever bracket comes first, so "[ ]" inside a JSON string is not taken for the payload.
    pairs.sort(key=lambda p: text.find(p[0]) if text.find(p[0]) >= 0 else len(text))
    for opener, closer in pairs:
        start, end = text.find(opener), text.rfind(closer)
        if start >= 0 and end > start:
            try:
                return json.loads(text[start: end + 1])
            except ValueError:
                continue
    raise AIError("The model's answer was not in the expected format. Try again.", 502)

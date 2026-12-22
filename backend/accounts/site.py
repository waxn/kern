"""Server-wide settings (chosen in the setup wizard, editable by admins) and the setup code."""
import os
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from django.utils.crypto import constant_time_compare

from kern.secretfile import read_or_create

from .models import SiteSetting

DEFAULTS = {
    "site_name": "Kern",
    "landing_enabled": False,   # show a public landing page at / to people who are not signed in
    "signup_mode": "closed",    # closed | open | approval
    "allow_git": True,          # let users host git repositories
    "allow_mail": True,         # let users connect a mail account (mail/)
    "allow_local_mail": False,  # allow mail servers on private addresses (mail/hosts.py)
    "allow_local_git_remotes": False,  # allow git mirrors and webhooks to private addresses (notes/remote_guard.py)
    "allow_local_ai": True,     # allow AI base URLs on private addresses, e.g. Ollama on host.docker.internal (notes/ai.py)
    "apps_access": "admins",    # who may create and run apps (kernapps/): off | admins | everyone
    "addresses": {},            # Kern's addresses (see addresses()); empty: one address for everything
}
APPS_ACCESS = ("off", "admins", "everyone")
SIGNUP_MODES = ("closed", "open", "approval")


def get_all() -> dict:
    out = dict(DEFAULTS)
    for s in SiteSetting.objects.exclude(key="setup_complete"):
        if s.key in DEFAULTS:
            out[s.key] = s.value
    return out


def update(values: dict) -> dict:
    """Validate and save the known settings in values; returns the full set."""
    clean = {}
    if "site_name" in values:
        name = str(values["site_name"] or "").strip()[:60]
        clean["site_name"] = name or DEFAULTS["site_name"]
    for k in ("landing_enabled", "allow_git", "allow_mail", "allow_local_mail", "allow_local_git_remotes",
              "allow_local_ai"):
        if k in values:
            clean[k] = bool(values[k])
    if "signup_mode" in values:
        if values["signup_mode"] not in SIGNUP_MODES:
            raise ValueError("Sign-ups must be closed, open or need approval.")
        clean["signup_mode"] = values["signup_mode"]
    if "addresses" in values:
        clean["addresses"] = clean_addresses(values["addresses"])
    if "apps_access" in values:
        if values["apps_access"] not in APPS_ACCESS:
            raise ValueError("Apps must be off, for administrators or for everyone.")
        clean["apps_access"] = values["apps_access"]
    for k, v in clean.items():
        SiteSetting.objects.update_or_create(key=k, defaults={"value": v})
    _addr_cache.clear()
    return get_all()


# ------------------------------------------------------------------ addresses
# Kern answers on one of three layouts (Settings → Server → Addresses, or the setup wizard):
#   {}                                   one address for everything, apps included
#   {"home": …, "apps": …}               one address for Kern (home, notes and mail), apps on their own
#   {"home": …, "notes": …, "mail": …, "apps": …}   each part on its own address
# The web container gives each part its own port and says which one a request came in on
# (X-Kern-Surface, kern/middleware.py); Kern's own address is the home port.
#
# SECURITY: the apps address is what keeps an app's JavaScript off the origin that holds Kern's session
# (with no apps address, apps run at /<slug>/ on Kern's own address). Four addresses also keep notes
# and mail apart. These addresses are the only places sign-in hands a session to (accounts/handoff.py),
# so they are validated strictly: an origin (scheme, host, optional port), no path, query, fragment or
# user info, and all different.

SURFACES = ("home", "notes", "mail", "apps")
_addr_cache: dict = {}
_ADDR_TTL = 5.0
_HOST = re.compile(r"^(\[[0-9a-f:.]+\]|[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*)(:\d{1,5})?$")


def clean_address(value) -> str:
    """``https://notes.example.com`` (or http://, with an optional port) from what was typed, or ValueError."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    try:
        u = urlsplit(raw)
    except ValueError:
        raise ValueError(f"{value} is not an address.") from None
    netloc = (u.netloc or "").lower()
    if u.scheme.lower() not in ("http", "https") or not netloc or "@" in netloc or not _HOST.match(netloc):
        raise ValueError(f"{value} is not an address like https://kern.example.com.")
    if u.path not in ("", "/") or u.query or u.fragment:
        raise ValueError(f"{value}: give just the address, without a path.")
    port = netloc.rsplit(":", 1)[1] if ":" in netloc and not netloc.endswith("]") else None
    if port is not None and not 1 <= int(port) <= 65535:
        raise ValueError(f"{value}: the port is a number from 1 to 65535.")
    return f"{u.scheme.lower()}://{netloc}"


TWO = ("home", "apps")


def clean_addresses(values) -> dict:
    """{} for one address, {home, apps} for Kern on one address and apps on another, or all four."""
    if not values:
        return {}
    if not isinstance(values, dict):
        raise ValueError("Addresses are home, notes, mail and apps.")
    out = {k: clean_address(values.get(k)) for k in SURFACES}
    if not any(out.values()):
        return {}
    given = tuple(k for k in SURFACES if out[k])
    if given == TWO:
        if out["home"] == out["apps"]:
            raise ValueError("Apps need an address of their own, not Kern's.")
        return {k: out[k] for k in TWO}
    if given != SURFACES:
        raise ValueError("Give Kern's address and the apps address, or all four (home, notes, mail and apps), "
                         "or none for a single address.")
    if len(set(out.values())) != len(SURFACES):
        raise ValueError("Each part needs an address of its own.")
    return out


def addresses() -> dict:
    """The four addresses, or {} on a single address. Cached for a few seconds (asked on every request)."""
    now = time.monotonic()
    hit = _addr_cache.get("v")
    if hit and now - hit[0] < _ADDR_TTL:
        return hit[1]
    row = SiteSetting.objects.filter(key="addresses").first()
    try:
        value = clean_addresses(row.value) if row else {}
    except ValueError:
        value = {}  # never act on a stored value that no longer validates
    _addr_cache["v"] = (now, value)
    return value


def separate() -> bool:
    """Each part on its own address (four addresses)."""
    return bool(addresses().get("notes"))


def apps_apart() -> bool:
    """Apps have an address of their own (two or four addresses)."""
    return bool(addresses().get("apps"))


def setup_complete() -> bool:
    return SiteSetting.objects.filter(key="setup_complete", value=True).exists()


def mark_setup_complete() -> None:
    SiteSetting.objects.update_or_create(key="setup_complete", defaults={"value": True})


# ------------------------------------------------------------------ setup code
# Whoever can reach the port first could otherwise claim the server. The setup code is printed in
# the server log (and stored in the data folder), so only someone with access to the server can
# finish setup.


def _token_path() -> Path:
    return Path(settings.DATA_DIR) / "setup_code"


def _new_code() -> bytes:
    """64 random bits as 16 hex digits in groups of four: 1A2B-3C4D-5E6F-7A8B."""
    raw = secrets.token_hex(8).upper()
    return "-".join(raw[i:i + 4] for i in range(0, 16, 4)).encode()


def setup_code() -> str:
    env = os.environ.get("KERN_SETUP_CODE", "").strip()
    if env:
        return env
    return read_or_create(_token_path(), _new_code).decode()


def _normalized(code) -> str:
    """Upper case, without the dashes and spaces people type or leave out."""
    return re.sub(r"[\s-]", "", str(code or "")).upper()


def check_setup_code(given: str) -> bool:
    expected = _normalized(setup_code())
    return bool(expected) and constant_time_compare(_normalized(given), expected)


def retire_setup_code() -> None:
    _token_path().unlink(missing_ok=True)

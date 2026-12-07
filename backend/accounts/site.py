"""Server-wide settings (chosen in the setup wizard, editable by admins) and the setup code."""
import os
import re
import secrets
from pathlib import Path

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
    if "apps_access" in values:
        if values["apps_access"] not in APPS_ACCESS:
            raise ValueError("Apps must be off, for administrators or for everyone.")
        clean["apps_access"] = values["apps_access"]
    for k, v in clean.items():
        SiteSetting.objects.update_or_create(key=k, defaults={"value": v})
    return get_all()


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

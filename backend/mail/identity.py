from __future__ import annotations

from .account import cfg


def my_addresses() -> set[str]:
    """The account's address, its aliases and every "send as" address (mail/identities.py)."""
    from .identities import addresses as identity_addresses

    c = cfg()
    addrs = {c["USERNAME"].lower(), *(a.strip().lower() for a in c["ALIASES"])}
    if c["USERNAME"]:
        addrs |= identity_addresses()
    addrs.discard("")
    return addrs


def my_domain() -> str:
    return cfg()["USERNAME"].rpartition("@")[2].lower() or "localhost"


def is_from_me(from_addr: str, auth: dict | None, *, me: set[str] | None = None, folder_role: str = "") -> bool:
    """Whether a message is your own. The From address alone is not enough: anyone can write yours
    there. Your Sent and Drafts are always yours; anywhere else, mail from your address whose provider
    results show a forgery (mail/risk/auth.spoofed) is treated as anyone else's, so every protection
    still runs on it. Notes to yourself that pass, or that carry no results, stay yours."""
    from .models import FolderRole
    from .risk.auth import spoofed

    me = my_addresses() if me is None else me
    if not from_addr or from_addr not in me:
        return False
    return folder_role in (FolderRole.SENT, FolderRole.DRAFTS) or not spoofed(auth, from_addr)

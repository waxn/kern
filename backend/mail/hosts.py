"""Which mail servers a user may connect to.

SECURITY: users type in an IMAP/SMTP host, and the server connects to it.
Without a check, any Kern user could make the server talk to machines on its
private network (the database, a router's admin page...). Hosts must resolve
only to public addresses unless the administrator allows local mail servers
(Settings → Server, "allow_local_mail").
"""
from __future__ import annotations

import ipaddress
import socket


class HostNotAllowed(ValueError):
    pass


class HostUnresolvable(HostNotAllowed, OSError):
    """The name lookup failed: a typo, or this server's network or DNS is down. Also an OSError,
    so the mail worker treats it as a connection problem. ``temporary`` is True when the resolver
    couldn't answer, False when it answered that there is no such name."""

    def __init__(self, message: str, temporary: bool = False):
        super().__init__(message)
        self.temporary = temporary


def local_allowed() -> bool:
    try:
        from accounts import site

        return bool(site.get_all().get("allow_local_mail"))
    except Exception:
        return False


def _validate(host: str, port: int) -> str:
    host = (host or "").strip()
    if not host or len(host) > 253 or any(c.isspace() for c in host):
        raise HostNotAllowed("Enter a server name like imap.example.com.")
    if not (0 < int(port) < 65536):
        raise HostNotAllowed("That port isn't valid.")
    return host


def resolve(host: str, port: int) -> list[tuple]:
    """Look the host up once and vet every address it has: the (family, sockaddr) pairs to connect to.
    Connecting to exactly these (connect_pinned), instead of handing the name to a library that looks
    it up again, closes the DNS-rebinding window: a name that answers with a public address for the
    check and a private one for the connection gets nowhere."""
    host = _validate(host, port)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise HostUnresolvable(f"Couldn't find {host} ({exc.strerror}). Check the spelling and the server's network.",
                               temporary=exc.errno == socket.EAI_AGAIN) from None
    if not infos:
        raise HostUnresolvable(f"Couldn't find {host}.")
    if not local_allowed():
        for info in infos:
            ip = ipaddress.ip_address(info[4][0].split("%")[0])
            if not ip.is_global:
                raise HostNotAllowed(f"{host} is on a private network. An administrator can allow local mail servers "
                                     "in Settings → Server.")
    return [(info[0], info[4]) for info in infos]


def check(host: str, port: int) -> None:
    """Raises unless the host may be connected to (with local servers allowed: any well-formed name)."""
    if local_allowed():
        _validate(host, port)
        return
    resolve(host, port)


def connect_pinned(addresses: list[tuple], timeout: float | None) -> socket.socket:
    """A TCP connection to the first of resolve()'s addresses that answers (like
    socket.create_connection, but never looking the name up again)."""
    last: OSError | None = None
    for family, sockaddr in addresses:
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            sock.settimeout(timeout)
            sock.connect(sockaddr)
            return sock
        except OSError as exc:
            sock.close()
            last = exc
    raise last or OSError("no address to connect to")

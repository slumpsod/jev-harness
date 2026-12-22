"""Is anything listening at a URL? Asked before a request whose only purpose is to show whether a server is up.

Windows retries a refused connection for ~2 s before it says so, even to 127.0.0.1. With several model servers in the
config and most of them off, the dashboard's status took 30-40 s (measured 2026-12-21), its polls piled up, and they
used every connection the browser allows to one site (6), so a chat message waited in the browser and was never sent.
A server on this machine that is up accepts at once, however busy it is: the system accepts for it.
"""
from __future__ import annotations

import socket
import urllib.parse

LOCAL = ("127.0.0.1", "localhost", "::1")
CONNECT_SECONDS = 0.5


def accepts(url: str, timeout: float = CONNECT_SECONDS) -> bool:
    """False: `url` is on this machine and nothing accepts a connection there. True: something does, or the server is on
    another machine (not tested: a slow network is no proof that it is down)."""
    try:
        u = urllib.parse.urlsplit(str(url))
        host, port = u.hostname or "", u.port or (443 if u.scheme == "https" else 80)
    except ValueError:
        return False
    if host not in LOCAL:
        return True
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False

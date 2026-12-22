"""The dashboard's status with most model servers off, and the page it serves.

Live (2026-12-21): eight model servers in the config and one running. Windows takes ~2 s to refuse a connection to a
port nothing listens at, the servers were asked one after another, and /api/status took 30-40 s. The page asked every 5 s
regardless, so its polls held all 6 connections a browser allows, and two chat messages were never sent."""
from __future__ import annotations

import gzip
import socket
import time

from test_dashboard_ui import browse, dashboard  # noqa: F401 - fixtures
from test_web import auth, make_client

from jevh import context as ctxwin
from jevh import settings as usersettings
from jevh.reach import accepts
from jevh.web import server


def free_ports(n: int) -> list[int]:
    socks = [socket.socket() for _ in range(n)]
    for s in socks:
        s.bind(("127.0.0.1", 0))
    ports = [s.getsockname()[1] for s in socks]
    for s in socks:
        s.close()
    return ports


def test_status_and_settings_are_quick_with_many_servers_off(cfg, monkeypatch):
    ports = free_ports(8)
    for i, port in enumerate(ports):
        monkeypatch.setitem(cfg.providers, f"off{i}", {"type": "openai", "base_url": f"http://127.0.0.1:{port}/v1",
                                                       "engine": {"command": ["x"], "model": f"m{i}"}})
    monkeypatch.setattr(server, "gpus", lambda: [])
    client, _ = make_client(cfg)
    t = time.perf_counter()
    st = client.get("/api/status", headers=auth()).json()
    took = time.perf_counter() - t
    assert not any(s["name"].startswith("off") for s in st["servers"])
    assert took < 4, f"/api/status took {took:.1f} s"
    t = time.perf_counter()
    got = client.get("/api/config", headers=auth()).json()
    took = time.perf_counter() - t
    assert {e["state"] for e in got["engines"] if e["provider"].startswith("off")} == {"stopped"}
    assert took < 4, f"/api/config took {took:.1f} s"


def test_accepts_tells_a_listening_port_from_a_free_one_and_leaves_other_machines_alone():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        assert accepts(f"http://127.0.0.1:{s.getsockname()[1]}/v1")
    assert not accepts(f"http://127.0.0.1:{free_ports(1)[0]}")
    assert accepts("https://models.example.com/v1")     # not asked


def test_a_quick_no_is_not_remembered_for_a_model_call(monkeypatch):
    url = f"http://127.0.0.1:{free_ports(1)[0]}/v1"
    assert ctxwin.server_props(url, quick=True) is None
    assert ctxwin.server_root(url) not in ctxwin._PROPS
    assert usersettings._discover("x", {"base_url": url}, 2.0) == []


def test_the_page_is_compressed_and_not_sent_twice(cfg):
    client, app = make_client(cfg)
    plain = client.get("/", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers and app.state.token in plain.text
    packed = client.get("/", headers={"Accept-Encoding": "gzip"})
    assert packed.headers["content-encoding"] == "gzip" and packed.text == plain.text
    assert int(packed.headers["content-length"]) == len(gzip.compress(plain.content, 6)) < len(plain.content) / 3
    again = client.get("/", headers={"If-None-Match": packed.headers["etag"]})
    assert again.status_code == 304 and not again.content
    assert client.get("/", headers={"If-None-Match": 'W/"old"'}).status_code == 200   # another launch's page (its token)


def test_a_slow_status_is_never_asked_twice_at_once(dashboard, browse):  # noqa: F811
    """The page's polls must leave connections for the chat."""
    def body(page):
        page.add_init_script("""const real = window.setInterval; window.setInterval = (f, ms) => real(f, Math.min(ms, 100));
          const ask = window.fetch; window.asked = 0;
          window.fetch = (u, o) => String(u).startsWith("/api/status") ? (window.asked++, new Promise(() => {})) : ask(u, o);""")
        page.goto(dashboard)
        page.wait_for_function("window.asked > 0")
        page.wait_for_timeout(1000)
        assert page.evaluate("window.asked") == 1
    browse(body)

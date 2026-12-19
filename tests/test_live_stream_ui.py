"""The page's live stream in a real browser: a quiet stream still pings, a connection gone silent (a sleep, Wi-Fi
or Tailscale changing) is dropped and made again, and a page counting events of an earlier run of the dashboard
starts again from the top instead of waiting for the count to catch up. Skipped without Playwright's Chromium."""
import pytest

pytest.importorskip("playwright.sync_api")
pytest.importorskip("uvicorn")

from test_dashboard_ui import browse, serve  # noqa: E402,F401
from conftest import py  # noqa: E402


@pytest.fixture
def dashboard(cfg, monkeypatch):
    import jevh.web.server as srv
    monkeypatch.setattr(srv, "PING_SECONDS", 0.3)
    yield from serve(cfg, [py("final('ok')")])


def test_a_quiet_stream_pings_and_a_silent_one_is_made_again(dashboard, browse):
    def flow(page):
        page.goto(dashboard)
        page.wait_for_selector(".hello")
        page.wait_for_function("LIVE.es && LIVE.es.readyState === 1")
        t0 = page.evaluate("LIVE.heard")
        page.wait_for_function(f"LIVE.heard > {t0}", timeout=5000)         # pings arrive with nothing happening

        # a dead connection: nothing arrives for longer than the page waits (here: the limit cut to 1 ms, so any gap
        # between two pings counts; the watchdog looks every 5 s)
        page.evaluate("window._old = LIVE.es; LIVE.quiet = 1")
        page.wait_for_function("LIVE.es && LIVE.es !== window._old && LIVE.es.readyState === 1", timeout=12000)
        page.evaluate("LIVE.quiet = 40000")
        assert page.evaluate("window._old.readyState") == 2                 # the dead one was closed

        page.evaluate("S.lastSeq = 99999; window._old = LIVE.es; reconnect()")    # counting an earlier run's events
        page.wait_for_function("S.lastSeq < 99999 && LIVE.es !== window._old", timeout=5000)
    browse(flow)

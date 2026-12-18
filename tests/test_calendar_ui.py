"""The Calendar page in a real browser: the month grid, add a task for a day, run it now, read what the run did,
edit and remove it. Skipped when Playwright's Chromium isn't installed."""
from datetime import date, timedelta

import pytest

pytest.importorskip("playwright.sync_api")
pytest.importorskip("uvicorn")

from test_dashboard_ui import browse, serve  # noqa: E402,F401  (browse is a fixture; importing it registers it)
from conftest import py  # noqa: E402


@pytest.fixture
def cal_dashboard(cfg):
    yield from serve(cfg, [py("final('the brief is done')")])


def test_the_calendar_page_adds_runs_edits_and_removes_a_task(cal_dashboard, browse):
    tomorrow = (date.today() + timedelta(days=1)).isoformat()

    def work(page):
        page.on("dialog", lambda d: d.accept())          # (the delete asks to be sure)
        page.goto(cal_dashboard)
        page.click('[data-page="calendar"]')

        # the month grid: six weeks of days, today marked
        page.wait_for_selector("#page-calendar:not([hidden]) .calcell")
        assert page.locator(".calcell").count() == 42
        assert page.locator(".calcell.today").count() == 1

        page.click('#calacts [data-calact="add"]')
        page.fill('#calform [name="name"]', "Morning mail")
        page.fill('#calform [name="prompt"]', "Summarize my unread mail")
        page.fill('#calform [name="on"]', tomorrow)
        page.fill('#calform [name="at"]', "08:30")
        page.click("#calok")

        # the day panel jumps to that day and shows the task
        page.wait_for_selector('.cec h3:has-text("Morning mail")')
        assert page.locator(f'.calcell[data-cald="{tomorrow}"]').count() == 1
        assert page.locator(f'.calcell[data-cald="{tomorrow}"] .calev').count() == 1

        # run it now, open its runs, read the answer
        page.click('.cec [data-calact="run"]')
        page.click('.cec [data-calact="runs"]')
        page.wait_for_selector('.calrun .badge.ok', timeout=60000)
        assert "the brief is done" in page.inner_text(".calruns")

        # edit: rename it
        page.click('.cec [data-calact="edit"]')
        page.fill('#calform [name="name"]', "Mail check")
        page.click("#calok")
        page.wait_for_selector('.cec h3:has-text("Mail check")')

        # remove it
        page.click('.cec [data-calact="delete"]')
        page.wait_for_selector(".cec", state="detached")
        assert not page.errors

    browse(work)

"""The Blueprint page in a real browser: draw a team (place assistants, describe their parts, wire the order),
save it, run it with a request, read what each worker did, save the team as a block, and remove it.
Skipped when Playwright's Chromium isn't installed."""
import pytest

pytest.importorskip("playwright.sync_api")
pytest.importorskip("uvicorn")

from test_dashboard_ui import browse, serve  # noqa: E402,F401  (browse is a fixture; importing it registers it)
from conftest import py  # noqa: E402


@pytest.fixture
def dashboard(cfg):
    yield from serve(cfg, [py("final('Checked the mail.')")] * 8)


def test_the_blueprint_page_draws_runs_and_removes_a_team(dashboard, browse):
    browse(lambda page: _flow(page, dashboard))


def _flow(page, url):
    page.on("dialog", lambda d: d.accept())
    page.goto(url)
    page.wait_for_selector(".hello")
    page.click('.rail [data-page="blueprint"]')
    page.wait_for_selector("#bptitle")
    page.wait_for_selector("#bp .empty")
    assert "No blueprints yet" in page.inner_text("#bp .empty")

    # -- draw a team: create, place two assistants, describe their parts, wire the order --------------
    page.click('[data-bpact="new"]')
    page.fill('#bpnewform [name="name"]', "Ship it")
    page.fill('#bpnewform [name="description"]', "Research, then build")
    page.click("#bpnewok")
    page.wait_for_selector("#bpcanvas")
    assert page.locator("#bpcanvas .bpnode").count() == 1     # (the new blueprint starts with one node)

    page.click("#bpaddagent")                                 # a second assistant
    page.wait_for_function("document.querySelectorAll('#bpcanvas .bpnode').length === 2")

    page.click('#bpcanvas .bpnode >> nth=0')                  # select the first: describe it
    page.fill('[data-bpinsp] [data-nf="title"]', "Research")
    page.select_option('[data-bpinsp] [data-nf="persona"]', "daily_assistant")
    page.fill('[data-bpinsp] [data-nf="desc"]', "look the topic up and write down what matters")
    page.wait_for_selector('#bpcanvas .bpnode:has-text("daily_assistant")')

    page.click('#bpcanvas .bpnode >> nth=1')                  # and the second
    page.fill('[data-bpinsp] [data-nf="title"]', "Build")
    page.select_option('[data-bpinsp] [data-nf="persona"]', "high_end_dev")
    page.fill('[data-bpinsp] [data-nf="desc"]', "build the page from the notes")

    page.click('#bpcanvas .bpnode >> nth=0 >> .bpport.out')   # wire: first into second
    page.click('#bpcanvas .bpnode >> nth=1 >> .bpport.in')
    page.wait_for_function("document.querySelectorAll('#bpwires path[data-bpw]').length === 1")

    page.click("#bpsave")                                     # save the team
    page.wait_for_selector(".toast:has-text('saved')")
    page.click('[data-bpact="back"]')
    page.wait_for_selector("#bp .bpcards .bpc")
    card = page.inner_text("#bp .bpcards .bpc")
    assert "Ship it" in card and "2 nodes, 1 wire" in card and "never run" in card

    # -- run it: the team works in order, and the run is kept ------------------------------------------------
    page.click('#bp [data-bpact="run"]')
    page.wait_for_selector("#bprundlg[open]")
    team = page.inner_text("#bprunteam")
    assert "Ship it" in team and "Research" in team and "Build" in team
    page.fill('#bprunform [name="request"]', "ship the landing page")
    page.click("#bprunok")
    page.wait_for_selector(".toast:has-text('finished')", timeout=30000)
    assert "Ship it" in page.inner_text(".toast")

    page.click('#bp [data-bpact="runs"]')
    page.wait_for_selector("#bp .bpruns .bprun .badge.ok", timeout=10000)
    runs_text = page.inner_text("#bp .bpruns")
    assert "Checked the mail." in runs_text                    # (the scripted worker's answer)
    assert page.locator('#bp [data-bpact="session"]').count() >= 1

    # -- watch what the workers did: each line under its worker, on the card and in the editor --------------------
    page.click('#bp [data-bpact="watch"]')
    page.wait_for_selector('#bp .bpwatch .bpact', timeout=10000)
    feed = page.inner_text("#bp .bpwatch")
    assert "Research" in feed and "Build" in feed and "Check" in feed           # who did it
    assert "Started" in feed and "Finished" in feed                              # and what they did
    whole = page.locator("#bp .bpwatch .bpact").count()
    page.click('#bp [data-bpact="edit"]')
    page.wait_for_selector("#bpcanvas")
    page.wait_for_selector('.bpwatch.tall .bpact')
    assert page.locator(".bpwatch.tall .bpact").count() == whole                 # the whole team, nothing selected
    page.click('#bpcanvas .bpnode:has-text("Research")')
    page.wait_for_function(f"document.querySelectorAll('.bpwatch.tall .bpact').length < {whole}")
    assert "this worker" in page.inner_text("#bpwatchwho")
    assert page.locator(".bpwatch.tall .bpact .badge").count() == 0              # (one worker: no name on each line)
    page.click('[data-bpact="back"]')
    page.wait_for_selector("#bp .bpcards .bpc")

    # -- save it as a block, then remove it -------------------------------------------------------------------
    page.click('#bp [data-bpact="block"]')
    page.wait_for_selector('#bp [data-bpact="block"]:has-text("Un-block")')

    page.click('#bp [data-bpact="delete"]')                    # (the confirm is accepted)
    page.wait_for_selector("#bp .empty", timeout=10000)


def test_run_options_are_chosen_on_the_page_and_saved(dashboard, browse, cfg):
    browse(lambda page: _options(page, dashboard, cfg))


def _options(page, url, cfg):
    from jevh.blueprint import Blueprints
    page.on("dialog", lambda d: d.accept())
    page.goto(url)
    page.wait_for_selector(".hello")
    page.click('.rail [data-page="blueprint"]')
    page.wait_for_selector("#bptitle")
    page.click('[data-bpact="new"]')
    page.fill('#bpnewform [name="name"]', "Led team")
    page.click("#bpnewok")
    page.wait_for_selector("#bpcanvas")
    page.click("#bpcanvas", position={"x": 600, "y": 380})    # (the background: nothing selected)
    page.wait_for_selector("#bpopts")                         # (nothing selected: how the team runs)
    assert "Pipeline" in page.inner_text("#bpopts") and page.locator('[data-bpopt="on_fail"]').count() == 1
    page.select_option('[data-bpopt="parallel"]', "2")
    page.select_option('[data-bpopt="mode"]', "lead")
    page.wait_for_selector('[data-bpopt="lead_persona"]')     # (lead mode shows who leads, not the failure choice)
    assert page.locator('[data-bpopt="on_fail"]').count() == 0
    page.select_option('[data-bpopt="lead_persona"]', "daily_assistant")
    page.click("#bpsave")
    page.wait_for_selector(".toast:has-text('saved')")
    b = [x for x in Blueprints(cfg.workspace / "blueprint.db").blueprints() if x["name"] == "Led team"][0]
    assert b["options"] == {"parallel": 2, "mode": "lead", "lead_persona": "daily_assistant"}


def test_several_nodes_wired_into_a_lead_node(dashboard, browse, cfg):
    browse(lambda page: _lead(page, dashboard, cfg))


def _lead(page, url, cfg):
    from jevh.blueprint import Blueprints
    page.on("dialog", lambda d: d.accept())
    page.goto(url)
    page.wait_for_selector(".hello")
    page.click('.rail [data-page="blueprint"]')
    page.wait_for_selector("#bptitle")
    page.click('[data-bpact="new"]')
    page.fill('#bpnewform [name="name"]', "Studio")
    page.click("#bpnewok")
    page.wait_for_selector("#bpcanvas")
    for _ in range(2):
        page.click("#bpaddagent")
    page.wait_for_function("document.querySelectorAll('#bpcanvas .bpnode').length === 3")
    for i, title in enumerate(["Art", "Code", "Director"]):
        page.click(f'#bpcanvas .bpnode >> nth={i}')
        page.fill('[data-bpinsp] [data-nf="title"]', title)
    for i in (0, 1):                                          # Art and Code both wired into Director
        page.click(f'#bpcanvas .bpnode >> nth={i} >> .bpport.out')
        page.click('#bpcanvas .bpnode >> nth=2 >> .bpport.in')
    page.wait_for_function("document.querySelectorAll('#bpwires path[data-bpw]').length === 2")
    page.click('#bpcanvas .bpnode >> nth=2')
    page.check('[data-bpinsp] [data-nf="lead"]')
    page.wait_for_selector('#bpcanvas .bpnode >> nth=2 >> .bplead')
    assert "Team: Art, Code" in page.inner_text("[data-bpinsp]")
    assert "in Director's team" in page.inner_text('#bpcanvas .bpnode >> nth=0')
    page.click("#bpsave")
    page.wait_for_selector(".toast:has-text('saved')")
    b = [x for x in Blueprints(cfg.workspace / "blueprint.db").blueprints() if x["name"] == "Studio"][0]
    assert [n["title"] for n in b["nodes"] if n.get("lead")] == ["Director"] and len(b["edges"]) == 2
    page.click("#bprunbtn")                                   # run it: the lead's turn and its team, in the log
    page.wait_for_selector("#bprundlg[open]")
    page.fill('#bprunform [name="request"]', "make the game")
    page.click("#bprunok")
    page.wait_for_selector(".toast:has-text('Studio')", timeout=30000)

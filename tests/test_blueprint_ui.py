"""The Blueprint page in a real browser: draw a team (add assistants, say what each does, connect them), save it, run it
with a request, watch it and read the results, reuse the team as a step, and remove it. Also: unsaved work survives a
refresh, a loop is refused in words, the page offers 4 and 8 at once, the starter teams, dark and phone layouts.
Skipped when Playwright's Chromium isn't installed."""
import json
import urllib.request

import pytest

pytest.importorskip("playwright.sync_api")
pytest.importorskip("uvicorn")

from test_dashboard_ui import browse, serve  # noqa: E402,F401  (browse is a fixture; importing it registers it)
from conftest import py  # noqa: E402
from jevh.blueprint import Blueprints  # noqa: E402


@pytest.fixture
def dashboard(cfg):
    yield from serve(cfg, [py("final('Checked the mail.')")] * 8)


def _open(page, url):
    page.on("dialog", lambda d: d.accept())
    page.goto(url)
    page.wait_for_selector(".hello")
    page.click('.rail [data-page="blueprint"]')
    page.wait_for_selector("#bp .bphero, #bp .bpcards")


def _new(page, name, tpl="blank", description=""):
    page.click('#bpacts [data-bpact="new"]')
    page.click(f'#bpnewtpls .bptpl:has([value="{tpl}"])')
    page.fill('#bpnewform [name="name"]', name)
    page.fill('#bpnewform [name="description"]', description)
    page.click("#bpnewok")
    page.wait_for_selector("#bpcanvas .bpnode")


def _save(page):
    page.click("#bpsave")
    page.wait_for_selector("#bpsave:disabled")
    assert "Saved" in page.inner_text(".bpdirty")


def _saved(cfg, name):
    return [x for x in Blueprints(cfg.workspace / "blueprint.db").blueprints() if x["name"] == name][0]


def _wires(page, n):
    page.wait_for_function(f"document.querySelectorAll('#bpwires path[data-bpw]').length === {n}")


def _seed(cfg, *names):
    bps = Blueprints(cfg.workspace / "blueprint.db")
    return [bps.save(n, [{"id": "a", "kind": "agent", "title": "Alpha", "desc": "one", "x": 60, "y": 50},
                         {"id": "b", "kind": "agent", "title": "Beta", "desc": "two", "x": 340, "y": 50}],
                     [{"from": "a", "to": "b"}]) for n in names]


def test_the_blueprint_page_draws_runs_and_removes_a_team(dashboard, browse):
    browse(lambda page: _flow(page, dashboard))


def _flow(page, url):
    _open(page, url)
    assert "Put a team of assistants on a job" in page.inner_text("#bp .bphero")
    assert page.locator("#bp .bphero .bptpl").count() == 4                       # (what to start from, right there)

    # -- draw a team: create, add a second assistant, say what each does, connect them --------------
    _new(page, "Ship it", description="Research, then build")
    assert page.locator("#bpcanvas .bpnode").count() == 1     # (the new blueprint starts with one assistant, selected)
    page.fill('[data-bpinsp] [data-nf="title"]', "Research")
    page.select_option('[data-bpinsp] [data-nf="persona"]', "daily_assistant")
    page.fill('[data-bpinsp] [data-nf="desc"]', "look the topic up and write down what matters")
    page.wait_for_selector('#bpcanvas .bpnode:has-text("daily_assistant")')

    page.click("#bpaddagent")                                 # a second one: selected, and it says it has no part yet
    page.wait_for_function("document.querySelectorAll('#bpcanvas .bpnode').length === 2")
    assert "Not told what to do yet" in page.inner_text("#bpcanvas .bpnode >> nth=1")
    page.fill('[data-bpinsp] [data-nf="title"]', "Build")
    page.select_option('[data-bpinsp] [data-nf="persona"]', "high_end_dev")
    page.fill('[data-bpinsp] [data-nf="desc"]', "build the page from the notes")

    page.click('#bpcanvas .bpnode >> nth=0 >> .bpport.out')   # connect: the dot, then anywhere on the next one
    page.wait_for_selector("#bpcanvashint:has-text('should work after Research')")
    page.click('#bpcanvas .bpnode >> nth=1')
    _wires(page, 1)
    assert [x.inner_text() for x in page.locator("#bpcanvas .bpnode .n").all()] == ["1", "2"]   # (the order they work in)
    assert "Unsaved changes" in page.inner_text(".bpdirty")
    _save(page)
    page.click('[data-bpact="back"]')
    card = page.inner_text("#bp .bpcards .bpc")
    assert "Ship it" in card and "2 assistants, one at a time" in card and "Not run yet" in card

    # -- run it: the team works in order, and the result opens when it is done ------------------------------------
    page.click('#bp [data-bpact="run"]')
    page.wait_for_selector("#bprundlg[open]")
    assert "Research" in page.inner_text("#bprunteam") and "Build" in page.inner_text("#bprunteam")
    page.click("#bprunok")                                    # (nothing asked: said in the dialog, not run)
    page.wait_for_selector("#bprunerr:has-text('Write what the team should do')")
    page.fill('#bprunform [name="request"]', "ship the landing page")
    page.click("#bprunok")
    page.wait_for_selector(".toast:has-text('finished')", timeout=30000)
    page.wait_for_selector("#bp .bpruns .bprun .badge.ok", timeout=10000)
    runs_text = page.inner_text("#bp .bpruns")
    assert "Checked the mail." in runs_text and "You asked: ship the landing page" in runs_text
    assert "Research" in runs_text and "Finished" in runs_text
    assert page.locator('#bp [data-bpact="session"]').count() >= 1
    page.click('#bp .bpc [data-bpact="run"]')                 # the same request again is one click
    page.click("#bprunlast")
    assert page.input_value('#bprunform [name="request"]') == "ship the landing page"
    page.click("#bpruncancel")

    # -- what the assistants did: each line under its assistant, on the card and in the editor --------------------
    page.click('#bp [data-bpact="watch"]')
    page.wait_for_selector('#bp .bpwatch .bpact', timeout=10000)
    feed = page.inner_text("#bp .bpwatch")
    assert "Research" in feed and "Build" in feed and "Check" in feed           # who did it
    assert "Started" in feed and "Finished" in feed                              # and what they did
    whole = page.locator("#bp .bpwatch .bpact").count()
    page.click('#bp [data-bpact="edit"]')
    page.wait_for_selector("#bplow .bprun")                                      # (it has run: its results are first)
    page.wait_for_selector("#bpcanvas .bpnode.st-ok:has-text('Research')")      # (and how each one ended)
    page.click('[data-bplow="activity"]')
    page.wait_for_selector('.bpwatch.tall .bpact')
    assert page.locator(".bpwatch.tall .bpact").count() == whole                 # the whole team, nothing selected
    page.click('#bpcanvas .bpnode:has-text("Research")')
    page.wait_for_function(f"document.querySelectorAll('.bpwatch.tall .bpact').length < {whole}")
    assert "Only Research" in page.inner_text("#bpwatchwho")
    assert page.locator(".bpwatch.tall .bpact .badge").count() == 0              # (one assistant: no name on each line)
    page.click('[data-bpact="back"]')

    # -- reuse it as a step, then remove it -------------------------------------------------------------------
    page.click("#bp .bpmore summary")
    page.click('#bp [data-bpact="block"]')
    page.wait_for_selector('#bp .bpc .blk:has-text("reusable")')
    page.click("#bp .bpmore summary")
    page.click('#bp [data-bpact="delete"]')                    # (the confirm is accepted)
    page.wait_for_selector("#bp .bphero", timeout=10000)
    assert page.errors == []


def test_run_options_are_chosen_on_the_page_and_saved(dashboard, browse, cfg):
    browse(lambda page: _options(page, dashboard, cfg))


def _options(page, url, cfg):
    _open(page, url)
    _new(page, "Led team")
    page.click("#bpcanvas", position={"x": 600, "y": 380})    # (the background: nothing selected, the team's settings)
    page.wait_for_selector("#bpopts")
    assert page.locator('[data-bpopt="on_fail"]').count() == 1
    choices = page.locator('[data-bpopt="parallel"] option').evaluate_all("o => o.map(x => x.value)")
    assert choices == ["", "1", "2", "4", "8"]
    assert "one at a time" in page.inner_text('[data-bpopt="parallel"] option >> nth=0')
    for n in ("4", "8"):                                      # both are kept as chosen, all the way to the store
        page.select_option('[data-bpopt="parallel"]', n)
        _save(page)
        assert _saved(cfg, "Led team")["options"] == {"parallel": int(n)}
    page.select_option('[data-bpopt="mode"]', "lead")
    page.wait_for_selector('[data-bpopt="lead_persona"]')     # (a leader: who leads, not the failure choice)
    assert page.locator('[data-bpopt="on_fail"]').count() == 0
    page.select_option('[data-bpopt="lead_persona"]', "daily_assistant")
    _save(page)
    assert _saved(cfg, "Led team")["options"] == {"parallel": 8, "mode": "lead", "lead_persona": "daily_assistant"}
    assert page.errors == []


def test_the_page_says_what_the_choice_means_for_this_team_and_model_server(dashboard, browse, cfg, monkeypatch):
    from jevh import context as ctxwin
    monkeypatch.setattr(ctxwin, "server_props", lambda url, **k: {"context": 131072, "slots": 4, "model": "m"})
    cfg.providers["p"] = {"type": "openai", "base_url": "http://127.0.0.1:9/v1"}
    cfg.models = {"strong": {"provider": "p", "model": "m"}}
    Blueprints(cfg.workspace / "blueprint.db").save(
        "Wide", [{"id": f"n{i}", "kind": "agent", "title": f"W{i}", "x": 60, "y": 60} for i in range(6)], [])

    def go(page):
        _open(page, dashboard)
        page.click('#bp [data-bpact="edit"]')
        page.wait_for_selector("#bpopts")
        page.select_option('[data-bpopt="parallel"]', "4")
        assert "Your model answers" not in page.inner_text("#bpparhint")
        page.select_option('[data-bpopt="parallel"]', "8")
        said = page.inner_text("#bpparhint")
        assert "at most 6 can work" in said and "answers 4 at a time" in said and "wait for their turn" in said
        page.click("#bptidy")                                 # (six on one spot: lined up, none on another)
        spots = page.locator("#bpcanvas .bpnode").evaluate_all("n => n.map(x => x.style.left + x.style.top)")
        assert len(set(spots)) == 6
    browse(go)


def test_unsaved_work_survives_a_refresh_and_is_what_runs(dashboard, browse, cfg):
    """Before: any change to any blueprint (a run starting was one) redrew the editor from the store. Two assistants
    just added were gone, and Run ran the older drawing."""
    one, other = _seed(cfg, "Mine", "Other")

    def go(page):
        _open(page, dashboard)
        page.click(f'#bp [data-bpact="edit"][data-id="{one["id"]}"]')
        page.click("#bpaddagent")
        page.fill('[data-bpinsp] [data-nf="title"]', "Gamma")
        Blueprints(cfg.workspace / "blueprint.db").save("Other, renamed", other["nodes"], other["edges"], bid=other["id"])
        page.evaluate("refreshBlueprint(true)")
        page.wait_for_function("bpFind(%d).name === 'Other, renamed'" % other["id"])
        assert page.locator("#bpcanvas .bpnode").count() == 3
        assert page.evaluate("document.activeElement.dataset.nf") == "title"     # (nor is the box being typed in taken away)
        # the same blueprint changed elsewhere: said, and mine is kept
        Blueprints(cfg.workspace / "blueprint.db").save("Mine too", one["nodes"], one["edges"], bid=one["id"])
        page.evaluate("refreshBlueprint(true)")
        page.wait_for_selector("#bpnotes:has-text('changed somewhere else')")
        assert page.locator("#bpcanvas .bpnode").count() == 3
        assert page.inner_text("#bprunbtn") == "Save and run"
        page.click("#bprunbtn")
        page.wait_for_selector("#bprundlg[open]")
        page.fill('#bprunform [name="request"]', "go")
        page.click("#bprunok")
        page.wait_for_selector(".toast:has-text('finished')", timeout=30000)
        assert page.locator("#bpcanvas .bpnode").count() == 3
        page.wait_for_selector("#bplow .bprun:has-text('Gamma')")                # (the new one worked too)
    browse(go)
    assert len(_saved(cfg, "Mine")["nodes"]) == 3


def test_connecting_by_ticking_dragging_and_a_loop_is_refused_in_words(dashboard, browse, cfg):
    _seed(cfg, "Pair")

    def go(page):
        _open(page, dashboard)
        page.click('#bp [data-bpact="edit"]')
        a, b = page.locator("#bpcanvas .bpnode >> nth=0"), page.locator("#bpcanvas .bpnode >> nth=1")
        a.click()
        page.click('[data-bpafter="b"]')                      # (Beta already works after Alpha)
        page.wait_for_selector("#bperr:has-text('already works after')")
        assert "Beta" in page.inner_text("#bperr") and not page.is_checked('[data-bpafter="b"]')
        b.click()
        page.uncheck('[data-bpafter="a"]')                    # untick: disconnected
        _wires(page, 0)
        dot, to = page.locator("#bpcanvas .bpport.out >> nth=0").bounding_box(), b.bounding_box()
        page.mouse.move(dot["x"] + 9, dot["y"] + 9)           # drag from the dot onto the other: connected
        page.mouse.down()
        page.mouse.move(to["x"] + 80, to["y"] + 30, steps=5)
        page.mouse.up()
        _wires(page, 1)
        page.locator("#bpwires path[data-bpw]").dispatch_event("click")          # click the line: gone
        _wires(page, 0)
        page.click("#bpcanvas .bpport.out >> nth=0")          # Esc ends connecting, not the page
        page.keyboard.press("Escape")
        assert page.is_visible("#bpcanvas") and page.locator("#bpcanvas.wiring").count() == 0
        page.fill("#bpname", " ")
        page.click("#bpsave")
        page.wait_for_selector("#bperr:has-text('name first')")
        assert page.errors == []
    browse(go)


def test_every_starter_team_can_be_made_and_saved(dashboard, browse, cfg):
    def go(page):
        _open(page, dashboard)
        for tpl, n, wires in [("research", 3, 2), ("build", 3, 2), ("led", 3, 2)]:
            _new(page, f"T {tpl}", tpl)
            assert page.locator("#bpcanvas .bpnode").count() == n
            _wires(page, wires)
            page.click('[data-bpact="back"]')
            page.wait_for_selector(f"#bp .bpc:has-text('T {tpl}')")
    browse(go)
    assert _saved(cfg, "T research")["options"] == {"parallel": 2}
    assert [n["title"] for n in _saved(cfg, "T led")["nodes"] if n.get("lead")] == ["Leader"]


def test_a_page_newer_than_the_running_server_offers_only_what_it_keeps(dashboard, browse, cfg):
    """The page is read from disk at each load, the server only at a restart: right after an update an older server
    would quietly turn 8 into 2."""
    _seed(cfg, "Pair")

    def go(page):
        page.route("**/api/blueprint/limits", lambda r: r.fulfill(status=404, body='{"detail": "Not Found"}'))
        _open(page, dashboard)
        page.click('#bp [data-bpact="edit"]')
        page.wait_for_selector("#bpopts")
        assert page.locator('[data-bpopt="parallel"] option').evaluate_all("o => o.map(x => x.value)") == ["", "1", "2"]
    browse(go)


def test_a_page_opened_mid_run_shows_how_far_it_is(cfg, browse):
    from contextlib import contextmanager
    serving = contextmanager(serve)
    b = _seed(cfg, "Slow")[0]
    with serving(cfg, [py("import time\ntime.sleep(3)"), py("final('done')")]) as url:
        def go(page):
            req = urllib.request.Request(url + "api/blueprint/run", method="POST",
                                         data=json.dumps({"id": b["id"], "request": "go"}).encode(),
                                         headers={"Content-Type": "application/json", "X-Jevh-Token": "t"})
            urllib.request.urlopen(req, timeout=10).read()
            page.wait_for_timeout(1000)
            _open(page, url)                                  # (the first assistant's start came before this page did)
            page.wait_for_selector("#bp .bpprog:has-text('Working: Alpha')", timeout=8000)
            assert "of 2 done" in page.inner_text("#bp .bpprog")
            page.click('#bp [data-bpact="edit"]')
            page.wait_for_selector("#bpcanvas .bpnode.st-running")
            page.click('#bptools [data-bpact="stop"]')        # (Stop is in the editor too)
            page.wait_for_selector(".toast:has-text('was stopped')", timeout=30000)
        browse(go)


@pytest.mark.parametrize("scheme,width", [("dark", 390), ("light", 390), ("dark", 1400)])
def test_the_page_fits_a_phone_and_both_schemes(dashboard, browse, cfg, scheme, width):
    _seed(cfg, "Pair")

    def go(page):
        page.emulate_media(color_scheme=scheme)
        page.set_viewport_size({"width": width, "height": 844})
        _open(page, dashboard)
        wide = ("[...document.querySelectorAll('#bp *')].filter(e => !e.closest('.bpcanvas') && e.offsetParent && "
                "e.getBoundingClientRect().right > innerWidth + 1).map(e => e.className || e.tagName)")
        assert page.evaluate(wide) == []
        page.click('#bp [data-bpact="edit"]')
        page.click("#bpcanvas .bpnode >> nth=0")
        assert page.evaluate(wide) == []
        # an assistant's box is solid (the lines do not show through) and its text reads against it
        node = page.evaluate("""() => { const n = document.querySelector('.bpnode'), c = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
            const lum = (css) => { c.fillStyle = css; c.fillRect(0, 0, 1, 1); const [r, g, b, a] = c.getImageData(0, 0, 1, 1).data; return {l: (r + g + b) / 3, a}; };
            const v = getComputedStyle(n); return {ink: lum(v.color), back: lum(v.backgroundColor)}; }""")
        assert node["back"]["a"] == 255 and abs(node["ink"]["l"] - node["back"]["l"]) > 110
    browse(go)


def test_several_nodes_wired_into_a_lead_node(dashboard, browse, cfg):
    browse(lambda page: _lead(page, dashboard, cfg))


def _lead(page, url, cfg):
    _open(page, url)
    _new(page, "Studio")
    for _ in range(2):
        page.click("#bpaddagent")
    page.wait_for_function("document.querySelectorAll('#bpcanvas .bpnode').length === 3")
    for i, title in enumerate(["Art", "Code", "Director"]):
        page.click(f'#bpcanvas .bpnode >> nth={i}')
        page.fill('[data-bpinsp] [data-nf="title"]', title)
    page.check('[data-bpinsp] [data-nf="lead"]')              # a leader with nobody to lead: said before it is sent
    page.click("#bpsave")
    page.wait_for_selector("#bperr:has-text('Director is a leader but has no team')")
    for i in (0, 1):                                          # Art and Code both connected into Director
        page.click(f'#bpcanvas .bpnode >> nth={i} >> .bpport.out')
        page.click('#bpcanvas .bpnode >> nth=2 >> .bpport.in')
    _wires(page, 2)
    page.wait_for_selector('#bpcanvas .bpnode >> nth=2 >> .bplead')
    page.click('#bpcanvas .bpnode >> nth=2')
    assert "Team: Art, Code" in page.inner_text("[data-bpinsp]")
    assert "in Director's team" in page.inner_text('#bpcanvas .bpnode >> nth=0')
    _save(page)
    b = _saved(cfg, "Studio")
    assert [n["title"] for n in b["nodes"] if n.get("lead")] == ["Director"] and len(b["edges"]) == 2
    page.click("#bprunbtn")                                   # run it: the lead's turn and its team, in the log
    page.wait_for_selector("#bprundlg[open]")
    page.fill('#bprunform [name="request"]', "make the game")
    page.click("#bprunok")
    page.wait_for_selector(".toast:has-text('Studio\" finished')", timeout=30000)


def test_the_team_board_shows_on_the_page_and_can_be_turned_off(cfg, browse):
    from contextlib import contextmanager
    serving = contextmanager(serve)
    bps = Blueprints(cfg.workspace / "blueprint.db")
    b = bps.save("Pair", [{"id": k, "kind": "agent", "title": t, "desc": "own part", "x": 60, "y": y}
                          for k, t, y in (("a", "Alpha", 50), ("b", "Beta", 250))], [], options={"parallel": 2, "check": False})
    with serving(cfg, [py("team_say('dates look like <b>2026-01-31</b>')"), py("import time\ntime.sleep(2)"), py("final('done')")] + [py("final('ok')")] * 4) as url:
        def go(page):
            _open(page, url)
            page.click('#bp [data-bpact="edit"]')
            page.wait_for_selector("#bpboardopt")
            assert page.is_checked('[data-bpopt="board"]')
            page.select_option('[data-bpopt="parallel"]', "1")     # (one at a time: nobody to share notes with)
            assert not page.is_visible("#bpboardopt")
            page.select_option('[data-bpopt="parallel"]', "2")
            page.uncheck('[data-bpopt="board"]')
            _save(page)
            assert _saved(cfg, "Pair")["options"]["board"] is False
            page.check('[data-bpopt="board"]')
            _save(page)
            req = urllib.request.Request(url + "api/blueprint/run", method="POST",
                                         data=json.dumps({"id": b["id"], "request": "go"}).encode(),
                                         headers={"Content-Type": "application/json", "X-Jevh-Token": "t"})
            urllib.request.urlopen(req, timeout=10).read()
            page.wait_for_selector("#bplow .bpboard:has-text('dates look like <b>2026-01-31</b>')", timeout=15000)   # (as text)
            page.wait_for_function("BP.data.blueprints[0].running === false && BP.data.blueprints[0].last", timeout=30000)
            page.click('[data-bplow="results"]')
            page.wait_for_selector("#bplow .bprun .bpboard:has-text('dates look like')")
            page.reload()                                             # (a page opened later still has it)
            page.click('.rail [data-page="blueprint"]')
            page.click('#bp [data-bpact="edit"]')
            page.click('[data-bplow="activity"]')
            page.wait_for_selector("#bplow .bpboard:has-text('dates look like')")
            page.wait_for_selector("#bplow .bpact.k-board:has-text('Told the team')")
            assert page.errors == []
        browse(go)


@pytest.fixture
def looping(cfg):   # (every turn answers the same: the review never passes the work, so all the passes are used)
    yield from serve(cfg, [py("final('Too dark.\\nVERDICT: AGAIN')")] * 40)


def _team_of_three(cfg):
    n = lambda i, t, x: {"id": i, "kind": "agent", "title": t, "desc": t.lower(), "persona": "daily_assistant", "x": x, "y": 60}  # noqa: E731
    return Blueprints(cfg.workspace / "blueprint.db").save("Passes", [n("a", "Director", 40), n("b", "Builder", 320), n("c", "Review", 600)],
                                                           [{"from": "a", "to": "b"}, {"from": "b", "to": "c"}])


def test_a_line_drawn_back_repeats_from_there_and_the_run_says_which_pass(looping, browse, cfg, tmp_path):
    _team_of_three(cfg)

    def go(page):
        _open(page, looping)
        page.click('#bp [data-bpact="edit"]')
        dot, to = page.locator('#bpcanvas .bpnode[data-bpn="c"] .bpport.out').bounding_box(), page.locator('#bpcanvas .bpnode[data-bpn="a"]').bounding_box()
        page.mouse.move(dot["x"] + 9, dot["y"] + 9)
        page.mouse.down()
        page.mouse.move(to["x"] + 90, to["y"] + 30, steps=8)
        page.mouse.up()
        page.wait_for_selector("#bpwires path.loop")
        assert "Repeat, up to 3 passes" in page.locator("#bpwires text").text_content()
        _wires(page, 2)                                                          # (the drawing itself has no loop in it)
        assert page.input_value("[data-bploopto]") == "a" and "Director gets the review" in page.inner_text("[data-bpinsp]")
        page.select_option("[data-bploopn]", "2")
        assert "up to 2 passes" in page.locator("#bpwires text").text_content()
        page.click('[data-bptab="team"]')
        assert "Review checks the work and can send it back, up to 2 passes" in page.inner_text("#bpopts")
        assert page.locator('[data-bpopt="check"]').count() == 0                 # (the review is the check)
        page.screenshot(path=str(tmp_path / "loop-editor.png"))
        _save(page)
        page.click("#bprunbtn")
        page.wait_for_selector("#bprundlg[open]")
        assert "Review sends it back to Director, up to 2 passes" in page.inner_text("#bprunteam")
        page.fill('#bprunform [name="request"]', "go")
        page.click("#bprunok")
        page.wait_for_selector(".toast:has-text('finished')", timeout=60000)
        page.click('[data-bplow="results"]')
        page.wait_for_selector("#bplow .bprun")
        text = page.inner_text("#bplow .bprun")
        assert "not passed after 2 passes" in text and text.count("pass 2") >= 3, text
        page.click('[data-bpact="back"]')
        page.screenshot(path=str(tmp_path / "loop-card.png"))
        assert "Review sends it back to Director, up to 2 passes" in page.inner_text("#bp .bpc")
        # taking the wire away takes the loop with it, and says so
        page.click('#bp [data-bpact="edit"]')
        page.click('#bpcanvas .bpnode[data-bpn="c"]')
        page.uncheck('[data-bpafter="b"]')
        page.wait_for_selector(".toast:has-text('The repeat was removed')")
        assert page.locator("#bpwires path.loop").count() == 0 and page.locator("[data-bploopto]").count() == 0
        assert page.errors == []
    browse(go)
    assert _saved(cfg, "Passes")["options"]["loop"] == {"from": "c", "to": "a", "passes": 2}


def test_a_repeat_is_set_and_ended_from_the_list(dashboard, browse, cfg):
    _team_of_three(cfg)

    def go(page):
        _open(page, dashboard)
        page.click('#bp [data-bpact="edit"]')
        page.click('#bpcanvas .bpnode[data-bpn="a"]')
        assert page.locator("[data-bploopto]").count() == 0                      # (nobody works before it)
        page.click('#bpcanvas .bpnode[data-bpn="c"]')
        page.select_option("[data-bploopto]", "b")
        _save(page)
        assert _saved(cfg, "Passes")["options"]["loop"] == {"from": "c", "to": "b", "passes": 3}
        page.select_option("[data-bploopto]", "")
        _save(page)
        assert "loop" not in _saved(cfg, "Passes")["options"] and page.errors == []
    browse(go)

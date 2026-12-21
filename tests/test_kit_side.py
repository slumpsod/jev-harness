"""Forge side-scroller kit: each example game is loaded in headless Chromium and checked through the
window.__game hooks (see kits/CONTRACT.md). Skipped when Playwright or Chromium is missing.

    python -m pytest -q tests/test_kit_side.py
"""
from __future__ import annotations

import io
import math
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "kits" / "side" / "examples"
GAMES = ["sporelight", "tinydemo"]

# Suite-speed pass 2026-12-21 (AUDIT.md s4/s5): every test in this file plays the real kit in a real
# browser for real seconds - slow by nature, so the whole file carries the `slow` marker. The default
# `pytest -q` run still includes them; `pytest -q -m "not slow"` is the fast subset.
pytestmark = pytest.mark.slow

sync_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch(args=["--mute-audio"])
        except Exception as e:  # Chromium not installed
            pytest.skip(f"Chromium is not available: {str(e)[:80]}")
        yield b
        b.close()


class Game:
    def __init__(self, browser, name):
        self.page = browser.new_page(viewport={"width": 1000, "height": 620})
        self.page_errors: list[str] = []
        self.page.on("pageerror", lambda e: self.page_errors.append(str(e)))
        self.page.goto((EXAMPLES / name / "game" / "index.html").as_uri())
        self.page.wait_for_function("window.__gameReady === true", timeout=10000)

    def ev(self, js, arg=None):
        return self.page.evaluate(js, arg) if arg is not None else self.page.evaluate(js)

    def state(self):
        return self.ev("window.__game.state")

    def press(self, key, wait=130):
        self.page.keyboard.press(key)
        self.page.wait_for_timeout(wait)

    def close(self):
        self.page.close()


@pytest.fixture(params=GAMES)
def game(request, browser):
    g = Game(browser, request.param)
    yield g
    g.close()


def test_hook_fields_and_types(game):
    g = game.ev("""() => { const g = window.__game, t = x => (x === null ? 'null' : Array.isArray(x) ? 'array' : typeof x);
        return { version: t(g.version), state: t(g.state), level: t(g.level), levelCount: t(g.levelCount), levelName: t(g.levelName),
          player: g.player, boss: t(g.boss), enemies: t(g.enemies), camera: g.camera, stats: g.stats, errors: t(g.errors), feel: g.feel,
          test: Object.keys(g.test), cheats: Object.keys(g.cheats), count: g.levelCount, startState: g.state }; }""")
    assert g["version"] == "string" and g["state"] == "string" and g["level"] == "number" and g["levelCount"] == "number"
    assert g["levelName"] == "string" and g["boss"] == "null" and g["enemies"] == "array" and g["errors"] == "array"
    assert g["startState"] == "title" and g["count"] >= 3
    for k in ("x", "y", "w", "h", "vx", "vy", "hp", "maxHp"):
        assert isinstance(g["player"][k], (int, float)), k
    assert isinstance(g["player"]["onGround"], bool) and isinstance(g["player"]["dead"], bool) and g["player"]["facing"] in (-1, 1)
    for k in ("x", "y", "w", "h"):
        assert isinstance(g["camera"][k], (int, float))
    for k in ("kills", "deaths", "score", "time", "checkpoints", "levelsDone"):
        assert isinstance(g["stats"][k], (int, float)), k
    for k in ("gravity", "runSpeed", "accel", "decel", "airControl", "jumpVel", "jumpCut", "coyoteMs", "bufferMs", "dashSpeed", "dashMs",
              "attackMs", "attackReach", "hitstopMs", "shake", "knockback", "invulnMs", "enemySpeedMul", "enemyHpMul", "bossHpMul"):
        assert isinstance(g["feel"][k], (int, float)), k
    assert {"goto", "toBoss", "title", "pressStart"} <= set(g["test"])
    assert {"god", "kill", "win", "setHp"} <= set(g["cheats"])
    # in play the lists are filled in
    game.ev("window.__game.test.goto(0)")
    e = game.ev("window.__game.enemies")
    assert isinstance(e, list) and len(e) > 0
    for k in ("id", "kind", "x", "y", "w", "h", "hp", "maxHp", "dead"):
        assert k in e[0], k


def test_enter_reaches_playing(game):
    for _ in range(8):
        if game.state() == "playing":
            break
        game.press("Enter", 500)
    game.page.wait_for_timeout(600)
    assert game.state() == "playing"
    assert game.ev("window.__game.errors") == []


def test_goto_every_level(game):
    n = game.ev("window.__game.levelCount")
    for i in range(n):
        game.ev(f"window.__game.test.goto({i})")
        game.page.wait_for_timeout(250)
        assert game.state() == "playing"
        assert game.ev("window.__game.level") == i
        assert game.ev("window.__game.levelName")
        assert game.ev("window.__game.player.hp") > 0
    assert game.ev("window.__game.errors") == [] and game.ev("window.__game.warnings") == []


def test_to_boss(game):
    game.ev("window.__game.test.toBoss()")
    game.page.wait_for_timeout(400)
    b = game.ev("window.__game.boss")
    assert b and b["hp"] > 0 and b["maxHp"] >= b["hp"] and b["name"]
    assert b["hittable"] is True and b["dead"] is False
    assert game.ev("window.__game.level") == game.ev("window.__game.levelCount") - 1 or game.ev("window.__game.levelName")


def test_ten_seconds_of_play_no_errors_no_nan(game):
    game.ev("window.__game.test.goto(0)")
    game.page.keyboard.down("KeyD")
    game.page.keyboard.down("KeyJ")
    bad = []
    for i in range(10):
        if i % 2 == 0:
            game.page.keyboard.press("Space")
        game.page.wait_for_timeout(1000)
        snap = game.ev("""() => { const g = window.__game; const all = [g.player, ...g.enemies, g.camera];
            if (g.boss) all.push(g.boss);
            return all.map(o => Object.values(o).filter(v => typeof v === 'number').every(Number.isFinite)); }""")
        if not all(snap):
            bad.append(i)
    game.page.keyboard.up("KeyD")
    game.page.keyboard.up("KeyJ")
    assert not bad, f"NaN or Infinity in an entity at seconds {bad}"
    assert game.page_errors == []
    assert game.ev("window.__game.errors") == []


def test_every_swing_hits_again(game):
    """Rule 2: one swing hits an adjacent enemy, and the next swing (after the cooldown) hits it again."""
    game.ev("window.__game.test.goto(0)")
    game.ev("window.__game.cheats.god(true)")
    kind = game.ev("""() => { const e = Forge.content.enemies;
        return Object.keys(e).find(k => e[k].behavior === 'walker') || Object.keys(e).find(k => e[k].behavior === 'charger'); }""")
    p = game.ev("window.__game.player")
    eid = game.ev(f"window.__game.test.spawn({kind!r}, {p['x'] + 60}, {p['y'] + p['h']})")
    assert eid is not None
    setup = """(id) => { const A = Forge.Actors, p = A.player, e = A.enemies.find(o => o.id === id);
        e.hp = e.maxHp = 50; e.spawnT = 0; e.state = 'patrol'; e.stunT = 0; e.vx = 0; e.kbT = 0;
        p.face = 1; p.attackCd = 0; p.attackT = 0; p.vx = 0;
        e.x = p.x + p.w + 4; e.y = p.y + p.h - e.h; return e.hp; }"""
    hp0 = game.ev(setup, eid)
    game.press("KeyJ", 220)
    hp1 = game.ev("(id) => Forge.Actors.enemies.find(o => o.id === id).hp", eid)
    assert hp1 < hp0, "first swing did not hurt the enemy"
    game.page.wait_for_timeout(700)                       # cooldown over
    game.ev(setup, eid)
    game.ev("(id) => { Forge.Actors.enemies.find(o => o.id === id).hp = 40; }", eid)
    game.press("KeyJ", 220)
    hp2 = game.ev("(id) => Forge.Actors.enemies.find(o => o.id === id).hp", eid)
    assert hp2 < 40, "second swing did not hurt the same enemy again"


def test_screenshot_not_dark(game):
    from PIL import Image, ImageStat
    game.ev("window.__game.test.goto(0)")
    game.page.wait_for_timeout(2000)
    png = game.page.locator("#game").screenshot()
    im = Image.open(io.BytesIO(png)).convert("L")
    st = ImageStat.Stat(im)
    assert st.stddev[0] > 7 or st.mean[0] > 16, (st.mean[0], st.stddev[0])


def test_keyboard_reaches_and_leaves_every_screen(game):
    ev = game.ev
    assert ev("window.__game.screen") == "title"
    game.press("ArrowDown"); game.press("ArrowDown"); game.press("Enter", 300)       # settings
    assert ev("window.__game.screen") == "settings"
    game.press("ArrowDown"); game.press("ArrowDown"); game.press("ArrowDown"); game.press("Enter", 300)   # controls
    assert ev("window.__game.screen") == "controls"
    game.press("Enter", 200)                                                         # first action: wait for a key
    game.press("KeyH", 250)
    assert ev("Forge.Input.bindings.left[0]") == "KeyH"
    game.press("Escape", 250)
    assert ev("window.__game.screen") == "settings"
    game.press("Escape", 250)
    assert ev("window.__game.screen") == "title"
    game.press("ArrowDown"); game.press("Enter", 300)                                # level select
    assert ev("window.__game.screen") == "levelselect"
    game.press("Escape", 250)
    game.press("ArrowDown"); game.press("ArrowDown"); game.press("ArrowDown"); game.press("Enter", 300)   # how to play
    assert ev("window.__game.screen") == "howto"
    game.press("Escape", 250)
    assert ev("window.__game.screen") == "title"
    ev("window.__game.test.goto(0)")
    game.page.wait_for_timeout(300)
    game.press("Escape", 250)
    assert game.state() == "paused"
    game.press("Escape", 250)
    assert game.state() == "playing"
    # level clear and game over screens end on their own timers
    ev("window.__game.test.goto(0)"); ev("window.__game.cheats.setHp(1)")
    ev("(() => { window.__game.cheats.god(false); const p = Forge.Actors.player; p.invuln = 0; Forge.Actors.hurtPlayer(9, p.x); })()")
    game.page.wait_for_timeout(3000)
    assert game.state() == "gameover"
    game.press("Enter", 1200)                                                        # TRY AGAIN: fade, then play
    assert game.state() == "playing"


def test_fades_always_finish(game):
    game.ev("window.__game.test.goto(0)")
    game.ev("Forge.Game.completeLevel()")
    game.page.wait_for_timeout(4500)
    assert game.state() == "playing" and game.ev("window.__game.level") == 1
    assert game.ev("Forge.Fade.a") == 0


def test_the_kit_draws_no_art_a_missing_piece_is_an_error_and_the_starter_lists_them(tmp_path, browser):
    """The kit has no default art: the starter (an empty art.js) runs, shows magenta stand-ins, and window.__game.errors
    names each missing piece; both examples draw every piece (no such error)."""
    import shutil
    side = ROOT / "kits" / "side"
    assert not (side / "kit" / "art_default.js").exists()
    d = tmp_path / "g"
    shutil.copytree(side / "kit", d / "kit")
    shutil.copytree(side / "starter" / "game", d / "game")
    html = d / "game" / "index.html"
    html.write_text(html.read_text(encoding="utf-8").replace("../../kit/", "../kit/"), encoding="utf-8")
    pages = {"starter": html, **{ex: side / "examples" / ex / "game" / "index.html" for ex in ("tinydemo", "sporelight")}}
    if True:
        b = browser
        out = {}
        for name, page in pages.items():
            pg = b.new_page()
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.goto(page.as_uri())
            pg.wait_for_timeout(1000)
            for _ in range(3):     # title -> story -> playing
                pg.evaluate("window.__game.test.pressStart()")
                pg.wait_for_timeout(700)
            pg.wait_for_timeout(1200)
            out[name] = (pg.evaluate("window.__game.state"), errs, pg.evaluate("window.__game.errors"))
            pg.close()
    state, errs, game_errs = out["starter"]
    assert state == "playing" and not errs
    missing = {e.split(" ")[0] for e in game_errs}
    assert {"art.player", "art.backdrop", "art.solid"} <= missing and any(m.startswith("art.enemies.") for m in missing)
    for ex in ("tinydemo", "sporelight"):
        assert not [e for e in out[ex][2] if "is missing" in e], out[ex]

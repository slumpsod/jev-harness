"""Forge top-down kit: each example game is loaded in headless Chromium and checked through the window.__game hooks
(see kits/CONTRACT.md) and with real keyboard and mouse input. Skipped when Playwright or Chromium is missing.

    python -m pytest -q tests/test_kit_topdown.py
"""
from __future__ import annotations

import importlib.util
import io
import math
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "kits" / "topdown" / "examples"
GAMES = ["tinycrypt", "glowmoth"]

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
        self.box = self.page.locator("#game").bounding_box()

    def ev(self, js, arg=None):
        return self.page.evaluate(js, arg) if arg is not None else self.page.evaluate(js)

    def state(self):
        return self.ev("window.__game.state")

    def press(self, key, wait=130):
        self.page.keyboard.press(key)
        self.page.wait_for_timeout(wait)

    def start(self):
        """From the title to a run with the real Enter key."""
        for _ in range(8):
            if self.state() == "playing":
                break
            self.press("Enter", 400)
        self.page.wait_for_timeout(100)
        assert self.state() == "playing"

    def scr(self, x, y):
        b = self.box
        return b["x"] + x * b["width"] / 960, b["y"] + y * b["height"] / 540

    def snap(self):
        return self.ev("""() => { const g = window.__game; return { p: g.player, e: g.enemies, boss: g.boss, room: g.room, state: g.state }; }""")

    def fight(self, seconds, until, move=True):
        """Play with the real mouse and keys: hold WASD toward the nearest target when it is far, aim the mouse at it and hold the
        left button. `until(snapshot)` ends the fight early."""
        end = time.time() + seconds
        held: set[str] = set()
        self.page.mouse.move(*self.scr(480, 270))
        self.page.mouse.down()
        snap = self.snap()
        try:
            while time.time() < end:
                snap = self.snap()
                if until(snap) or snap["state"] != "playing":
                    break
                p = snap["p"]
                targets = list(snap["e"]) + ([snap["boss"]] if snap["boss"] and not snap["boss"]["dead"] else [])
                if targets:
                    t = min(targets, key=lambda o: math.hypot(o["x"] - p["x"], o["y"] - p["y"]))
                    self.page.mouse.move(*self.scr(t["x"], t["y"]))
                    want = set()
                    if move and int(time.time() * 1.2) % 2 == 0:            # a player does not stand still: strafe so the line of fire changes
                        want.add(("KeyW", "KeyS")[int(time.time() * 0.6) % 2] if abs(t["y"] - p["y"]) < 80 else ("KeyA", "KeyD")[int(time.time() * 0.6) % 2])
                    if move and math.hypot(t["x"] - p["x"], t["y"] - p["y"]) > 230:
                        if t["x"] > p["x"] + 30: want.add("KeyD")
                        if t["x"] < p["x"] - 30: want.add("KeyA")
                        if t["y"] > p["y"] + 30: want.add("KeyS")
                        if t["y"] < p["y"] - 30: want.add("KeyW")
                    for k in held - want:
                        self.page.keyboard.up(k)
                    for k in want - held:
                        self.page.keyboard.down(k)
                    held = want
                self.page.wait_for_timeout(60)
        finally:
            for k in held:
                self.page.keyboard.up(k)
            self.page.mouse.up()
        return snap

    def close(self):
        self.page.close()


@pytest.fixture(params=GAMES)
def game(request, browser):
    g = Game(browser, request.param)
    yield g
    g.close()


def test_hook_fields_and_types(game):
    g = game.ev("""() => { const g = window.__game, t = x => (x === null ? 'null' : Array.isArray(x) ? 'array' : typeof x);
        return { version: t(g.version), state: t(g.state), floor: t(g.floor), floorCount: t(g.floorCount), floorName: t(g.floorName),
          level: t(g.level), levelCount: t(g.levelCount), room: g.room, player: g.player, boss: t(g.boss), enemies: t(g.enemies), camera: g.camera,
          stats: g.stats, errors: t(g.errors), warnings: g.warnings, feel: g.feel, test: Object.keys(g.test), cheats: Object.keys(g.cheats),
          count: g.floorCount, startState: g.state }; }""")
    assert g["version"] == "string" and g["state"] == "string" and g["floor"] == "number" and g["floorCount"] == "number"
    assert g["level"] == "number" and g["levelCount"] == "number" and g["floorName"] == "string"
    assert g["boss"] == "null" and g["enemies"] == "array" and g["errors"] == "array"
    assert g["startState"] == "title" and g["count"] >= 2 and g["warnings"] == []
    for k in ("x", "y", "w", "h", "vx", "vy", "hp", "maxHp"):
        assert isinstance(g["player"][k], (int, float)), k
    assert isinstance(g["player"]["dead"], bool) and isinstance(g["player"]["facing"], (int, float))
    for k in ("x", "y", "w", "h"):
        assert isinstance(g["camera"][k], (int, float))
    for k in ("kills", "deaths", "score", "time", "roomsCleared", "floorsDone", "gold"):
        assert isinstance(g["stats"][k], (int, float)), k
    for k in ("moveSpeed", "accel", "decel", "dashSpeed", "dashMs", "attackMs", "attackReach", "hitstopMs", "shake", "knockback", "invulnMs",
              "enemySpeedMul", "enemyHpMul", "bossHpMul"):
        assert isinstance(g["feel"][k], (int, float)), k
    assert {"goto", "toBoss", "title", "pressStart", "place", "spawn"} <= set(g["test"])
    assert {"god", "kill", "win", "setHp"} <= set(g["cheats"])
    game.ev("window.__game.test.goto(0)")
    game.page.wait_for_timeout(900)
    e = game.ev("window.__game.enemies")
    assert isinstance(e, list) and len(e) > 0
    for k in ("id", "kind", "x", "y", "w", "h", "hp", "maxHp", "dead"):
        assert k in e[0], k
    room = game.ev("window.__game.room")
    for k in ("id", "kind", "cleared", "locked", "enemiesLeft", "doors"):
        assert k in room, k


def test_boots_from_the_title_with_real_keys(game):
    assert game.state() == "title"
    game.start()
    game.page.wait_for_timeout(700)
    assert game.state() == "playing"
    assert game.ev("window.__game.errors") == [] and game.page_errors == []


def test_goto_every_floor_and_to_boss(game):
    n = game.ev("window.__game.floorCount")
    for i in range(n):
        game.ev(f"window.__game.test.goto({i})")
        game.page.wait_for_timeout(250)
        assert game.state() == "playing"
        assert game.ev("window.__game.floor") == i
        assert game.ev("window.__game.floorName")
        assert game.ev("window.__game.player.hp") > 0
    game.ev("window.__game.test.toBoss()")
    game.page.wait_for_timeout(500)
    b = game.ev("window.__game.boss")
    assert b and b["hp"] > 0 and b["maxHp"] >= b["hp"] and b["name"] and b["dead"] is False
    game.page.wait_for_timeout(1800)                                          # the intro ends, then it can be hurt
    assert game.ev("window.__game.boss.hittable") is True
    assert game.ev("window.__game.errors") == [] and game.ev("window.__game.warnings") == []


def test_ten_seconds_of_play_no_errors_no_nan(game):
    game.start()
    game.ev("window.__game.cheats.god(true)")
    game.page.keyboard.down("KeyD")
    game.page.keyboard.down("ArrowLeft")
    bad = []
    for i in range(10):
        if i % 3 == 0:
            game.page.keyboard.press("Space")
        game.page.wait_for_timeout(1000)
        snap = game.ev("""() => { const g = window.__game; const all = [g.player, ...g.enemies, g.camera];
            if (g.boss) all.push(g.boss);
            return all.map(o => Object.values(o).filter(v => typeof v === 'number').every(Number.isFinite)); }""")
        if not all(snap):
            bad.append(i)
    game.page.keyboard.up("KeyD")
    game.page.keyboard.up("ArrowLeft")
    assert not bad, f"NaN or Infinity in an entity at seconds {bad}"
    assert game.page_errors == [] and game.ev("window.__game.errors") == []


def test_an_enemy_dies_from_real_attack_keys(game):
    """Arrow keys aim and shoot (no mouse): an enemy placed near the player dies."""
    game.start()
    game.ev("window.__game.cheats.god(true)")
    game.page.wait_for_timeout(900)
    game.ev("(() => { for (const e of Forge.Actors.enemies) { e.dead = true; } })()")      # clear the room's own enemies first (test setup)
    kind = game.ev("Object.keys(Forge.content.enemies).find(k => Forge.enemyDef(k).behavior === 'chaser')")
    game.ev("window.__game.test.place(480, 270)")
    k0 = game.ev("window.__game.stats.kills")
    eid = game.ev(f"window.__game.test.spawn({kind!r}, 620, 270)")
    assert eid is not None
    game.page.keyboard.down("ArrowRight")                                        # aim and shoot to the right
    for _ in range(40):
        game.page.wait_for_timeout(100)
        if game.ev("window.__game.stats.kills") > k0:
            break
    game.page.keyboard.up("ArrowRight")
    assert game.ev("window.__game.stats.kills") > k0, "an enemy standing to the right was not killed with the right arrow"


def test_an_enemy_dies_from_the_mouse(game):
    game.start()
    game.ev("window.__game.cheats.god(true)")
    game.page.wait_for_timeout(900)
    k0 = game.ev("window.__game.stats.kills")
    snap = game.fight(40, lambda s: s["p"] is not None and game.ev("window.__game.stats.kills") > k0)
    assert game.ev("window.__game.stats.kills") > k0, "the mouse (aim and hold the left button) killed nothing in 40 s"


def test_first_room_is_always_clearable(game):
    """The first room of every run holds a few weak enemies, away from the player, and no charger or turret (a real team game
    once started with enemies that went NaN and could not be killed)."""
    for _ in range(12):
        game.ev("window.__game.test.goto(0)")
        game.page.wait_for_timeout(750)
        s = game.snap()
        assert s["room"]["kind"] == "first" and not s["room"]["cleared"]
        assert 1 <= len(s["e"]) <= 7
        for e in s["e"]:
            assert math.isfinite(e["x"]) and math.isfinite(e["y"]) and math.isfinite(e["hp"]) and e["hp"] > 0
            assert math.hypot(e["x"] - 480, e["y"] - 270) >= 120, "an enemy starts on top of the player"
            beh = game.ev(f"Forge.enemyDef({e['kind']!r}).behavior")
            assert beh not in ("charger", "turret"), beh
            assert e["maxHp"] <= 5
    assert game.ev("window.__game.errors") == []


def test_the_door_unlocks_after_a_clear_and_leads_on(game):
    game.start()
    game.ev("window.__game.cheats.god(true)")
    game.page.wait_for_timeout(1500)
    room = game.ev("window.__game.room")
    assert room["locked"] is True and room["cleared"] is False and not any(room["doors"].values()), "doors must be shut while enemies live"
    # a real walk into a shut door goes nowhere
    d0 = next(iter(room["doors"]))
    key = {"n": "KeyW", "s": "KeyS", "e": "KeyD", "w": "KeyA"}[d0]
    game.page.keyboard.down(key)
    game.page.wait_for_timeout(1200)
    game.page.keyboard.up(key)
    assert game.ev("window.__game.roomIndex") == 0
    snap = game.fight(90, lambda s: s["room"]["cleared"])
    room = game.ev("window.__game.room")
    assert room["cleared"] is True and room["locked"] is False and all(room["doors"].values()), "the room was not cleared with real attacks"
    assert game.ev("window.__game.stats.roomsCleared") >= 1
    # walk out through an open door
    game.ev("window.__game.test.place(480, 270)")
    game.page.keyboard.down(key)
    for _ in range(40):
        game.page.wait_for_timeout(100)
        if game.ev("window.__game.roomIndex") != 0:
            break
    game.page.keyboard.up(key)
    assert game.ev("window.__game.roomIndex") != 0, "walking into the open door did not enter the next room"
    assert game.ev("window.__game.errors") == []


def test_the_boss_takes_damage_from_real_attacks(game):
    game.ev("window.__game.test.toBoss()")
    game.ev("window.__game.cheats.god(true)")
    game.page.wait_for_timeout(300)
    b0 = game.ev("window.__game.boss")
    snap = game.fight(60, lambda s: s["boss"] and s["boss"]["hp"] <= s["boss"]["maxHp"] * 0.85)
    b1 = game.ev("window.__game.boss")
    assert b1["hp"] < b0["hp"] * 0.9, f"the boss lost almost nothing: {b0['hp']} -> {b1['hp']}"
    assert game.ev("window.__game.errors") == []


def test_every_shot_hits_again_and_a_shot_hits_once(game):
    """Rule 2: each bolt hits a target once; the next bolt hits the same target again."""
    game.start()
    game.ev("window.__game.cheats.god(true)")
    game.page.wait_for_timeout(900)
    game.ev("(() => { for (const e of Forge.Actors.enemies) e.dead = true; })()")
    kind = game.ev("Object.keys(Forge.content.enemies).find(k => Forge.enemyDef(k).behavior === 'chaser')")
    game.ev("window.__game.test.place(300, 270)")
    eid = game.ev(f"window.__game.test.spawn({kind!r}, 520, 270)")
    setup = """(id) => { const e = Forge.Actors.enemies.find(o => o.id === id); e.hp = e.maxHp = 60; e.x = 520; e.y = 270; e.kx = e.ky = 0; e.def = Object.assign({}, e.def, { speed: 0 }); return e.hp; }"""
    game.ev(setup, eid)
    hp = lambda: game.ev("(id) => Forge.Actors.enemies.find(o => o.id === id).hp", eid)   # noqa: E731
    game.page.mouse.move(*game.scr(520, 270))
    game.page.mouse.down(); game.page.wait_for_timeout(60); game.page.mouse.up()
    game.page.wait_for_timeout(500)
    h1 = hp()
    assert h1 < 60, "the first shot did not hurt"
    game.page.mouse.down(); game.page.wait_for_timeout(60); game.page.mouse.up()
    game.page.wait_for_timeout(500)
    assert hp() < h1, "the second shot did not hurt the same enemy again"
    # one piercing bolt crossing an enemy hurts it exactly once
    game.ev("(() => { Forge.Actors.player.st.pierce = 3; Forge.Actors.bolts.length = 0; })()")
    h2 = hp()
    game.ev("""(id) => { const A = Forge.Actors, e = A.enemies.find(o => o.id === id); e.hp = e.maxHp = 60;
        A.bolts.push({ x: 440, y: 270, vx: 600, vy: 0, ang: 0, t: 0, life: 1, dmg: 5, size: 14, pierce: 3, hit: {} }); }""", eid)
    game.page.wait_for_timeout(500)
    assert hp() == 55, f"one bolt must hit an enemy once (hp {hp()})"


def test_a_nan_is_reported_then_repaired(game):
    """Rule 1: a bad number is put in errors first, then repaired; the kit's clamp reports too."""
    game.start()
    game.page.wait_for_timeout(900)
    assert game.ev("window.__game.errors") == []
    game.ev("(() => { const e = Forge.Actors.enemies[0]; e.x = NaN; e.hp = Infinity; })()")
    game.page.wait_for_timeout(200)
    errs = game.ev("window.__game.errors")
    assert any("enemy" in m and "NaN" in m for m in errs), errs
    assert any("hp" in m for m in errs), errs
    e = game.ev("window.__game.enemies")
    assert all(math.isfinite(o["x"]) and math.isfinite(o["hp"]) for o in e)
    n = len(errs)
    game.ev("clamp(NaN, 0, 5)")
    assert len(game.ev("window.__game.errors")) == n + 1, "clamp must report a NaN before it repairs it"


def test_boss_windows_are_hittable_and_long_enough(game):
    """Rule 5: the boss can be hurt in its windows, every unhittable stretch is followed by >= 1.5 s hittable, and it never leaves the room."""
    game.ev("window.__game.test.toBoss()")
    game.ev("window.__game.cheats.god(true)")
    r = game.ev("""() => {
        const A = Forge.Actors; let t = 0, hittable = 0, streak = 0, worst = 99, hasHit = false, was = false, out = 0, stretches = 0; const phases = new Set();
        for (let i = 0; i < 60 * 80; i++) {
          if (!A.boss || A.boss.dead) break;
          if (i % 100 === 99 && A.boss.hittable) A.boss.hp = Math.max(1, A.boss.hp - A.boss.maxHp * 0.04);      // wear it down so every phase happens
          A.player.hp = A.player.maxHp; A.player.invuln = 1; A.player.x = 480; A.player.y = 450;
          Forge.Game.update(1 / 60); t += 1 / 60;
          const b = A.boss; if (!b) break;
          phases.add(b.phase);
          if (b.x < 0 || b.y < 0 || b.x > 960 || b.y > 540) out++;
          if (b.hittable) { hasHit = true; streak += 1 / 60; hittable += 1 / 60; }
          else if (was) { if (hasHit) { worst = Math.min(worst, streak); stretches++; } streak = 0; }
          was = b.hittable;
        }
        return { t, hittable, phases: [...phases], out, worst, stretches, phaseCount: Forge.Boss.def().phases.length };
      }""")
    assert r["hittable"] > 10, r
    assert r["out"] == 0
    assert r["worst"] >= 1.45, f"a hittable window was shorter than 1.5 s: {r}"
    assert len(r["phases"]) == r["phaseCount"], f"not every phase was reached: {r}"
    assert game.ev("window.__game.errors") == []


def test_game_over_and_victory_are_reachable(game):
    # game over: hp 1, an enemy touches the player, no god mode
    game.start()
    game.page.wait_for_timeout(900)
    game.ev("window.__game.cheats.setHp(1)")
    game.ev("(() => { const p = Forge.Actors.player; p.invuln = 0; for (const e of Forge.Actors.enemies) { e.x = p.x + 6; e.y = p.y; e.state = 'idle'; e.spawnT = 0; } })()")
    for _ in range(40):
        game.page.wait_for_timeout(150)
        if game.state() == "gameover":
            break
    assert game.state() == "gameover"
    assert game.ev("window.__game.player.dead") is True
    game.press("Enter", 1300)                                                    # TRY AGAIN: fade, then a new run
    assert game.state() == "playing" and game.ev("window.__game.player.hp") > 0
    # victory: beat the boss with real attacks (its health turned down so the test is short)
    game.ev("window.__game.feel.bossHpMul = 0.15")
    game.ev("window.__game.test.toBoss()")
    game.ev("window.__game.cheats.god(true)")
    game.fight(90, lambda s: s["state"] != "playing" or (s["boss"] and s["boss"]["dead"]))
    for _ in range(60):
        if game.state() == "victory":
            break
        game.page.wait_for_timeout(200)
    assert game.state() == "victory", game.state()
    assert game.ev("window.__game.stats.kills") >= 1
    assert game.ev("window.__game.errors") == []


def test_the_upgrade_choice_between_floors(game):
    game.start()
    game.page.wait_for_timeout(300)
    game.ev("Forge.Game.floorComplete()")
    for _ in range(30):
        if game.state() == "upgrade":
            break
        game.page.wait_for_timeout(100)
    assert game.state() == "upgrade"
    assert len(game.ev("window.__game.offer")) >= 1
    game.press("Digit1", 150)
    game.press("Enter", 1200)
    assert game.state() == "playing" and game.ev("window.__game.floor") == 1
    assert len(game.ev("window.__game.player.upgrades")) == 1
    assert game.ev("window.__game.errors") == []


def test_screenshot_not_dark(game):
    from PIL import Image, ImageStat
    game.ev("window.__game.test.goto(0)")
    game.page.wait_for_timeout(3600)
    png = game.page.locator("#game").screenshot()
    im = Image.open(io.BytesIO(png)).convert("L")
    st = ImageStat.Stat(im)
    assert st.stddev[0] > 7 or st.mean[0] > 16, (st.mean[0], st.stddev[0])


def test_keyboard_reaches_and_leaves_every_screen(game):
    ev = game.ev
    assert ev("window.__game.screen") == "title"
    game.press("ArrowDown"); game.press("Enter", 300)                            # settings
    assert ev("window.__game.screen") == "settings"
    for _ in range(3):
        game.press("ArrowDown")
    game.press("Enter", 300)                                                     # controls
    assert ev("window.__game.screen") == "controls"
    game.press("Enter", 200)                                                     # first action: wait for a key
    game.press("KeyH", 250)
    assert ev("Forge.Input.bindings.left[0]") == "KeyH"
    game.press("Escape", 250)
    assert ev("window.__game.screen") == "settings"
    game.press("Escape", 250)
    assert ev("window.__game.screen") == "title"
    game.press("ArrowDown"); game.press("ArrowDown"); game.press("Enter", 300)   # how to play
    assert ev("window.__game.screen") == "howto"
    game.press("Escape", 250)
    assert ev("window.__game.screen") == "title"
    ev("window.__game.test.goto(0)")
    game.page.wait_for_timeout(300)
    game.press("Escape", 250)
    assert game.state() == "paused"
    game.press("Escape", 250)
    assert game.state() == "playing"
    game.press("Escape", 250)
    game.press("ArrowDown"); game.press("Enter", 1400)                           # RESTART RUN
    assert game.state() == "playing"
    game.press("Escape", 250)
    for _ in range(4):
        game.press("ArrowDown")
    game.press("Enter", 1200)                                                    # QUIT TO TITLE
    assert game.state() == "title"


def test_fades_always_finish(game):
    game.start()
    game.ev("Forge.Game.floorComplete()")
    game.page.wait_for_timeout(1500)
    game.ev("Forge.Fade.to(1, 0.3, function () { throw new Error('boom'); })")        # a callback that throws still ends
    game.page.wait_for_timeout(800)
    game.ev("Forge.Fade.to(0, 0.2)")
    game.page.wait_for_timeout(500)
    assert game.ev("Forge.Fade.a") == 0
    game.ev("Forge.Game.changing = false")
    assert game.ev("Forge.Game.state") in ("upgrade", "playing")


def _load_release():
    spec = importlib.util.spec_from_file_location("topdown_release", ROOT / "kits" / "topdown" / "tools" / "release.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("name", GAMES)
def test_the_zip_runs_from_a_temp_folder(name, browser, tmp_path):
    rel = _load_release()
    zpath = rel.build_zip(EXAMPLES / name, tmp_path / "dist", name, "9.9.9")
    assert zpath.is_file()
    import zipfile
    names = zipfile.ZipFile(zpath).namelist()
    assert "game/index.html" in names and "game/kit/core.js" in names and "game/kit/actors.js" in names
    rel.verify_zip(browser, zpath)          # exits the process (SystemExit) if the unpacked game does not run


def test_the_kit_draws_no_art_a_missing_piece_is_an_error_and_the_starter_lists_them(tmp_path, browser):
    """The kit has no default art: the starter (an empty art.js) runs, shows magenta stand-ins, and window.__game.errors
    names each missing piece; both examples draw every piece (no such error)."""
    import shutil
    td = ROOT / "kits" / "topdown"
    assert not (td / "kit" / "art_default.js").exists()
    d = tmp_path / "g"
    shutil.copytree(td / "kit", d / "kit")
    shutil.copytree(td / "starter" / "game", d / "game")
    html = d / "game" / "index.html"
    html.write_text(html.read_text(encoding="utf-8").replace("../../kit/", "../kit/"), encoding="utf-8")
    pages = {"starter": html, **{ex: EXAMPLES / ex / "game" / "index.html" for ex in GAMES}}
    out = {}
    for name, page in pages.items():
        pg = browser.new_page()
        errs: list[str] = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(page.as_uri())
        pg.wait_for_function("window.__gameReady === true", timeout=10000)
        for _ in range(8):     # title -> playing
            if pg.evaluate("window.__game.state") == "playing":
                break
            pg.keyboard.press("Enter")
            pg.wait_for_timeout(400)
        pg.wait_for_timeout(1200)
        out[name] = (pg.evaluate("window.__game.state"), errs, pg.evaluate("window.__game.errors"))
        pg.close()
    state, errs, game_errs = out["starter"]
    assert state == "playing" and not errs, (state, errs)
    missing = {e.split(" ")[0] for e in game_errs}
    assert {"art.player", "art.backdrop"} <= missing and any(m.startswith("art.enemies.") for m in missing), game_errs
    for ex in GAMES:
        assert not [e for e in out[ex][2] if "is missing" in e], out[ex]

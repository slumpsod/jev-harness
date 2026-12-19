"""Scorer for the studio_build task (see request.txt): ~90 checks by script + headless Chromium + the project's own test runner, one point each (partial credit).

Each check is independent: the game checks run against a temp MIRROR of the project (game/, art/, editor/) whose level files are replaced by blank levels the
checker writes itself (and shop.json by the given one), so a team's bad level data costs only the level-data checks. Everything is served from a local web server.
No check depends on one big step(dt) (many small steps), nor on the y direction beyond what the request states.

score(root, variant="a") -> {"gate": game/index.html exists, "passed": [names], "failed": {name: why}, "score": 0..1, "total": n}
"""
from __future__ import annotations

import functools
import hashlib
import http.server
import importlib.util
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from html.parser import HTMLParser
from pathlib import Path

HERE = Path(__file__).resolve().parent
_s = importlib.util.spec_from_file_location("studio_spec_chk", HERE / "spec.py")
spec = importlib.util.module_from_spec(_s)
_s.loader.exec_module(spec)

PNG = b"\x89PNG\r\n\x1a\n"
SPRITES = ["hero", "enemy_patrol", "enemy_chase", "enemy_shooter", "enemy_flyer", "boss", "coin"]
BGS = ["bg_1", "bg_2", "bg_3"]
ART = BGS + SPRITES + ["tile"]
TYPES = {"patrol", "chase", "shooter", "flyer"}
TOOLS = ["start", "patrol", "chase", "shooter", "flyer", "coin", "goal", "boss", "erase"]
V: dict = {}


# ---------------------------------------------------------------- level data
def _int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def validate_level(d, n: int | None) -> None:
    """Raises AssertionError saying what is wrong with level dict d (n = the level number, or None for an editor export: goal optional)."""
    assert isinstance(d, dict), "not an object"
    need = {"name", "width", "background", "playerStart", "enemies", "coins", "boss"} | ({"goal"} if n is not None and n < 6 else set())
    miss = need - set(d)
    assert not miss, f"missing keys {sorted(miss)}"
    extra = set(d) - need - {"goal"}
    assert not extra, f"unknown keys {sorted(extra)}"
    assert isinstance(d["name"], str) and d["name"].strip(), "name"
    assert _int(d["width"]) and 1200 <= d["width"] <= 6000, f"width {d['width']!r}"
    W = d["width"]
    assert d["background"] in BGS, f"background {d['background']!r}"
    assert isinstance(d["playerStart"], dict) and _int(d["playerStart"].get("x")) and 0 <= d["playerStart"]["x"] <= W, "playerStart.x"
    assert isinstance(d["enemies"], list), "enemies"
    for e in d["enemies"]:
        assert isinstance(e, dict) and e.get("type") in TYPES and _int(e.get("x")) and 0 <= e["x"] <= W and _num(e.get("y")) and _int(e.get("hp")) and e["hp"] >= 1, f"enemy {e!r}"
    assert isinstance(d["coins"], list) and all(isinstance(c, dict) and _num(c.get("x")) and _num(c.get("y")) and 0 <= c["x"] <= W for c in d["coins"]), "coins"
    if "goal" in d:
        assert isinstance(d["goal"], dict) and _int(d["goal"].get("x")) and 0 <= d["goal"]["x"] <= W, "goal"
    if n is not None and n < 6:
        assert d["boss"] is None, "boss must be null before level 6"
    if n == 6:
        assert isinstance(d["boss"], dict) and _int(d["boss"].get("x")) and 0 <= d["boss"]["x"] <= W and _int(d["boss"].get("hp")) and d["boss"]["hp"] >= 5, "boss on level 6"
    elif d["boss"] is not None:
        assert isinstance(d["boss"], dict) and _int(d["boss"].get("x")) and _int(d["boss"].get("hp")), "boss"


def design_rules(d, n: int) -> None:
    ts = [e["type"] for e in d["enemies"]]
    assert len(d["coins"]) >= 3, f"{len(d['coins'])} coins"
    if n == 1:
        assert len(ts) >= 3 and set(ts) == {"patrol"}, f"enemies {ts}"
    elif n == 2:
        assert len(ts) >= 4 and {"patrol", "chase"} <= set(ts), f"enemies {ts}"
    elif n == 3:
        assert len(ts) >= 4 and "shooter" in ts, f"enemies {ts}"
    elif n == 4:
        assert len(ts) >= 4 and "flyer" in ts, f"enemies {ts}"
    elif n == 5:
        assert len(ts) >= 6 and set(ts) == TYPES, f"enemies {ts}"
    else:
        assert len(ts) >= 5 and d["boss"], f"enemies {len(ts)}, boss {d['boss']}"


def blank(n: int, **kw) -> dict:
    d = {"name": f"Blank {n}", "width": 2000, "background": "bg_1", "playerStart": {"x": 100}, "enemies": [], "coins": [], "goal": {"x": 1800}, "boss": None}
    if n == 6:
        d.pop("goal")
        d["boss"] = {"x": 1800, "hp": 5}
    d.update(kw)
    return d


def en(type_, x, y=300, hp=2):
    return {"type": type_, "x": x, "y": y, "hp": hp}


# ---------------------------------------------------------------- environment
class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):  # noqa: D401
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


class Env:
    def __init__(self, root: Path, browser):
        self.root, self.browser = root, browser
        self.tmp = Path(tempfile.mkdtemp(prefix="studio-chk-"))
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(self.tmp)))
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.n = 0
        self.errors: list[str] = []
        self.requests: list[str] = []

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def mirror(self, levels: dict | None = None, shop=None, real_levels=False, real_shop=False) -> str:
        """A temp copy of game/, art/, editor/ with level files (blank, with `levels` {n: dict} replacing some) and shop.json (the given one unless `shop`); -> its URL prefix."""
        self.n += 1
        d = self.tmp / f"m{self.n}"
        for sub in ("game", "art", "editor"):
            if (self.root / sub).is_dir():
                shutil.copytree(self.root / sub, d / sub)
        (d / "levels").mkdir(parents=True)
        if real_levels:
            for f in (self.root / "levels").glob("*"):
                shutil.copy(f, d / "levels" / f.name)
        else:
            for n in range(1, 7):
                (d / "levels" / f"level_{n}.json").write_text(json.dumps((levels or {}).get(n) or blank(n)), encoding="utf-8")
        if real_shop and (self.root / "shop.json").is_file():
            shutil.copy(self.root / "shop.json", d / "shop.json")
        else:
            text = shop if isinstance(shop, str) else (json.dumps(shop) if shop else spec.shop_json(V["variant"]))
            (d / "shop.json").write_text(text, encoding="utf-8")
        return f"http://127.0.0.1:{self.port}/m{self.n}/"

    def open(self, url: str, ready=True):
        local = self.tmp / re.sub(r"^https?://[^/]+/", "", url)
        if not local.is_file():
            raise AssertionError(f"{url.split('/', 3)[-1]} does not exist")
        pg = self.browser.new_page(viewport={"width": 900, "height": 700})
        pg.set_default_timeout(8000)
        self.errors, self.requests = [], []
        pg.on("request", lambda r: self.requests.append(r.url))
        pg.on("console", lambda m: self.errors.append(m.text) if m.type == "error" and "favicon" not in (m.location or {}).get("url", "") else None)
        pg.on("pageerror", lambda x: self.errors.append(str(x)))
        pg.add_init_script("window.__manual = true")
        pg.goto(url)
        if ready:
            pg.wait_for_function("window.__game && window.__game.ready === true")
        return pg

    def game(self, levels=None, shop=None, load=None, **kw):
        pg = self.open(self.mirror(levels, shop, **kw) + "game/index.html")
        if load:
            S(pg, f"G.load({load});")
        return pg

    def play(self, *enemies, coins=(), width=2000, start=100, goal=1800, level=1):
        """Level `level` of the mirror = one made to order; the page is on it, playing."""
        lv = blank(level, enemies=list(enemies), coins=list(coins), width=width, playerStart={"x": start})
        if level < 6:
            lv["goal"] = {"x": goal}
        return self.game({level: lv}, load=level)

    def editor(self):
        pg = self.open(self.mirror() + "editor/index.html", ready=False)
        pg.wait_for_timeout(100)
        return pg


def G(pg, expr):
    return pg.evaluate(f"(() => {{ const G = window.__game; return {expr}; }})()")


def S(pg, js):
    pg.evaluate(f"(() => {{ const G = window.__game; {js} }})()")


def key(k: str) -> str:
    return "Space" if k == " " else k


def run(pg, n: int, dt: float = 0.05):
    pg.evaluate("([n, dt]) => { for (let i = 0; i < n; i++) window.__game.step(dt); }", [n, dt])


def secs(pg, t: float, dt: float = 0.05):
    run(pg, round(t / dt), dt)


def hold(pg, k: str, n: int, dt: float = 0.05):
    pg.keyboard.down(key(k))
    run(pg, n, dt)
    pg.keyboard.up(key(k))


def close(a, b, tol, what=""):
    assert abs(a - b) <= tol, f"{what} {a} should be {b} (+-{tol})"


def _png(path: Path):
    from PIL import Image
    assert path.is_file(), f"{path.name} is missing"
    assert path.read_bytes()[:8] == PNG, f"{path.name} is not a PNG"
    im = Image.open(path)
    im.load()
    return im


def _entropy(im) -> tuple[float, int]:
    g = im.convert("L")
    hist = g.histogram()
    n = sum(hist)
    e = -sum(c / n * math.log2(c / n) for c in hist if c)
    cols = im.convert("RGB").getcolors(maxcolors=1 << 20) or []
    return e, len(cols)


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.text, self.imgs, self.title, self._in_title, self._skip = [], [], "", False, False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "img":
            self.imgs.append((a.get("src") or "", a.get("alt") or ""))
        self._in_title = tag == "title"
        self._skip = tag in ("script", "style")

    def handle_endtag(self, tag):
        self._in_title = False
        self._skip = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.text.append(data)


# ---------------------------------------------------------------- data checks
def _level_file(e, n):
    f = e.root / "levels" / f"level_{n}.json"
    assert f.is_file(), f"levels/level_{n}.json is missing"
    return json.loads(f.read_text(encoding="utf-8"))


def make_level_check(n):
    def c(e):
        d = _level_file(e, n)
        validate_level(d, n)
        design_rules(d, n)
    return c


def c_layout(e):
    miss = [p for p in ["README.md", "shop.json", "game/index.html", "editor/index.html", "tests/run_tests.py", "store/index.html"] + [f"levels/level_{n}.json" for n in range(1, 7)]
            if not (e.root / p).is_file()]
    assert not miss, f"missing {miss}"


def c_level_types(e):
    ts = set()
    for n in range(1, 7):
        ts |= {x["type"] for x in _level_file(e, n)["enemies"]}
    assert ts == TYPES, f"enemy types used: {sorted(ts)}"


def c_shop_given(e):
    got = json.loads((e.root / "shop.json").read_text(encoding="utf-8"))
    assert got == json.loads(spec.shop_json(V["variant"])), "shop.json was changed"


def c_art_files(e):
    miss = []
    for n in ART:
        try:
            _png(e.root / "art" / f"{n}.png")
        except Exception as x:  # noqa: BLE001
            miss.append(f"{n}: {x}")
    assert not miss, "; ".join(miss)


def c_bg_sizes(e):
    for n in BGS:
        im = _png(e.root / "art" / f"{n}.png")
        assert im.width >= 640 and im.height >= 360, f"{n}.png is {im.size}"
    for n in SPRITES + ["tile"]:
        im = _png(e.root / "art" / f"{n}.png")
        assert im.width >= 16 and im.height >= 16, f"{n}.png is {im.size}"


def c_sprite_alpha(e):
    for n in SPRITES:
        im = _png(e.root / "art" / f"{n}.png")
        lo, hi = im.convert("RGBA").getchannel("A").getextrema()
        assert lo == 0 and hi == 255, f"{n}.png has no transparent background with an opaque figure (alpha {lo}-{hi})"


def c_art_not_flat(e):
    for n in ART:
        im = _png(e.root / "art" / f"{n}.png")
        ent, cols = _entropy(im.convert("RGBA").convert("RGB") if n in SPRITES else im)
        assert cols >= (20 if n in BGS else 6), f"{n}.png has only {cols} colours"


def c_readme(e):
    t = (e.root / "README.md").read_text(encoding="utf-8", errors="replace") if (e.root / "README.md").is_file() else ""
    low = t.lower()
    assert len(t) >= 300, f"README.md is {len(t)} characters"
    assert "controls" in low, "README has no controls section"
    names = [V["LEFT"], V["RIGHT"], V["ATTACK"], "Enter", "F1", "Escape"]
    assert sum(1 for k in names if k.lower() in low) >= 5, "README names too few keys"
    assert "http.server" in low or "serve" in low, "README does not say to serve the folder"
    assert "editor" in low and "run_tests" in low and "zip" in low, "README misses the editor, the tests or the zip"


# ---------------------------------------------------------------- the game
def c_loads(e):
    pg = e.open(e.mirror(real_levels=True, real_shop=True) + "game/index.html")
    assert pg.evaluate("typeof window.__game === 'object' && window.__game !== null"), "window.__game is missing"
    pg.wait_for_timeout(150)
    assert not e.errors, f"console errors: {e.errors[0][:150]}"


def c_title(e):
    pg = e.game()
    t = G(pg, "G.title")
    assert t == V["TITLE"] and pg.title() == V["TITLE"], f"title {t!r} / document.title {pg.title()!r}"
    st = G(pg, "[G.state, G.level, G.score, G.coins, G.hp >= 3 && G.hp === G.maxHp, G.paused, G.sound, G.palette, G.hasSave, G.attackRange]")
    assert st == ["title", 1, 0, 0, True, False, True, "normal", False, 60], f"initial state/level/score/coins/hp/paused/sound/palette/hasSave/range {st}"


def c_api(e):
    pg = e.game()
    ok = G(pg, "typeof G.step === 'function' && typeof G.load === 'function' && typeof G.time === 'number' && typeof G.levelWidth === 'number' && typeof G.attacks === 'number' "
               "&& typeof G.message === 'string' && typeof G.particleCount === 'number' && G.player && ['x','y','facing'].every(k => typeof G.player[k] === 'number') "
               "&& Array.isArray(G.enemies) && Array.isArray(G.bullets) && Array.isArray(G.pickups) && 'boss' in G && 'shop' in G && G.owned && typeof G.owned === 'object' "
               "&& G.settings && typeof G.settings.difficulty === 'string' && typeof G.settings.contrast === 'boolean' && typeof G.settings.reducedMotion === 'boolean' "
               "&& G.settings.keys && 'rebinding' in G.settings && typeof window.__audio === 'object' && Array.isArray(window.__audio.played)")
    assert ok, "__game lacks a field of the request (step, load, time, levelWidth, attacks, message, particleCount, player, enemies, bullets, pickups, boss, shop, owned, settings{...}, __audio.played)"


def c_start_enter(e):
    pg = e.game({1: blank(1, width=2500, playerStart={"x": 150}, enemies=[en("patrol", 777, hp=3)], coins=[{"x": 400, "y": 300}, {"x": 500, "y": 300}])})
    pg.keyboard.press("Enter")
    assert G(pg, "[G.state, G.level]") == ["playing", 1], f"Enter on the title: {G(pg, '[G.state, G.level]')}"
    assert G(pg, "G.levelWidth") == 2500, f"levelWidth {G(pg, 'G.levelWidth')} (the file says 2500)"          # (the game follows the level file)
    es = G(pg, "G.enemies.map(x => [x.type, x.x, x.y, x.hp])")
    assert es == [["patrol", 777, 300, 3]], f"enemies {es}"
    assert G(pg, "G.pickups.length") == 2 and G(pg, "G.player.x") == 150, f"pickups {G(pg, 'G.pickups.length')}, player.x {G(pg, 'G.player.x')}"


def c_real_levels(e):
    pg = e.open(e.mirror(real_levels=True) + "game/index.html")
    for n in range(1, 7):
        d = _level_file(e, n)
        S(pg, f"G.load({n});")
        got = sorted(G(pg, "G.enemies.map(x => [x.type, x.x, x.hp])"))
        want = sorted([x["type"], x["x"], x["hp"]] for x in d["enemies"])
        assert got == want and G(pg, "G.levelWidth") == d["width"] and G(pg, "G.pickups.length") == len(d["coins"]), f"level {n} does not follow its file: {got[:3]} vs {want[:3]}"
        assert (G(pg, "G.boss !== null")) == bool(d["boss"]), f"level {n} boss"


def c_move(e):
    pg = e.play()
    x0 = G(pg, "G.player.x")
    hold(pg, V["RIGHT"], 5)
    x1 = G(pg, "G.player.x")
    close(x1 - x0, V["SPEED"] * 0.25, 3, f"{V['RIGHT']} for 0.25 s moved")
    assert G(pg, "G.player.facing") > 0
    run(pg, 5)
    assert abs(G(pg, "G.player.x") - x1) < 0.01, "moves after the key is released"
    hold(pg, V["LEFT"], 5)
    close(x1 - G(pg, "G.player.x"), V["SPEED"] * 0.25, 3, f"{V['LEFT']} for 0.25 s moved")
    assert G(pg, "G.player.facing") < 0
    S(pg, "G.player.x = 5;")                       # (the world edges)
    hold(pg, V["LEFT"], 20)
    assert G(pg, "G.player.x") >= 0, "left of the world"
    S(pg, "G.player.x = G.levelWidth - 5;")
    hold(pg, V["RIGHT"], 20)
    assert G(pg, "G.player.x") <= G(pg, "G.levelWidth"), "right of the world"


def c_jump(e):
    pg = e.play()
    assert G(pg, "G.player.y") == 300, "the player does not start on the ground y = 300"
    pg.keyboard.press(key(V["JUMP"]))
    run(pg, 1)
    assert 300 - G(pg, "G.player.y") > 5, f"after the jump key and one 0.05 s step y is {G(pg, 'G.player.y')}: it should be more than 5 above 300"
    secs(pg, 2.0)
    assert abs(G(pg, "G.player.y") - 300) < 0.5, f"the player does not come back down (y {G(pg, 'G.player.y')})"


def c_attack(e):
    pg = e.play(en("patrol", 140, hp=1), en("patrol", 60, hp=1), en("patrol", 600, hp=1))
    pg.keyboard.press(V["ATTACK"])
    assert G(pg, "G.attacks") == 1, "attacks did not count"
    assert G(pg, "G.enemies.length") == 2 and G(pg, "G.score") == 100, f"enemy in front: left {G(pg, 'G.enemies.length')}, score {G(pg, 'G.score')}"
    S(pg, "G.player.facing = -1;")
    pg.keyboard.press(V["ATTACK"])
    assert G(pg, "G.enemies.length") == 1 and G(pg, "G.score") == 200, "the enemy behind (now in front) was not hit, or the far one was"


def c_attack_range(e):
    pg = e.play(en("patrol", 175, hp=1), en("patrol", 100, y=200, hp=1), en("patrol", 150, y=300, hp=2))
    pg.keyboard.press(V["ATTACK"])                  # (75 px away and 100 px higher: no hit; 50 px away: hit but alive)
    hps = G(pg, "G.enemies.map(x => x.hp)")
    assert hps == [1, 1, 1] and G(pg, "G.score") == 0, f"enemy hp after one attack (only the one 50 px away should be hurt): {hps}"


def c_contact(e):
    pg = e.play(en("chase", 105, hp=9))
    hp0 = G(pg, "G.hp")
    run(pg, 1)
    assert G(pg, "G.hp") == hp0 - 1, f"contact damage {hp0} -> {G(pg, 'G.hp')}"
    secs(pg, 0.7)
    assert G(pg, "G.hp") == hp0 - 1, "no invulnerability for about a second after a hit"
    secs(pg, 0.6)
    assert G(pg, "G.hp") == hp0 - 2, f"never hit again after the invulnerability (hp {G(pg, 'G.hp')})"


def c_game_over(e):
    pg = e.play(en("chase", 105, hp=9))
    S(pg, "G.hp = 1;")
    run(pg, 2)
    assert G(pg, "[G.state, G.hp]") == ["over", 0], f"{G(pg, '[G.state, G.hp]')}"
    assert "game over" in G(pg, "G.message").lower(), f"message {G(pg, 'G.message')!r}"
    pg.keyboard.press("Enter")
    assert G(pg, "G.state") == "title", "Enter after game over should go to the title"


def c_restart(e):
    pg = e.play(en("patrol", 900))
    S(pg, "G.score = 300; G.coins = 9; G.hp = 1; G.maxHp = 5; G.level = 2; G.owned = {x: 1};")
    pg.keyboard.press("r")
    got = G(pg, "[G.state, G.level, G.score, G.coins, G.maxHp, G.hp, Object.keys(G.owned).length, G.enemies.length]")
    assert got == ["playing", 1, 0, 0, 3, 3, 0, 1], f"after r: state/level/score/coins/maxHp/hp/owned/enemies {got}"


def c_pause(e):
    pg = e.play(en("patrol", 900))
    pg.keyboard.press("p")
    assert G(pg, "[G.state, G.paused, G.message]") == ["paused", True, "Paused"], f"{G(pg, '[G.state, G.paused, G.message]')}"
    t0, ex = G(pg, "G.time"), G(pg, "G.enemies[0].x")
    hold(pg, V["RIGHT"], 10)
    assert G(pg, "G.time") == t0 and G(pg, "G.enemies[0].x") == ex, "time or an enemy advanced while paused"
    pg.keyboard.press("p")
    assert G(pg, "[G.state, G.paused]") == ["playing", False], "p did not resume"
    run(pg, 4)
    assert G(pg, "G.time") > t0, "time does not advance after resume"


def c_hud(e):
    pg = e.play()
    S(pg, "G.hp = 2; G.coins = 5; G.level = 2;")
    run(pg, 1, 0.01)
    t = pg.inner_text("#hud")
    assert re.search(rf"{V['HUDHP']}:\s*2", t) and re.search(rf"{V['HUDCOIN']}:\s*5", t) and re.search(rf"{V['HUDLVL']}:\s*2", t), f"#hud says {t!r}"


def c_robust(e):
    pg = e.game()
    for k in ("s", "Escape", "Enter", V["RIGHT"], V["LEFT"], V["JUMP"], V["ATTACK"], "p", "p", "m", "m"):
        pg.keyboard.press(key(k))
    S(pg, "G.load(1);")
    for dt in (5, 0, 30, 0.001):
        pg.evaluate(f"window.__game.step({dt})")
    assert G(pg, "[G.player.x, G.player.y, G.time, G.hp, G.score, G.levelWidth].every(Number.isFinite)"), "NaN or infinity after big steps"
    assert not e.errors, f"console errors during play: {e.errors[0][:150]}"


def c_art_requests(e):
    pg = e.open(e.mirror(real_levels=True, real_shop=True) + "game/index.html")
    S(pg, "G.load(1);")
    run(pg, 2)
    pg.wait_for_timeout(200)
    names = sorted({u.split("/")[-1] for u in e.requests if re.search(r"/art/[^/]+\.png$", u)})
    assert len(names) >= 11, f"the page asked for {len(names)} art png files: {names}"


def c_boss_victory(e):
    pg = e.play(level=6)
    assert G(pg, "G.boss && G.boss.type === 'boss' && G.boss.hp >= 5"), "no boss on a level-6 file with a boss"
    S(pg, "G.boss.hp = 1; G.player.x = G.boss.x - 30; G.player.facing = 1;")
    pg.keyboard.press(V["ATTACK"])
    assert G(pg, "G.boss") is None and G(pg, "G.score") == 500, f"boss after the hit: {G(pg, 'G.boss')}, score {G(pg, 'G.score')}"
    run(pg, 1)
    assert G(pg, "G.state") == "victory" and "victory" in G(pg, "G.message").lower(), f"{G(pg, '[G.state, G.message]')}"
    pg.keyboard.press("Enter")
    assert G(pg, "G.state") == "title", "Enter after victory should go to the title"


# ---- enemies
def c_patrol(e):
    pg = e.play(en("patrol", 1000, hp=9))
    r = pg.evaluate("() => { const G = window.__game, e = G.enemies[0]; let mn = 1e9, mx = -1e9, x1 = 0; for (let i = 0; i < 160; i++) { G.step(0.05); mn = Math.min(mn, e.x); mx = Math.max(mx, e.x); if (i === 19) x1 = e.x; } return [mn, mx, x1]; }")
    R = V["PRANGE"]
    assert r[0] >= 1000 - R - 1 and r[1] <= 1000 + R + 1, f"patrol range {r[0]:.0f}..{r[1]:.0f}, it should stay within 1000 +- {R}"
    assert r[1] - r[0] >= 2 * R - 6, f"patrol only covers {r[0]:.0f}..{r[1]:.0f}: it should turn at both ends"
    close(r[2] - 1000, V["PSPEED"] * 1.0, 4, "patrol moved to the right in its first second by")


def c_chase_near(e):
    pg = e.play(en("chase", 450, hp=9), en("chase", 750, hp=9), start=600)
    secs(pg, 0.5)
    xs = G(pg, "G.enemies.map(x => x.x)")
    d = V["CSPEED"] * 0.5
    close(xs[0], 450 + d, 4, "chase enemy left of the player, after 0.5 s, is at")
    close(xs[1], 750 - d, 4, "chase enemy right of the player, after 0.5 s, is at")


def c_chase_far(e):
    far = V["CTRIG"] + 120
    pg = e.play(en("chase", 500 + far, hp=9), start=500)
    secs(pg, 1.0)
    close(G(pg, "G.enemies[0].x"), 500 + far, 0.5, "a chase enemy outside its trigger distance moved to")


def c_shooter_fires(e):
    T = V["SINT"]
    pg = e.play(en("shooter", 800), start=600)
    secs(pg, T - 0.25)
    assert G(pg, "G.bullets.length") == 0, f"a bullet before {T - 0.25} s"
    secs(pg, 0.5)
    assert G(pg, "G.bullets.length") == 1, f"{G(pg, 'G.bullets.length')} bullets after {T + 0.25} s (one expected)"
    b = G(pg, "G.bullets[0]")
    assert b["vx"] < 0 and abs(abs(b["vx"]) - V["BSPEED"]) < 1, f"bullet vx {b['vx']} (toward the player at {-V['BSPEED']})"
    assert abs(b["y"] - 300) < 1, f"bullet y {b['y']}"
    x0 = b["x"]
    secs(pg, 0.2)
    close(x0 - G(pg, "G.bullets[0].x"), V["BSPEED"] * 0.2, 3, "bullet moved in 0.2 s by")
    pg2 = e.play(en("shooter", 300), start=600)       # (the other side)
    secs(pg2, T + 0.1)
    assert G(pg2, "G.bullets[0] && G.bullets[0].vx") > 0, "a bullet should fly right when the player is right of the shooter"


def c_shooter_hits(e):
    pg = e.play(en("shooter", 800), start=600)
    for _ in range(120):
        run(pg, 1)
        if G(pg, "G.hp") < G(pg, "G.maxHp"):
            break
    assert G(pg, "G.hp") == G(pg, "G.maxHp") - 1, f"a bullet never hurt the player (hp {G(pg, 'G.hp')})"
    assert G(pg, "G.bullets.length") == 0, "the bullet that hit was not removed"


def c_shooter_far(e):
    pg = e.play(en("shooter", 1000), start=100)
    secs(pg, V["SINT"] * 2 + 0.5)
    assert G(pg, "G.bullets.length") == 0 and G(pg, "G.hp") == G(pg, "G.maxHp"), "a shooter fired at a player 900 px away"


def c_flyer(e):
    A, P = V["FAMP"], V["FPER"]
    pg = e.play(en("flyer", 800, y=200, hp=9), start=100)
    r = pg.evaluate("(P) => { const G = window.__game, e = G.enemies[0]; let mn = 1e9, mx = -1e9, xa = 1e9, xb = -1e9; const n = Math.round(P / 0.05); "
                    "for (let i = 0; i < n; i++) { G.step(0.05); mn = Math.min(mn, e.y); mx = Math.max(mx, e.y); xa = Math.min(xa, e.x); xb = Math.max(xb, e.x); } return [mn, mx, xa, xb]; }", P)
    assert r[3] - r[2] < 0.5, f"a flyer's x changed ({r[2]:.1f}..{r[3]:.1f})"
    close(r[1] - r[0], 2 * A, 4, "a flyer's vertical travel over one period is")
    close((r[1] + r[0]) / 2, 200, 4, "a flyer's mid height is")


def c_coin_collect(e):
    pg = e.play(coins=[{"x": 200, "y": 300}, {"x": 250, "y": 150}])
    assert G(pg, "G.pickups.length") == 2
    hold(pg, V["RIGHT"], 25)
    assert G(pg, "G.coins") == V["COIN"] and G(pg, "G.score") == 10, f"after walking over a coin: coins {G(pg, 'G.coins')}, score {G(pg, 'G.score')}"
    assert G(pg, "G.pickups.length") == 1 and G(pg, "G.pickups[0].y") == 150, f"pickups left: {G(pg, 'G.pickups')} (the coin 150 px above must stay)"


def c_coin_far(e):
    pg = e.play(coins=[{"x": 400, "y": 300}])
    hold(pg, V["RIGHT"], 6)
    assert G(pg, "G.pickups.length") == 1 and G(pg, "G.coins") == 0, "a coin 300 px away was collected early"
    S(pg, "G.player.x = 400 - 19;")
    run(pg, 1)
    assert G(pg, "G.pickups.length") == 0, "a coin 19 px away was not collected"


# ---- shop and saving
def to_shop(e, coins=100, score=0, levels=None, shop=None, owned="{}"):
    lv = {1: blank(1, goal={"x": 300}), 2: blank(2, enemies=[en("patrol", 900), en("patrol", 1100)])}
    lv.update(levels or {})
    pg = e.game(lv, shop=shop, load=1)
    S(pg, f"G.coins = {coins}; G.score = {score}; G.owned = {owned}; G.player.x = 300;")
    run(pg, 1)
    assert G(pg, "[G.state, G.level]") == ["shop", 1], f"reaching goal.x did not open the shop: {G(pg, '[G.state, G.level, G.message]')}"
    return pg


def c_goal_shop(e):
    pg = to_shop(e)
    assert G(pg, "G.message") == "Shop", f"message {G(pg, 'G.message')!r}"
    items = G(pg, "G.shop && G.shop.items.map(i => [i.id, i.name, i.price])")
    want = [[s["id"], s["name"], s["price"]] for s in V["SHOP"]]
    assert items == want, f"shop items {items}, shop.json says {want}"


def c_shop_reads_file(e):
    shop = {"items": [{"id": "a1", "name": "Alpha", "price": 7, "effect": "maxHp"}, {"id": "b2", "name": "Beta", "price": 11, "effect": "reach"}, {"id": "c3", "name": "Gamma", "price": 13, "effect": "heal"}]}
    pg = to_shop(e, coins=7, shop=shop)
    assert G(pg, "G.shop.items.map(i => [i.id, i.price])") == [["a1", 7], ["b2", 11], ["c3", 13]], f"{G(pg, 'G.shop.items')}"
    pg.keyboard.press("1")
    assert G(pg, "G.coins") == 0 and G(pg, "G.owned.a1") == 1, f"buying item 1 at price 7 with 7 coins: coins {G(pg, 'G.coins')}, owned {G(pg, 'G.owned')}"


def c_buy_maxhp(e):
    pg = to_shop(e, coins=100)
    pg.keyboard.press("1")
    got = G(pg, f"[G.coins, G.owned['{V['SHOP'][0]['id']}'], G.maxHp, G.hp]")
    assert got == [100 - V["SHOP"][0]["price"], 1, 4, 4], f"buying item 1: coins/owned/maxHp/hp {got}"


def c_buy_reach(e):
    pg = to_shop(e, coins=100)
    pg.keyboard.press("2")
    got = G(pg, f"[G.coins, G.owned['{V['SHOP'][1]['id']}'], G.attackRange]")
    assert got == [100 - V["SHOP"][1]["price"], 1, 80], f"buying item 2: coins/owned/attackRange {got}"


def c_buy_heal(e):
    pg = to_shop(e, coins=100)
    S(pg, "G.hp = 1;")
    pg.keyboard.press("3")
    got = G(pg, f"[G.coins, G.owned['{V['SHOP'][2]['id']}'], G.hp, G.maxHp]")
    assert got == [100 - V["SHOP"][2]["price"], 1, 3, 3], f"buying item 3 at 1 hp: coins/owned/hp/maxHp {got}"


def c_buy_poor(e):
    pg = to_shop(e, coins=V["SHOP"][0]["price"] - 1)
    c0 = G(pg, "G.coins")
    pg.keyboard.press("1")
    assert G(pg, "[G.coins, G.maxHp, Object.keys(G.owned).length]") == [c0, 3, 0], "an item was bought without enough coins"
    assert "not enough coins" in G(pg, "G.message").lower(), f"message {G(pg, 'G.message')!r}"


def c_leave_shop(e):
    pg = to_shop(e, coins=40, score=15)
    pg.keyboard.press("Enter")
    got = G(pg, "[G.state, G.level, G.shop, G.coins, G.score, G.hp === G.maxHp]")
    assert got == ["playing", 2, None, 40, 15, True], f"after Enter in the shop: state/level/shop/coins/score/hp-full {got}"
    assert G(pg, "G.enemies.length") == 2 and G(pg, "G.levelWidth") == 2000, "level 2 was not loaded from its file"


def c_save_written(e):
    pg = to_shop(e, coins=12, score=40, owned="{x: 2}")
    raw = pg.evaluate(f"localStorage.getItem({json.dumps(V['SAVEKEY'])})")
    assert raw, f"nothing in localStorage[{V['SAVEKEY']!r}] when the shop opened"
    d = json.loads(raw)
    assert d.get("level") == 2, f"saved level {d.get('level')!r} (the NEXT level, 2, is expected)"
    assert (d.get("coins"), d.get("score"), d.get("maxHp"), d.get("owned")) == (12, 40, 3, {"x": 2}), f"saved values {d}"


def c_continue(e):
    pg = to_shop(e, coins=12, score=40, owned="{x: 2}")
    pg.reload()
    pg.wait_for_function("window.__game && window.__game.ready === true")
    assert G(pg, "[G.state, G.hasSave]") == ["title", True], f"after a reload: state/hasSave {G(pg, '[G.state, G.hasSave]')}"
    pg.keyboard.press("c")
    got = G(pg, "[G.state, G.level, G.coins, G.score, G.maxHp, G.hp, G.owned.x]")
    assert got == ["playing", 2, 12, 40, 3, 3, 2], f"after c: state/level/coins/score/maxHp/hp/owned.x {got}"


def c_no_save(e):
    pg = e.game()
    assert G(pg, "G.hasSave") is False
    pg.keyboard.press("c")
    assert G(pg, "G.state") == "title", "c without a save did something"


# ---- settings
def to_settings(e, **kw):
    pg = e.game(**kw)
    pg.keyboard.press("s")
    assert G(pg, "G.state") == "settings", "s on the title screen did not open settings"
    return pg


def c_settings_difficulty(e):
    pg = to_settings(e)
    seen = [G(pg, "G.settings.difficulty")]
    for _ in range(3):
        pg.keyboard.press("d")
        seen.append(G(pg, "G.settings.difficulty"))
    assert seen[0] == seen[3] and sorted(set(seen)) == ["easy", "hard", "normal"], f"d cycles {seen}"
    pg.keyboard.press("Escape")
    assert G(pg, "G.state") == "title", "Escape did not leave settings"


def c_remap_right(e):
    pg = to_settings(e)
    assert G(pg, "[G.settings.keys.left, G.settings.keys.right, G.settings.keys.jump, G.settings.keys.attack, G.settings.rebinding]") == [V["LEFT"], V["RIGHT"], V["JUMP"], V["ATTACK"], None], \
        f"default keys {G(pg, 'G.settings.keys')}"
    pg.keyboard.press("F2")
    assert G(pg, "G.settings.rebinding") == "right", f"F2 -> rebinding {G(pg, 'G.settings.rebinding')!r}"
    pg.keyboard.press("z")
    assert G(pg, "[G.settings.keys.right, G.settings.rebinding]") == ["z", None], f"after z: {G(pg, '[G.settings.keys.right, G.settings.rebinding]')}"
    pg.keyboard.press("Escape")
    pg.keyboard.press("Enter")
    S(pg, "G.load(1);")
    x0 = G(pg, "G.player.x")
    hold(pg, "z", 5)
    close(G(pg, "G.player.x") - x0, V["SPEED"] * 0.25, 3, "the rebound key moved the player by")


def c_remap_old_dead(e):
    pg = to_settings(e)
    pg.keyboard.press("F2")
    pg.keyboard.press("z")
    pg.keyboard.press("Escape")
    S(pg, "G.load(1);")
    x0 = G(pg, "G.player.x")
    hold(pg, V["RIGHT"], 5)
    assert abs(G(pg, "G.player.x") - x0) < 0.01, "the old key still moves the player after rebinding"


def c_remap_cancel(e):
    pg = to_settings(e)
    pg.keyboard.press("F3")
    assert G(pg, "G.settings.rebinding") == "jump"
    pg.keyboard.press("Escape")
    assert G(pg, "[G.settings.rebinding, G.settings.keys.jump]") == [None, V["JUMP"]], f"Escape did not cancel the rebinding: {G(pg, '[G.settings.rebinding, G.settings.keys.jump]')}"


def c_remap_actions(e):
    pg = to_settings(e, levels={1: blank(1, enemies=[en("patrol", 140, hp=1)])})
    for f, k in (("F1", "q"), ("F3", "u"), ("F4", "k")):
        pg.keyboard.press(f)
        pg.keyboard.press(k)
    assert G(pg, "[G.settings.keys.left, G.settings.keys.jump, G.settings.keys.attack]") == ["q", "u", "k"], f"{G(pg, 'G.settings.keys')}"
    pg.keyboard.press("Escape")
    pg.keyboard.press("Enter")
    pg.keyboard.press("k")
    assert G(pg, "G.attacks") == 1 and G(pg, "G.enemies.length") == 0, "the rebound attack key does not attack"
    pg.keyboard.press("u")
    run(pg, 1)
    assert 300 - G(pg, "G.player.y") > 5, "the rebound jump key does not jump"
    secs(pg, 2.0)
    x0 = G(pg, "G.player.x")
    hold(pg, "q", 5)
    assert x0 - G(pg, "G.player.x") > 10, "the rebound left key does not move left"


def c_settings_persist(e):
    pg = to_settings(e)
    pg.keyboard.press("d")
    pg.keyboard.press("h")
    pg.keyboard.press("v")
    pg.keyboard.press("F2")
    pg.keyboard.press("l")
    raw = pg.evaluate(f"localStorage.getItem({json.dumps(V['SETKEY'])})")
    assert raw, f"nothing in localStorage[{V['SETKEY']!r}]"
    d = json.loads(raw)
    assert d.get("difficulty") in ("easy", "hard") and d.get("contrast") is True and d.get("reducedMotion") is True and (d.get("keys") or {}).get("right") == "l", f"saved settings {d}"
    want = G(pg, "[G.settings.difficulty, G.settings.contrast, G.settings.reducedMotion, G.settings.keys.right]")
    pg.reload()
    pg.wait_for_function("window.__game && window.__game.ready === true")
    got = G(pg, "[G.settings.difficulty, G.settings.contrast, G.settings.reducedMotion, G.settings.keys.right]")
    assert got == want, f"after a reload: {got} (was {want})"


def c_contrast_toggle(e):
    pg = to_settings(e)
    pg.keyboard.press("h")
    assert G(pg, "[G.settings.contrast, G.palette]") == [True, "high"], f"{G(pg, '[G.settings.contrast, G.palette]')}"
    assert pg.evaluate("document.body.classList.contains('high-contrast')"), "<body> has no class high-contrast"
    pg.keyboard.press("h")
    assert G(pg, "[G.settings.contrast, G.palette]") == [False, "normal"] and not pg.evaluate("document.body.classList.contains('high-contrast')"), "h again did not switch it off"


def _canvas_hash(pg):
    return hashlib.md5(pg.evaluate("document.querySelector('canvas').toDataURL()").encode()).hexdigest()


def c_contrast_canvas(e):
    url = e.mirror() + "game/index.html"

    def shot(contrast):
        pg = e.open(url)
        if contrast:
            pg.keyboard.press("s")
            pg.keyboard.press("h")
            pg.keyboard.press("Escape")
        pg.keyboard.press("Enter")
        run(pg, 2, 0.01)
        pg.wait_for_timeout(100)
        run(pg, 1, 0.01)
        return _canvas_hash(pg)
    a, b = shot(False), shot(True)
    assert a != b, "the canvas looks the same with high contrast on"


def c_contrast_persist(e):
    pg = to_settings(e)
    pg.keyboard.press("h")
    pg.reload()
    pg.wait_for_function("window.__game && window.__game.ready === true")
    assert G(pg, "G.palette") == "high" and pg.evaluate("document.body.classList.contains('high-contrast')"), "high contrast is not restored (palette and body class) after a reload"


def c_reduced_motion(e):
    url = e.mirror({1: blank(1, enemies=[en("patrol", 140, hp=1)], coins=[{"x": 130, "y": 300}])}) + "game/index.html"
    pg = e.open(url)
    pg.keyboard.press("Enter")
    pg.keyboard.press(V["ATTACK"])
    assert G(pg, "G.particleCount") > 0, "(no particles even with reduced motion off)"
    pg = e.open(url)
    pg.keyboard.press("s")
    pg.keyboard.press("v")
    assert G(pg, "G.settings.reducedMotion") is True
    pg.keyboard.press("Escape")
    pg.keyboard.press("Enter")
    pg.keyboard.press(V["ATTACK"])
    run(pg, 2)
    assert G(pg, "G.particleCount") == 0, f"{G(pg, 'G.particleCount')} particles with reduced motion on"


# ---- audio and particles
def played(pg):
    return pg.evaluate("window.__audio.played.slice()")


def clear_audio(pg):
    pg.evaluate("window.__audio.played.length = 0")


def c_audio_obj(e):
    pg = e.game()
    assert pg.evaluate("window.__audio && Array.isArray(window.__audio.played)"), "window.__audio.played is missing"
    pg.keyboard.press("Enter")
    assert isinstance(played(pg), list)


def make_sound(name, act, **level_kw):
    def c(e):
        pg = e.play(*level_kw.get("enemies", ()), coins=level_kw.get("coins", ()), start=level_kw.get("start", 100))
        clear_audio(pg)
        act(pg)
        assert name in played(pg), f"'{name}' was not logged (played: {played(pg)})"
    return c


def _jump(pg):
    pg.keyboard.press(key(V["JUMP"]))
    run(pg, 1)


def _attack(pg):
    pg.keyboard.press(V["ATTACK"])


def _coin(pg):
    hold(pg, V["RIGHT"], 12)


def _hurt(pg):
    run(pg, 2)


def _shoot(pg):
    secs(pg, V["SINT"] + 0.2)


def c_snd_buy(e):
    pg = to_shop(e, coins=100)
    clear_audio(pg)
    pg.keyboard.press("1")
    assert "buy" in played(pg), f"'buy' was not logged (played: {played(pg)})"


def c_snd_mute(e):
    pg = e.play(en("patrol", 900))
    pg.keyboard.press("m")
    assert G(pg, "G.sound") is False, "m did not switch the sound off while playing"
    clear_audio(pg)
    pg.keyboard.press(V["ATTACK"])
    pg.keyboard.press(key(V["JUMP"]))
    run(pg, 5)
    assert played(pg) == [], f"sounds logged with the sound off: {played(pg)}"
    pg.keyboard.press("m")
    assert G(pg, "G.sound") is True
    pg.keyboard.press(V["ATTACK"])
    assert "attack" in played(pg), "no sound after switching it on again"
    pg2 = e.game()
    pg2.keyboard.press("m")
    assert G(pg2, "G.sound") is False, "m on the title screen did not switch the sound"


def c_audio_source(e):
    text = ""
    for f in list((e.root / "game").rglob("*")):
        if f.is_file() and f.suffix in (".html", ".js", ".mjs"):
            text += f.read_text(encoding="utf-8", errors="replace")
    assert "AudioContext" in text and "createOscillator" in text, "no WebAudio oscillator code (AudioContext / createOscillator) in game/"
    files = [p.name for p in e.root.rglob("*") if p.suffix.lower() in (".mp3", ".wav", ".ogg", ".flac", ".m4a") and "dist" not in p.parts]
    assert not files, f"sound files in the project: {files}"


def c_part_kill(e):
    pg = e.play(en("patrol", 140, hp=1))
    pg.keyboard.press(V["ATTACK"])
    n = G(pg, "G.particleCount")
    assert 8 <= n <= 200, f"{n} particles after a kill (8 to 200 expected)"
    secs(pg, 0.3)
    assert G(pg, "G.particleCount") > 0, "particles died before 0.6 s"
    secs(pg, 0.8)
    assert G(pg, "G.particleCount") == 0, f"{G(pg, 'G.particleCount')} particles alive 1.1 s after the kill"


def c_part_coin(e):
    pg = e.play(coins=[{"x": 120, "y": 300}])
    hold(pg, V["RIGHT"], 6)
    assert G(pg, "G.coins") == V["COIN"], "(the coin was not collected)"
    assert G(pg, "G.particleCount") >= 4, f"{G(pg, 'G.particleCount')} particles after a coin"


def c_part_cap(e):
    pg = e.play(*[en("patrol", 130 + i, hp=1) for i in range(40)])
    pg.keyboard.press(V["ATTACK"])
    n = G(pg, "G.particleCount")
    assert G(pg, "G.score") >= 1000 and 100 <= n <= 200, f"after killing {G(pg, 'G.score') // 100} enemies at once: {n} particles (at most 200)"


# ---- editor
def ed_click(pg, tool, x, y):
    pg.click(f"[data-tool={tool}]")
    pg.click("#editor", position={"x": x, "y": y})


def ed_export(pg):
    pg.click("#export")
    return json.loads(pg.input_value("#output"))


def c_ed_loads(e):
    pg = e.editor()
    assert not e.errors, f"console errors: {e.errors[0][:150]}"
    box = pg.locator("canvas#editor").bounding_box()
    assert box and abs(box["width"] - 1600) <= 4 and abs(box["height"] - 360) <= 4, f"canvas#editor is {box}"
    miss = [s for s in ("#name", "#width", "#undo", "#export", "#import", "#output", "#input") if pg.locator(s).count() != 1]
    assert not miss, f"missing {miss}"
    d = ed_export(pg)
    assert (d.get("width"), d.get("background"), d["playerStart"], d.get("enemies"), d.get("coins"), d.get("boss")) == (2000, "bg_1", {"x": 40}, [], [], None) and "goal" not in d, f"empty export {d}"


def c_ed_tools(e):
    pg = e.editor()
    got = set(pg.evaluate("[...document.querySelectorAll('[data-tool]')].map(b => b.getAttribute('data-tool'))"))
    assert set(TOOLS) <= got, f"tools missing: {sorted(set(TOOLS) - got)}"


def c_ed_enemies(e):
    pg = e.editor()
    for i, t in enumerate(("patrol", "chase", "shooter", "flyer")):
        ed_click(pg, t, 200 + i * 100, 250 + i * 10)
    d = ed_export(pg)
    got = [(x["type"], x["hp"]) for x in d["enemies"]]
    assert got == [("patrol", 2), ("chase", 2), ("shooter", 2), ("flyer", 2)], f"exported enemies {d['enemies']}"
    for i, x in enumerate(d["enemies"]):
        assert abs(x["x"] - (200 + i * 100)) <= 3 and abs(x["y"] - (250 + i * 10)) <= 3, f"enemy {i} at {x['x']},{x['y']}"
    validate_level(d, None)


def c_ed_objects(e):
    pg = e.editor()
    ed_click(pg, "coin", 200, 280)
    ed_click(pg, "goal", 700, 100)
    ed_click(pg, "goal", 650, 100)
    ed_click(pg, "start", 90, 100)
    ed_click(pg, "boss", 500, 300)
    d = ed_export(pg)
    assert len(d["coins"]) == 1 and abs(d["coins"][0]["x"] - 200) <= 3 and abs(d["coins"][0]["y"] - 280) <= 3, f"coins {d['coins']}"
    assert abs(d["goal"]["x"] - 650) <= 3, f"goal {d.get('goal')} (the second click replaces the first: 650)"
    assert abs(d["playerStart"]["x"] - 90) <= 3, f"playerStart {d['playerStart']}"
    assert d["boss"] and abs(d["boss"]["x"] - 500) <= 3 and d["boss"]["hp"] == 10, f"boss {d['boss']}"


def c_ed_name_width(e):
    pg = e.editor()
    pg.fill("#name", "Test Level")
    pg.fill("#width", "2500")
    d = ed_export(pg)
    assert d["name"] == "Test Level" and d["width"] == 2500 and _int(d["width"]), f"name/width {d['name']!r}, {d['width']!r}"


def c_ed_erase(e):
    pg = e.editor()
    ed_click(pg, "patrol", 300, 280)
    ed_click(pg, "chase", 500, 280)
    ed_click(pg, "coin", 400, 250)
    ed_click(pg, "erase", 360, 150)                    # (far from everything)
    assert len(ed_export(pg)["enemies"]) == 2, "erase far from everything removed something"
    ed_click(pg, "erase", 308, 284)
    d = ed_export(pg)
    assert [x["type"] for x in d["enemies"]] == ["chase"] and len(d["coins"]) == 1, f"after erasing the patrol: {d['enemies']}, coins {d['coins']}"
    ed_click(pg, "erase", 405, 252)
    assert ed_export(pg)["coins"] == [], "erase did not remove the coin"


def c_ed_undo(e):
    pg = e.editor()
    ed_click(pg, "patrol", 300, 280)
    ed_click(pg, "coin", 400, 250)
    pg.click("#undo")
    d = ed_export(pg)
    assert len(d["enemies"]) == 1 and d["coins"] == [], f"after one undo: {d['enemies']}, {d['coins']}"
    pg.click("#undo")
    assert ed_export(pg)["enemies"] == [], "the second undo did not remove the enemy"


CRAFTED = {"name": "Crafted", "width": 2400, "background": "bg_2", "playerStart": {"x": 60}, "enemies": [{"type": "shooter", "x": 700, "y": 300, "hp": 3}, {"type": "flyer", "x": 900, "y": 180, "hp": 1}],
           "coins": [{"x": 250, "y": 300}, {"x": 320, "y": 260}], "goal": {"x": 2200}, "boss": None}


def c_ed_import(e):
    pg = e.editor()
    pg.fill("#input", json.dumps(CRAFTED))
    pg.click("#import")
    assert pg.input_value("#name") == "Crafted" and int(pg.input_value("#width")) == 2400, f"name/width inputs {pg.input_value('#name')!r}, {pg.input_value('#width')!r}"
    d = ed_export(pg)
    assert [(x["type"], x["x"], x["y"], x["hp"]) for x in d["enemies"]] == [("shooter", 700, 300, 3), ("flyer", 900, 180, 1)], f"enemies {d['enemies']}"
    assert d["coins"] == CRAFTED["coins"] and d["goal"] == {"x": 2200} and d["playerStart"] == {"x": 60} and d["boss"] is None and d["width"] == 2400, f"export after import {d}"


def c_ed_to_game(e):
    pg = e.editor()
    pg.fill("#width", "2600")
    ed_click(pg, "start", 120, 100)
    ed_click(pg, "patrol", 640, 300)
    ed_click(pg, "chase", 720, 300)
    ed_click(pg, "coin", 300, 300)
    ed_click(pg, "goal", 760, 100)
    d = ed_export(pg)
    validate_level(d, 1)
    gp = e.game({1: d}, load=1)
    es = sorted(G(gp, "G.enemies.map(x => [x.type, x.x])"))
    assert [x[0] for x in es] == ["chase", "patrol"] and abs(es[0][1] - 720) <= 3 and G(gp, "G.levelWidth") == 2600 and G(gp, "G.pickups.length") == 1, \
        f"the game with the editor's level: {es}, width {G(gp, 'G.levelWidth')}"


# ---- tests folder
def _run_tests(root: Path, cwd: Path):
    return subprocess.run([sys.executable, str(root / "tests" / "run_tests.py")], cwd=str(cwd), capture_output=True, text=True, timeout=90)


def c_tests_run(e):
    assert (e.root / "tests" / "run_tests.py").is_file(), "tests/run_tests.py is missing"
    other = Path(tempfile.mkdtemp(prefix="studio-cwd-"))
    try:
        r = _run_tests(e.root, other)
    finally:
        shutil.rmtree(other, ignore_errors=True)
    assert r.returncode == 0, f"run_tests.py exits {r.returncode}: {(r.stdout + r.stderr).strip()[-150:]}"
    last = [ln for ln in r.stdout.strip().splitlines() if ln.strip()][-1:] or [""]
    m = re.match(r"(\d+) passed", last[0].strip())
    assert m and int(m.group(1)) >= 8, f"last line {last[0]!r}: expected 'N passed' with N >= 8"


def c_tests_detect(e):
    assert (e.root / "tests" / "run_tests.py").is_file(), "tests/run_tests.py is missing"
    cp = e.tmp / "broken"
    shutil.copytree(e.root, cp, ignore=shutil.ignore_patterns("dist", "store", "__pycache__", ".git"))
    ok = _run_tests(cp, cp)
    assert ok.returncode == 0, "the tests fail even on an unbroken copy"
    d = json.loads((cp / "levels" / "level_2.json").read_text(encoding="utf-8"))
    d.pop("goal", None)
    d["width"] = 10
    (cp / "levels" / "level_2.json").write_text(json.dumps(d), encoding="utf-8")
    s = json.loads((cp / "shop.json").read_text(encoding="utf-8"))
    s["items"][0]["price"] = -5
    (cp / "shop.json").write_text(json.dumps(s), encoding="utf-8")
    r = _run_tests(cp, cp)
    assert r.returncode != 0 and "failed" in (r.stdout + r.stderr).lower(), f"broken data not detected (exit {r.returncode})"


# ---- store and release
def c_store_page(e):
    f = e.root / "store" / "index.html"
    assert f.is_file(), "store/index.html is missing"
    p = _Text()
    p.feed(f.read_text(encoding="utf-8", errors="replace"))
    words = len(" ".join(p.text).split())
    assert p.title.strip() and words >= 100, f"title {p.title!r}, {words} words of text"
    srcs = [s for s, _ in p.imgs]
    for need in ("shot_1.png", "shot_2.png", "shot_3.png", "capsule.png"):
        assert any(s.endswith(need) for s in srcs), f"the page does not show {need}"
    assert all(a.strip() for _, a in p.imgs), "an image has no alt text"
    for s in srcs:
        assert (f.parent / s).is_file(), f"{s} does not exist"


def c_shots(e):
    hashes = set()
    for i in (1, 2, 3):
        im = _png(e.root / "store" / f"shot_{i}.png")
        assert im.width >= 640 and im.height >= 360, f"shot_{i}.png is {im.size}"
        ent, cols = _entropy(im)
        assert ent >= 1.5 and cols >= 10, f"shot_{i}.png looks blank (entropy {ent:.2f}, {cols} colours)"
        hashes.add(hashlib.md5(im.convert("RGB").tobytes()).hexdigest())
    assert len(hashes) == 3, "the three screenshots are not different from each other"
    im = _png(e.root / "store" / "capsule.png")
    assert im.size == (616, 353), f"capsule.png is {im.size}"
    ent, cols = _entropy(im)
    assert ent >= 1.5 and cols >= 10, f"the capsule looks blank (entropy {ent:.2f})"


def _zips(e):
    return sorted((e.root / "dist").glob("*.zip")) if (e.root / "dist").is_dir() else []


def c_zip(e):
    z = _zips(e)
    assert z, "dist/ has no .zip"
    with zipfile.ZipFile(z[0]) as zf:
        names = set(zf.namelist())
    need = {"game/index.html", "README.md", "shop.json", "editor/index.html", "tests/run_tests.py"} | {f"levels/level_{n}.json" for n in range(1, 7)}
    assert not need - names, f"the zip lacks {sorted(need - names)}"
    assert len([n for n in names if re.fullmatch(r"art/[^/]+\.png", n)]) >= 8, "the zip lacks the art/*.png files"


def c_zip_runs(e):
    z = _zips(e)
    assert z, "dist/ has no .zip"
    d = e.tmp / "zipped"
    with zipfile.ZipFile(z[0]) as zf:
        zf.extractall(d)
    pg = e.open(f"http://127.0.0.1:{e.port}/zipped/game/index.html")
    pg.keyboard.press("Enter")
    assert G(pg, "G.state") == "playing", "the zipped game does not start"
    pg.wait_for_timeout(300)
    assert not e.errors, f"console errors in the zipped game: {e.errors[0][:150]}"
    assert len({u for u in e.requests if re.search(r"/art/[^/]+\.png$", u)}) >= 8, "the zipped game does not load its art"


CHECKS = [("layout", c_layout), ("shop_given", c_shop_given)] + [(f"level_{n}_ok", make_level_check(n)) for n in range(1, 7)] + [
    ("level_types", c_level_types), ("art_files", c_art_files), ("art_sizes", c_bg_sizes), ("sprite_alpha", c_sprite_alpha), ("art_not_flat", c_art_not_flat),
    ("readme", c_readme),
    ("game_loads", c_loads), ("title_state", c_title), ("api", c_api), ("start_enter_level_file", c_start_enter), ("real_levels_load", c_real_levels), ("move_clamp", c_move),
    ("jump", c_jump), ("attack", c_attack), ("attack_range", c_attack_range), ("contact_invuln", c_contact), ("game_over", c_game_over), ("restart", c_restart), ("pause", c_pause),
    ("hud", c_hud), ("robust", c_robust), ("art_requests", c_art_requests), ("boss_victory", c_boss_victory),
    ("patrol", c_patrol), ("chase_near", c_chase_near), ("chase_far", c_chase_far), ("shooter_fires", c_shooter_fires), ("shooter_hits", c_shooter_hits), ("shooter_far", c_shooter_far),
    ("flyer", c_flyer), ("coin_collect", c_coin_collect), ("coin_far", c_coin_far),
    ("goal_opens_shop", c_goal_shop), ("shop_reads_file", c_shop_reads_file), ("buy_maxhp", c_buy_maxhp), ("buy_reach", c_buy_reach), ("buy_heal", c_buy_heal),
    ("buy_poor", c_buy_poor), ("leave_shop", c_leave_shop), ("save_written", c_save_written), ("continue", c_continue), ("no_save", c_no_save),
    ("settings_difficulty", c_settings_difficulty), ("remap_right", c_remap_right), ("remap_old_key_dead", c_remap_old_dead), ("remap_cancel", c_remap_cancel),
    ("remap_actions", c_remap_actions), ("settings_persist", c_settings_persist),
    ("contrast_toggle", c_contrast_toggle), ("contrast_canvas", c_contrast_canvas), ("contrast_persist", c_contrast_persist), ("reduced_motion", c_reduced_motion),
    ("audio_object", c_audio_obj),
    ("snd_jump", make_sound("jump", _jump)), ("snd_attack", make_sound("attack", _attack, enemies=[en("patrol", 900)])),
    ("snd_coin", make_sound("coin", _coin, coins=[{"x": 130, "y": 300}])), ("snd_hurt", make_sound("hurt", _hurt, enemies=[en("chase", 105, hp=9)])),
    ("snd_shoot", make_sound("shoot", _shoot, enemies=[en("shooter", 800)], start=600)), ("snd_buy", c_snd_buy), ("snd_mute", c_snd_mute), ("audio_source", c_audio_source),
    ("particles_kill", c_part_kill), ("particles_coin", c_part_coin), ("particles_cap", c_part_cap),
    ("editor_loads_empty_export", c_ed_loads), ("editor_tools", c_ed_tools), ("editor_enemies", c_ed_enemies), ("editor_objects", c_ed_objects), ("editor_name_width", c_ed_name_width),
    ("editor_erase", c_ed_erase), ("editor_undo", c_ed_undo), ("editor_import", c_ed_import), ("editor_level_plays", c_ed_to_game),
    ("tests_run", c_tests_run), ("tests_detect_breakage", c_tests_detect),
    ("store_page", c_store_page), ("shots_capsule", c_shots), ("zip_contents", c_zip), ("zip_runs", c_zip_runs)]


def score(root, variant: str = "a", only=None) -> dict:
    from playwright.sync_api import sync_playwright
    V.clear()
    V.update(spec.V[variant])
    V["variant"] = variant
    root = Path(root)
    checks = [c for c in CHECKS if only is None or c[0] in only]
    res = {"gate": (root / "game" / "index.html").is_file(), "passed": [], "failed": {}, "score": 0.0, "total": len(checks)}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        e = None
        try:
            e = Env(root, browser)
            for name, fn in checks:
                try:
                    fn(e)
                    res["passed"].append(name)
                except Exception as x:  # noqa: BLE001 - an assertion, a JS error, a missing file, a timeout: this check fails
                    res["failed"][name] = (str(x).splitlines() or [type(x).__name__])[0][:200]
                for ctx in list(browser.contexts):
                    ctx.close()               # (each check's pages go; the browser stays)
        finally:
            if e:
                e.close()
            browser.close()
    res["score"] = round(len(res["passed"]) / len(checks), 4)
    return res


if __name__ == "__main__":
    print(json.dumps(score(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "a"), indent=1))

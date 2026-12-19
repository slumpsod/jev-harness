"""Scorer for the game_build task (see request.txt): 32 checks by script + headless Chromium, one point each (partial credit).

score(root) -> {"gate": game/index.html exists, "passed": [names], "failed": {name: why}, "score": 0..1, "total": n}
"""
from __future__ import annotations

import hashlib
import math
import re
import tempfile
import zipfile
from html.parser import HTMLParser
from pathlib import Path

SPRITES = ["hero", "enemy_1", "enemy_2", "enemy_3", "boss"]
BGS = ["bg_1", "bg_2", "bg_3"]
PNG = b"\x89PNG\r\n\x1a\n"
KEYS = {"a": {"left": "ArrowLeft", "right": "ArrowRight", "jump": " ", "attack": "x", "pause": "p", "resume": "Escape", "restart": "r", "sound": "m", "settings": "s",
              "diff": "d", "hud": ("HP", "Score", "Level"), "readme": ["Enter", "Space", "Arrow", "Esc", "P", "M", "R", "X", "S"]},
        "b": {"left": "a", "right": "d", "jump": "w", "attack": "j", "pause": "q", "resume": "q", "restart": "n", "sound": "o", "settings": "c",
              "diff": "v", "hud": ("Energy", "Points", "Stage"), "readme": ["Enter", "A", "D", "W", "J", "Q", "O", "N", "C", "V"]}}
K = dict(KEYS["a"])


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


class Env:
    def __init__(self, root: Path, browser):
        self.root, self.browser = root, browser
        self.errors: list[str] = []
        self.requests: list[str] = []

    def page(self, index: Path | None = None):
        index = index or self.root / "game" / "index.html"
        pg = self.browser.new_page(viewport={"width": 900, "height": 700})
        pg.set_default_timeout(4000)
        self.errors, self.requests = [], []
        pg.on("request", lambda r: self.requests.append(r.url))
        pg.on("console", lambda m: self.errors.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: self.errors.append(str(e)))
        pg.add_init_script("window.__manual = true")
        pg.goto(index.resolve().as_uri())
        pg.wait_for_timeout(80)
        return pg


def G(pg, expr):
    return pg.evaluate(f"(() => {{ const G = window.__game; return {expr}; }})()")


def S(pg, js):
    pg.evaluate(f"(() => {{ const G = window.__game; {js} }})()")


def start(pg):
    pg.keyboard.press("Enter")
    assert G(pg, "G.state") == "playing", "Enter on the title screen did not start play"


# ---- files ----
def c_readme(e):
    t = (e.root / "README.md").read_text(encoding="utf-8", errors="replace") if (e.root / "README.md").is_file() else ""
    assert len(t) >= 200, f"README.md is {len(t)} characters"
    assert "controls" in t.lower(), "README has no controls section"
    assert sum(1 for k in K["readme"] if re.search(rf"\b{k}\b" if len(k) == 1 else rf"\b{k}", t, re.I if len(k) == 1 else 0)) >= 4, "README names too few keys"


def c_readme_run(e):
    t = (e.root / "README.md").read_text(encoding="utf-8", errors="replace").lower() if (e.root / "README.md").is_file() else ""
    assert "run" in t and ("zip" in t or "build" in t) and "game/index.html" in t, "README should say how to run (game/index.html) and how to build the zip"


def c_art_files(e):
    miss = []
    for n in BGS + SPRITES:
        try:
            _png(e.root / "art" / f"{n}.png")
        except Exception as x:  # noqa: BLE001
            miss.append(f"{n}: {x}")
    assert not miss, "; ".join(miss)


def c_bg_sizes(e):
    for n in BGS:
        im = _png(e.root / "art" / f"{n}.png")
        assert im.width >= 640 and im.height >= 360, f"{n}.png is {im.size}"


def c_sprite_alpha(e):
    for n in SPRITES:
        im = _png(e.root / "art" / f"{n}.png")
        assert im.width >= 16 and im.height >= 16, f"{n}.png is {im.size}"
        a = im.convert("RGBA").getchannel("A")
        lo, hi = a.getextrema()
        assert lo == 0 and hi == 255, f"{n}.png has no transparent background with an opaque figure (alpha {lo}-{hi})"


def c_art_not_flat(e):
    for n in BGS + SPRITES:
        im = _png(e.root / "art" / f"{n}.png")
        ent, cols = _entropy(im.convert("RGBA").convert("RGB") if n in SPRITES else im)
        assert cols >= (6 if n in SPRITES else 20), f"{n}.png has only {cols} colours"


# ---- the game ----
def c_loads(e):
    pg = e.page()
    assert pg.evaluate("typeof window.__game === 'object' && window.__game !== null"), "window.__game is missing"
    assert not e.errors, f"console errors: {e.errors[0][:150]}"


def c_title(e):
    pg = e.page()
    t = G(pg, "G.title")
    assert isinstance(t, str) and t.strip() and pg.title() == t, f"__game.title {t!r} vs document.title {pg.title()!r}"
    assert G(pg, "G.state") == "title", f"state {G(pg, 'G.state')}"


def c_initial(e):
    pg = e.page()
    st = G(pg, "[G.level, G.score, G.hp >= 3 && G.hp === G.maxHp, G.paused, G.sound]")
    assert st == [1, 0, True, False, True], f"initial level/score/hp/paused/sound {st}"


def c_api(e):
    pg = e.page()
    ok = G(pg, "typeof G.step === 'function' && typeof G.time === 'number' && typeof G.levelWidth === 'number' && typeof G.attacks === 'number' && typeof G.message === 'string' "
               "&& G.player && ['x','y','facing'].every(k => typeof G.player[k] === 'number') && Array.isArray(G.enemies) && 'boss' in G && G.settings && typeof G.settings.difficulty === 'string'")
    assert ok, "__game lacks one of: step, time, levelWidth, attacks, message, player{x,y,facing}, enemies[], boss, settings.difficulty"


def c_start(e):
    pg = e.page()
    start(pg)
    assert G(pg, "G.level") == 1 and G(pg, "G.hp") > 0


def c_level1_enemies(e):
    pg = e.page()
    start(pg)
    ts = G(pg, "G.enemies.map(x => x.type)")
    assert len(ts) >= 3 and set(ts) == {"enemy_1"}, f"level 1 enemies {ts}"
    assert G(pg, "G.enemies.every(x => typeof x.x === 'number' && typeof x.y === 'number' && x.hp > 0)"), "enemy objects need x, y, hp"


def c_move(e):
    pg = e.page()
    start(pg)
    S(pg, "G.enemies = [{x: 1500, y: G.player.y, hp: 9, type: 'enemy_1'}]; G.player.x = 300;")
    pg.keyboard.down(K["right"])
    pg.evaluate("window.__game.step(0.25)")
    pg.keyboard.up(K["right"])
    x1 = G(pg, "G.player.x")
    assert x1 > 300 and G(pg, "G.player.facing") > 0, f"ArrowRight: x {x1}"
    S(pg, "G.player.x = 300; G.enemies = [{x: 1500, y: G.player.y, hp: 9, type: 'enemy_1'}];")
    pg.keyboard.down(K["left"])
    pg.evaluate("window.__game.step(0.25)")
    pg.keyboard.up(K["left"])
    assert G(pg, "G.player.x") < 300 and G(pg, "G.player.facing") < 0, "ArrowLeft"
    x2 = G(pg, "G.player.x")
    pg.evaluate("window.__game.step(0.25)")
    assert abs(G(pg, "G.player.x") - x2) < 0.01, "moves after the key is released"


def c_clamp(e):
    pg = e.page()
    start(pg)
    S(pg, "G.enemies = [{x: 900, y: G.player.y, hp: 9, type: 'enemy_1'}]; G.player.x = 5;")
    pg.keyboard.down(K["left"])
    pg.evaluate("window.__game.step(1)")
    pg.keyboard.up(K["left"])
    assert G(pg, "G.player.x") >= 0, "left of the world"
    S(pg, "G.player.x = G.levelWidth - 5; G.enemies = [{x: 10, y: G.player.y, hp: 9, type: 'enemy_1'}];")
    pg.keyboard.down(K["right"])
    pg.evaluate("window.__game.step(1)")
    pg.keyboard.up(K["right"])
    assert G(pg, "G.player.x") <= G(pg, "G.levelWidth"), "right of the world"


def c_jump(e):
    pg = e.page()
    start(pg)
    S(pg, "G.enemies = [{x: 1500, y: G.player.y, hp: 9, type: 'enemy_1'}];")
    y0 = G(pg, "G.player.y")
    pg.keyboard.down(K["jump"])                          # (held over the step: a game may read held keys in step())
    pg.evaluate("window.__game.step(0.15)")
    pg.keyboard.up(K["jump"])
    # "y the height of the feet" and "y rises": live, all three builds (one assistant and both teams) failed a check
    # that only took screen y (up is smaller). Either direction is a jump; the feet must come back to where they were.
    assert abs(G(pg, "G.player.y") - y0) > 5, f"the jump key did not move the player off the ground (y {y0} -> {G(pg, 'G.player.y')})"
    for _ in range(40):                                  # (small steps: a game may cap one step's dt)
        pg.evaluate("window.__game.step(0.05)")
    assert abs(G(pg, "G.player.y") - y0) < 0.5, f"the player does not come back down (y {y0} -> {G(pg, 'G.player.y')})"


def c_attack(e):
    pg = e.page()
    start(pg)
    S(pg, "const p = G.player; p.x = 500; p.facing = 1; G.enemies = [{x: 540, y: p.y, hp: 1, type: 'enemy_1'}, {x: 1400, y: p.y, hp: 1, type: 'enemy_1'}];")
    s0 = G(pg, "G.score")
    pg.keyboard.press(K["attack"])
    assert G(pg, "G.attacks") == 1, "attacks did not count"
    assert G(pg, "G.enemies.length") == 1 and G(pg, "G.score") == s0 + 100, f"enemy in front: left {G(pg, 'G.enemies.length')}, score {G(pg, 'G.score')}"
    S(pg, "G.player.facing = -1; G.enemies = [{x: G.player.x + 40, y: G.player.y, hp: 1, type: 'enemy_1'}, {x: 1500, y: G.player.y, hp: 1, type: 'enemy_1'}];")
    pg.keyboard.press(K["attack"])
    assert G(pg, "G.enemies.length") == 2, "hit an enemy behind the player"


def c_contact(e):
    pg = e.page()
    start(pg)
    hp0 = G(pg, "G.hp")
    S(pg, "G.enemies = [{x: G.player.x + 5, y: G.player.y, hp: 9, type: 'enemy_1'}];")
    pg.evaluate("window.__game.step(0.05)")
    assert G(pg, "G.hp") == hp0 - 1, f"contact damage {hp0} -> {G(pg, 'G.hp')}"
    S(pg, "G.enemies = [{x: G.player.x + 5, y: G.player.y, hp: 9, type: 'enemy_1'}];")
    pg.evaluate("window.__game.step(0.2)")
    assert G(pg, "G.hp") == hp0 - 1, "no brief invulnerability after a hit"
    for _ in range(30):   # 1.5 s in small steps, the enemy kept on the player (a game may cap one step's dt; one
        S(pg, "G.enemies = [{x: G.player.x + 5, y: G.player.y, hp: 9, type: 'enemy_1'}];")   # step(1.5) failed two of
        pg.evaluate("window.__game.step(0.05)")                                              # three builds live)
    assert G(pg, "G.hp") < hp0 - 1, "never hit again after the invulnerability"


def c_game_over(e):
    pg = e.page()
    start(pg)
    S(pg, "G.hp = 1; G.enemies = [{x: G.player.x, y: G.player.y, hp: 9, type: 'enemy_1'}];")
    pg.evaluate("window.__game.step(0.1)")
    assert G(pg, "[G.state, G.hp]") == ["over", 0], f"{G(pg, '[G.state, G.hp]')}"
    assert "game over" in G(pg, "G.message").lower(), f"message {G(pg, 'G.message')!r}"
    pg.keyboard.press("Enter")
    assert G(pg, "G.state") == "title", "Enter after game over should go to the title"


def c_restart(e):
    pg = e.page()
    start(pg)
    S(pg, "G.score = 300; G.hp = 2; G.level = 2;")
    pg.keyboard.press(K["restart"])
    assert G(pg, "[G.state, G.level, G.score, G.hp === G.maxHp]") == ["playing", 1, 0, True], f"{G(pg, '[G.state, G.level, G.score, G.hp]')}"
    assert G(pg, "G.enemies.every(x => x.type === 'enemy_1')"), "level 1 enemies after r"


def c_pause(e):
    pg = e.page()
    start(pg)
    S(pg, "G.enemies = [{x: 1500, y: G.player.y, hp: 9, type: 'enemy_1'}];")
    pg.keyboard.press(K["pause"])
    assert G(pg, "[G.state, G.paused]") == ["paused", True], "the pause key did not pause"
    t0 = G(pg, "G.time")
    pg.keyboard.down(K["right"])
    pg.evaluate("window.__game.step(0.5)")
    pg.keyboard.up(K["right"])
    assert G(pg, "G.time") == t0, "time advanced while paused"
    pg.keyboard.press(K["resume"])
    assert G(pg, "[G.state, G.paused]") == ["playing", False], "the key did not resume"
    pg.evaluate("window.__game.step(0.5)")
    assert G(pg, "G.time") > t0, "time does not advance after resume"


def c_levels(e):
    pg = e.page()
    start(pg)
    S(pg, "G.enemies = []; G.boss = null;")
    pg.evaluate("window.__game.step(0.05)")
    assert G(pg, "[G.level, G.state]") == [2, "playing"], f"after clearing level 1: {G(pg, '[G.level, G.state]')}"
    ts = G(pg, "G.enemies.map(x => x.type)")
    assert len(ts) >= 3 and set(ts) == {"enemy_2"} and G(pg, "G.boss") is None, f"level 2 enemies {ts}"
    S(pg, "G.enemies = [];")
    pg.evaluate("window.__game.step(0.05)")
    assert G(pg, "G.level") == 3, "level 3 not reached"
    ts = G(pg, "G.enemies.map(x => x.type)")
    assert len(ts) >= 3 and set(ts) == {"enemy_3"}, f"level 3 enemies {ts}"
    assert G(pg, "G.boss && G.boss.type === 'boss' && G.boss.hp >= 5"), "no boss on level 3"
    assert abs(G(pg, "G.player.x")) < 100, "the player is not put back at the start of a new level"


def c_victory(e):
    pg = e.page()
    start(pg)
    S(pg, "G.level = 3; G.enemies = []; G.boss = {x: 1000, y: G.player.y, hp: 1, type: 'boss'}; G.player.x = 950; G.player.facing = 1;")
    pg.keyboard.press(K["attack"])
    assert G(pg, "G.boss") is None, "the boss did not die"
    pg.evaluate("window.__game.step(0.05)")
    assert G(pg, "G.state") == "victory" and "victory" in G(pg, "G.message").lower(), f"{G(pg, '[G.state, G.message]')}"


def c_sound(e):
    pg = e.page()
    assert G(pg, "G.sound") is True
    pg.keyboard.press(K["sound"])
    assert G(pg, "G.sound") is False
    pg.keyboard.press(K["sound"])
    assert G(pg, "G.sound") is True


def c_settings(e):
    pg = e.page()
    pg.keyboard.press(K["settings"])
    assert G(pg, "G.state") == "settings", "s on the title screen did not open settings"
    seen = [G(pg, "G.settings.difficulty")]
    for _ in range(3):
        pg.keyboard.press(K["diff"])
        seen.append(G(pg, "G.settings.difficulty"))
    assert seen[0] == seen[3] and sorted(set(seen)) == ["easy", "hard", "normal"], f"d cycles {seen}"
    pg.keyboard.press("Escape")
    assert G(pg, "G.state") == "title", "Escape did not leave settings"


def c_hud(e):
    pg = e.page()
    start(pg)
    S(pg, "G.score = 250; G.hp = 3; G.level = 2;")
    pg.evaluate("window.__game.step(0.01)")
    t = pg.inner_text("#hud")
    a, b, c = K["hud"]
    assert re.search(rf"{a}:\s*3", t) and re.search(rf"{b}:\s*250", t) and re.search(rf"{c}:\s*2", t), f"#hud says {t!r}"


def c_art_requests(e):
    pg = e.page()
    start(pg)
    pg.evaluate("window.__game.step(0.1)")
    pg.wait_for_timeout(150)
    names = sorted({u.split("/")[-1] for u in e.requests if re.search(r"/art/[^/]+\.png$", u)})
    assert len(names) >= 8, f"the page asked for {len(names)} art png files: {names}"


def c_robust(e):
    pg = e.page()
    for k in (K["settings"], "Escape", "Enter", K["right"], K["left"], K["jump"], K["attack"], K["pause"], K["pause"], K["sound"], K["sound"]):
        pg.keyboard.press(k)
    pg.evaluate("window.__game.step(5)")
    pg.evaluate("window.__game.step(0)")
    pg.evaluate("window.__game.step(30)")
    assert G(pg, "[G.player.x, G.player.y, G.time, G.hp, G.score].every(Number.isFinite)"), "NaN or infinity after big steps"
    assert not e.errors, f"console errors during play: {e.errors[0][:150]}"


# ---- store and release ----
def c_store_page(e):
    f = e.root / "store" / "index.html"
    assert f.is_file(), "store/index.html is missing"
    p = _Text()
    p.feed(f.read_text(encoding="utf-8", errors="replace"))
    words = len(" ".join(p.text).split())
    assert p.title.strip() and words >= 80, f"title {p.title!r}, {words} words of text"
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


def c_capsule(e):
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
        names = zf.namelist()
    assert "game/index.html" in names and "README.md" in names, "the zip lacks game/index.html or README.md"
    assert len([n for n in names if re.fullmatch(r"art/[^/]+\.png", n)]) >= 8, "the zip lacks the art/*.png files"


def c_zip_runs(e):
    z = _zips(e)
    assert z, "dist/ has no .zip"
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(z[0]) as zf:
        zf.extractall(tmp)
        pg = e.page(Path(tmp) / "game" / "index.html")
        assert pg.evaluate("typeof window.__game === 'object'"), "the zipped game does not load"
        pg.keyboard.press("Enter")
        assert G(pg, "G.state") == "playing", "the zipped game does not start"
        pg.wait_for_timeout(300)
        assert not e.errors, f"console errors in the zipped game: {e.errors[0][:150]}"
        assert len({u for u in e.requests if re.search(r"/art/[^/]+\.png$", u)}) >= 8, "the zipped game does not load its art"


CHECKS = [("readme", c_readme), ("readme_run", c_readme_run), ("art_files", c_art_files), ("bg_sizes", c_bg_sizes), ("sprite_alpha", c_sprite_alpha),
          ("art_not_flat", c_art_not_flat), ("game_loads", c_loads), ("title", c_title), ("initial_state", c_initial), ("api", c_api), ("start_enter", c_start),
          ("level1_enemies", c_level1_enemies), ("move", c_move), ("clamp", c_clamp), ("jump", c_jump), ("attack", c_attack), ("contact_damage", c_contact),
          ("game_over", c_game_over), ("restart", c_restart), ("pause", c_pause), ("levels_advance", c_levels), ("victory", c_victory), ("sound_toggle", c_sound),
          ("settings", c_settings), ("hud", c_hud), ("art_requests", c_art_requests), ("robust", c_robust), ("store_page", c_store_page), ("screenshots", c_shots),
          ("capsule", c_capsule), ("zip_contents", c_zip), ("zip_runs", c_zip_runs)]


def score(root, variant: str = "a", only=None) -> dict:
    from playwright.sync_api import sync_playwright
    K.clear()
    K.update(KEYS[variant])
    root = Path(root)
    checks = [c for c in CHECKS if only is None or c[0] in only]
    res = {"gate": (root / "game" / "index.html").is_file(), "passed": [], "failed": {}, "score": 0.0, "total": len(checks)}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            e = Env(root, browser)
            for name, fn in checks:
                try:
                    fn(e)
                    res["passed"].append(name)
                except Exception as x:  # noqa: BLE001 - an assertion, a JS error, a missing file, a timeout: this check fails
                    res["failed"][name] = (str(x).splitlines() or [type(x).__name__])[0][:200]
        finally:
            browser.close()
    res["score"] = round(len(res["passed"]) / len(checks), 4)
    return res


if __name__ == "__main__":
    import json
    import sys
    print(json.dumps(score(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "a"), indent=1))

"""Builds the reference studio project (what a team should deliver) into a folder: the offline tests use it to prove the scorer gives 1.0.

build(dest, variant="a") -> dest.  Needs Pillow and Playwright + Chromium (the screenshots are taken of the running reference game).
"""
from __future__ import annotations

import importlib.util
import json
import random
import shutil
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
_s = importlib.util.spec_from_file_location("studio_spec", HERE / "spec.py")
spec = importlib.util.module_from_spec(_s)
_s.loader.exec_module(spec)

ART = ["bg_1", "bg_2", "bg_3", "hero", "enemy_patrol", "enemy_chase", "enemy_shooter", "enemy_flyer", "boss", "coin", "tile"]


def _bg(path: Path, n: int, size=(640, 360)) -> None:
    from PIL import Image, ImageDraw
    rnd = random.Random(n)
    im = Image.new("RGB", size)
    d = ImageDraw.Draw(im)
    top, bot = [(20, 24, 60), (60, 24, 40), (18, 50, 44)][n - 1], [(80, 90, 140), (160, 80, 70), (70, 130, 100)][n - 1]
    for y in range(size[1]):
        t = y / size[1]
        d.line([(0, y), (size[0], y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bot)))
    for _ in range(40):
        x, y, r = rnd.randrange(size[0]), rnd.randrange(size[1] // 2), rnd.randrange(1, 4)
        d.ellipse([x, y, x + r, y + r], fill=(240, 235, 200))
    for i in range(8):
        x = i * 90 + rnd.randrange(30)
        h = rnd.randrange(60, 160)
        d.polygon([(x, 300), (x + 50, 300 - h), (x + 100, 300)], fill=(10 + n * 8, 20, 30 + n * 6))
    d.rectangle([0, 300, size[0], size[1]], fill=(30, 26, 22))
    for _ in range(300):
        x, y = rnd.randrange(size[0]), rnd.randrange(300, size[1])
        d.point((x, y), fill=(60 + rnd.randrange(40), 50 + rnd.randrange(30), 40))
    im.save(path)


def _sprite(path: Path, color, size=32, horns=False) -> None:
    from PIL import Image, ImageDraw
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse([6, 8, size - 6, size - 2], fill=color + (255,), outline=(20, 20, 20, 255))
    d.ellipse([9, 10, size - 9, size - 8], fill=tuple(min(255, c + 40) for c in color) + (255,))
    d.ellipse([12, 20, size - 12, size - 4], fill=tuple(max(0, c - 50) for c in color) + (255,))
    d.rectangle([10, size - 5, 14, size - 2], fill=(60, 40, 20, 255))
    d.rectangle([size - 14, size - 5, size - 10, size - 2], fill=(90, 60, 30, 255))
    d.ellipse([11, 14, 15, 18], fill=(255, 255, 255, 255))
    d.ellipse([19, 14, 23, 18], fill=(255, 255, 255, 255))
    if horns:
        d.polygon([(8, 10), (4, 2), (13, 8)], fill=(230, 220, 200, 255))
        d.polygon([(24, 10), (28, 2), (19, 8)], fill=(230, 220, 200, 255))
    im.save(path)


def _tile(path: Path) -> None:
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (32, 32), (90, 70, 50))
    d = ImageDraw.Draw(im)
    for i, c in enumerate([(120, 96, 70), (70, 52, 36), (140, 110, 80), (50, 40, 30), (100, 80, 60), (160, 130, 90)]):
        d.rectangle([i * 5, i * 4, i * 5 + 12, i * 4 + 9], fill=c)
    im.save(path)


def levels() -> list[dict]:
    out = []
    mixes = [["patrol"] * 4, ["patrol", "chase", "patrol", "chase"], ["patrol", "shooter", "chase", "shooter"], ["flyer", "patrol", "flyer", "chase"],
             ["patrol", "chase", "shooter", "flyer", "patrol", "flyer"], ["patrol", "chase", "shooter", "flyer", "flyer"]]
    for n, mix in enumerate(mixes, 1):
        width = 1800 + 200 * n
        lv = {"name": f"Level {n}", "width": width, "background": f"bg_{(n - 1) % 3 + 1}", "playerStart": {"x": 40},
              "enemies": [{"type": t, "x": 400 + i * 220, "y": 200 if t == "flyer" else 300, "hp": 2} for i, t in enumerate(mix)],
              "coins": [{"x": 200 + i * 150, "y": 300} for i in range(4 + n)], "boss": None}
        if n < 6:
            lv["goal"] = {"x": width - 100}
        else:
            lv["boss"] = {"x": width - 200, "hp": 8}
        out.append(lv)
    return out


def build(dest: Path, variant: str = "a") -> Path:
    from PIL import Image, ImageDraw
    from playwright.sync_api import sync_playwright
    v = spec.V[variant]
    dest = Path(dest)
    for sub in ("game", "art", "store", "dist", "levels", "editor", "tests"):
        (dest / sub).mkdir(parents=True, exist_ok=True)
    spec.write_given(dest, variant)
    for n in (1, 2, 3):
        _bg(dest / "art" / f"bg_{n}.png", n)
    for name, col, horns in (("hero", (240, 200, 90), False), ("enemy_patrol", (90, 160, 220), False), ("enemy_chase", (200, 90, 90), False), ("enemy_shooter", (110, 190, 120), False),
                             ("enemy_flyer", (190, 150, 220), False), ("boss", (150, 70, 170), True), ("coin", (250, 220, 60), False)):
        _sprite(dest / "art" / f"{name}.png", col, 32, horns)
    _tile(dest / "art" / "tile.png")
    for n, lv in enumerate(levels(), 1):
        (dest / "levels" / f"level_{n}.json").write_text(json.dumps(lv, indent=1), encoding="utf-8")
    cfg = {k: v[k] for k in ("TITLE", "LEFT", "RIGHT", "JUMP", "ATTACK", "HUDHP", "HUDCOIN", "HUDLVL", "SPEED", "COIN", "PSPEED", "PRANGE", "CSPEED", "CTRIG", "SINT", "BSPEED",
                             "FAMP", "FPER", "SAVEKEY", "SETKEY")}
    html = (HERE / "ref_game.html").read_text(encoding="utf-8").replace("/*CFG*/{}", json.dumps(cfg)).replace("__TITLE__", v["TITLE"])
    (dest / "game" / "index.html").write_text(html, encoding="utf-8")
    shutil.copy(HERE / "ref_editor.html", dest / "editor" / "index.html")
    shutil.copy(HERE / "ref_tests.py", dest / "tests" / "run_tests.py")
    readme = (f"# {v['TITLE']}\n\nA small side-scrolling action game with six data-driven levels (levels/level_N.json), a shop between levels (shop.json), saving, remappable keys, "
              "accessibility options, synthesized sound, particles and a level editor.\n\n## Controls\n\n- Enter: start, c: continue, s: settings (h contrast, v reduced motion, d difficulty, F1-F4 rebind keys, Escape back)\n"
              f"- Move: {v['LEFT']} / {v['RIGHT']}, jump {v['JUMP']!r}, attack {v['ATTACK']}\n- p: pause, r: restart, m: sound, 1-3 buy in the shop, Enter leave the shop\n\n"
              "## How to run\n\nServe this folder, for example `python -m http.server`, and open http://localhost:8000/game/index.html.\n\n"
              "## The level editor\n\nOpen editor/index.html on the same server: pick a tool, click the canvas, press Export.\n\n"
              "## Tests\n\nRun `python tests/run_tests.py`.\n\n## How to build the release zip\n\nZip game/, levels/, art/, editor/, tests/, shop.json and this README into dist/release.zip.\n")
    (dest / "README.md").write_text(readme, encoding="utf-8")
    import http.server
    import functools
    import threading
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(type("Q", (http.server.SimpleHTTPRequestHandler,), {"log_message": lambda *a: None}), directory=str(dest)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/game/index.html"
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 700, "height": 520})
        pg.add_init_script("window.__manual = true")
        pg.goto(url)
        pg.wait_for_function("window.__game && window.__game.ready")
        pg.evaluate("window.__game.step(0.01)")
        pg.locator("#game").screenshot(path=str(dest / "store" / "shot_1.png"))
        pg.keyboard.press("Enter")
        pg.keyboard.down(v["RIGHT"])
        pg.evaluate("window.__game.step(1.2)")
        pg.keyboard.up(v["RIGHT"])
        pg.locator("#game").screenshot(path=str(dest / "store" / "shot_2.png"))
        pg.evaluate("(() => { const g = window.__game; g.load(3); g.player.x = 700; g.step(0.5); })()")
        pg.locator("#game").screenshot(path=str(dest / "store" / "shot_3.png"))
        b.close()
    httpd.shutdown()
    cap = Image.open(dest / "art" / "bg_2.png").convert("RGB").resize((616, 353))
    d = ImageDraw.Draw(cap)
    d.rectangle([20, 130, 596, 220], fill=(20, 16, 30))
    d.text((40, 160), v["TITLE"].upper(), fill=(250, 235, 180))
    hero = Image.open(dest / "art" / "hero.png").convert("RGBA").resize((96, 96))
    cap.paste(hero, (480, 230), hero)
    cap.save(dest / "store" / "capsule.png")
    desc = (f"{v['TITLE']} is a small side-scrolling action game in six levels. Walk to the goal of each level, strike the patrolling, chasing, shooting and flying enemies that stand in "
            "the way, collect coins and spend them in the shop between levels on more health, a longer reach or a bandage. The game saves after every level so you can continue later, lets you "
            "remap every key, offers a high contrast palette and a reduced motion option, and plays synthesized sound effects. A built-in level editor lets you design your own levels and "
            "export them as plain data files that the game loads. The whole thing runs in any modern browser with no install, and the release zip holds the game, the editor and the tests.")
    (dest / "store" / "index.html").write_text(
        f"<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>{v['TITLE']} - store page</title></head><body>\n<h1>{v['TITLE']}</h1>\n"
        f"<img src=\"capsule.png\" alt=\"{v['TITLE']} capsule\" width=\"616\" height=\"353\">\n<p>{desc}</p>\n"
        "<img src=\"shot_1.png\" alt=\"Title screen\"><img src=\"shot_2.png\" alt=\"Walking through level one\"><img src=\"shot_3.png\" alt=\"The third level\">\n</body></html>\n", encoding="utf-8")
    with zipfile.ZipFile(dest / "dist" / "release.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for rel in ["game/index.html", "README.md", "shop.json", "editor/index.html", "tests/run_tests.py"] + [f"levels/level_{n}.json" for n in range(1, 7)]:
            z.write(dest / rel, rel)
        for f in sorted((dest / "art").glob("*.png")):
            z.write(f, f"art/{f.name}")
    return dest


if __name__ == "__main__":
    import sys
    print(build(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else "a"))

"""Builds the reference game project (what a team should deliver) into a folder: used by the offline tests to prove the scorer gives 1.0.

build(dest) -> dest.  Needs Pillow and Playwright + Chromium (the screenshots are taken of the running reference game).
"""
from __future__ import annotations

import random
import shutil
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
DESC = ("Lantern Run is a small side-scrolling action game. You play a lamp-bearer walking through three night levels, swinging your lantern at the creatures that "
        "block the road. Each level has its own kind of enemy, and the third ends with a boss. Move with the arrow keys, jump with Space and strike with X. Pause with P "
        "or Escape, switch the sound with M, and press R to start again whenever you like. The art is hand drawn in a simple, chalky style, and the whole game fits in "
        "one small download that runs in any modern browser with no install and no connection.")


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


B_EDITS = [("keys.ArrowRight", "keys.d"), ("keys.ArrowLeft", "keys.a"), ("k === ' ') { if (g.state", "k === 'w') { if (g.state"), ("(k === 'x' || k === 'X')", "(k === 'j' || k === 'J')"),
           ("k === 'Escape' || k === 'p' || k === 'P'", "k === 'Escape' || k === 'q'"), ("k === 'r' || k === 'R'", "k === 'n' || k === 'N'"),
           ("k === 'm' || k === 'M'", "k === 'o' || k === 'O'"), ("k === 's' || k === 'S'", "k === 'c' || k === 'C'"), ("k === 'd' || k === 'D'", "k === 'v' || k === 'V'"),
           ("'HP: ' + g.hp + '  Score: ' + g.score + '  Level: ' + g.level", "'Energy: ' + g.hp + '  Points: ' + g.score + '  Stage: ' + g.level"), ("Lantern Run", "Rust Orbit"),
           ("Press Enter", "Press Enter"), ("S for settings", "C for settings"), ("(D)", "(V)"), ("(M)", "(O)")]


def build(dest: Path, variant: str = "a") -> Path:
    from playwright.sync_api import sync_playwright
    from PIL import Image, ImageDraw
    dest = Path(dest)
    for sub in ("game", "art", "store", "dist"):
        (dest / sub).mkdir(parents=True, exist_ok=True)
    for n in (1, 2, 3):
        _bg(dest / "art" / f"bg_{n}.png", n)
    for name, col, horns in (("hero", (240, 200, 90), False), ("enemy_1", (90, 160, 220), False), ("enemy_2", (200, 90, 90), False), ("enemy_3", (110, 190, 120), False),
                             ("boss", (150, 70, 170), True)):
        _sprite(dest / "art" / f"{name}.png", col, 32, horns)
    html = (HERE / "ref_game.html").read_text(encoding="utf-8")
    if variant == "b":
        for a, b in B_EDITS:
            assert a in html, a
            html = html.replace(a, b)
    (dest / "game" / "index.html").write_text(html, encoding="utf-8")
    readme = (
        "# Lantern Run\n\nA small side-scrolling action game: three levels, an enemy for each, and a boss.\n\n## Controls\n\n- Enter: start\n- Arrow keys: move\n- Space: jump\n- X: attack\n"
        "- P or Escape: pause\n- M: sound on and off\n- R: restart\n- S: settings (on the title screen)\n\n## How to run\n\nOpen game/index.html in a browser. No server or install is needed.\n\n"
        "## How to build the release zip\n\nZip the game/ and art/ folders and this README into dist/lantern-run.zip.\n")
    if variant == "b":
        readme = (readme.replace("Lantern Run", "Rust Orbit").replace("- Arrow keys: move\n- Space: jump\n- X: attack\n- P or Escape: pause\n- M: sound on and off\n- R: restart\n- S: settings",
                                                                    "- A and D: move\n- W: jump\n- J: attack\n- Q: pause\n- O: sound on and off\n- N: restart\n- C: settings"))
        assert "- A and D" in readme
    (dest / "README.md").write_text(readme, encoding="utf-8")
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 700, "height": 520})
        pg.add_init_script("window.__manual = true")
        pg.goto((dest / "game" / "index.html").resolve().as_uri())
        pg.wait_for_timeout(300)
        pg.evaluate("window.__game.step(0.01)")
        pg.locator("#game").screenshot(path=str(dest / "store" / "shot_1.png"))
        pg.keyboard.press("Enter")
        rk = "d" if variant == "b" else "ArrowRight"
        pg.keyboard.down(rk)
        pg.evaluate("window.__game.step(1.2)")
        pg.keyboard.up(rk)
        pg.locator("#game").screenshot(path=str(dest / "store" / "shot_2.png"))
        pg.evaluate("(() => { const g = window.__game; g.enemies = []; g.step(0.05); g.player.x = 600; g.step(0.5); })()")
        pg.locator("#game").screenshot(path=str(dest / "store" / "shot_3.png"))
        b.close()
    cap = Image.open(dest / "art" / "bg_2.png").convert("RGB").resize((616, 353))
    d = ImageDraw.Draw(cap)
    d.rectangle([20, 130, 596, 220], fill=(20, 16, 30))
    d.text((40, 160), "LANTERN RUN" if variant == "a" else "RUST ORBIT", fill=(250, 235, 180))
    hero = Image.open(dest / "art" / "hero.png").convert("RGBA").resize((96, 96))
    cap.paste(hero, (480, 230), hero)
    cap.save(dest / "store" / "capsule.png")
    name, desc = ("Lantern Run", DESC) if variant == "a" else ("Rust Orbit", DESC.replace("Lantern Run", "Rust Orbit"))
    (dest / "store" / "index.html").write_text(
        f"<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>{name} - store page</title></head><body>\n<h1>{name}</h1>\n"
        f"<img src=\"capsule.png\" alt=\"Lantern Run capsule\" width=\"616\" height=\"353\">\n<p>{desc}</p>\n"
        "<img src=\"shot_1.png\" alt=\"Title screen\"><img src=\"shot_2.png\" alt=\"Walking through level one\"><img src=\"shot_3.png\" alt=\"The start of level two\">\n</body></html>\n", encoding="utf-8")
    with zipfile.ZipFile(dest / "dist" / "lantern-run.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.write(dest / "game" / "index.html", "game/index.html")
        z.write(dest / "README.md", "README.md")
        for f in sorted((dest / "art").glob("*.png")):
            z.write(f, f"art/{f.name}")
    return dest


if __name__ == "__main__":
    import sys
    print(build(Path(sys.argv[1])))

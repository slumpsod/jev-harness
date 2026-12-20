#!/usr/bin/env python3
"""Forge top-down release tool: store page, screenshots, capsule and a zip that is checked to run from a temp folder.

    python kits/topdown/tools/release.py kits/topdown/examples/tinycrypt [--out DIR] [--version 1.0.0]
                                        [--shots "0:3,1:3,boss:2"] [--only shots|zip]

GAME_DIR is the folder that holds game/index.html. Output goes to OUT/ (default GAME_DIR/release):
    store/shot_1.png ...   960x540 captures of the RUNNING game at chosen moments, taken through the window.__game hooks
    store/capsule.png      exactly 616x353 key art, cropped from the game's own title screen
    store/index.html       a store page (title, tagline, capsule, screenshots, controls, floor list)
    dist/NAME-VERSION.zip  game/ with the kit bundled inside it (so it runs from anywhere), plus README.txt
and then the zip is unpacked into a fresh temp folder and loaded from file:// : it must reach the title, start a run and
play a moment with zero errors.

--shots is a comma list of  WHEN:SECONDS.  WHEN is a floor number (0 = first) or "boss". The tool loads that floor (or the boss
room), then plays for SECONDS with the real mouse and keys (walks toward the nearest enemy, aims the mouse at it, holds the
left button; god mode on, for the picture only), then captures. Default: first floor, a middle floor, the boss.

Needs: playwright + chromium, and Pillow.
"""
from __future__ import annotations

import argparse
import html
import re
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent / "kit"
CAP_W, CAP_H = 616, 353
LAUNCH = ["--mute-audio", "--autoplay-policy=no-user-gesture-required"]


def log(m: str):
    print("[release] " + m, flush=True)


def die(m: str):
    print("[release] FAILED: " + m, file=sys.stderr, flush=True)
    sys.exit(1)


def boot(browser, index: Path, errors: list):
    page = browser.new_page(viewport={"width": 984, "height": 588})
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(index.resolve().as_uri())
    try:
        page.wait_for_function("window.__gameReady === true", timeout=15000)
    except Exception:
        die("the game did not boot (bootError=%s)" % page.evaluate("window.__bootError || null"))
    return page


def shot(page, path: Path):
    from PIL import Image
    page.locator("#game").screenshot(path=str(path))
    with Image.open(path) as im:
        if im.size != (960, 540):
            im.resize((960, 540)).save(path)
    log("  wrote %s" % path)


def moment(page, when: str, seconds: float, path: Path):
    """Go to a floor (or the boss room) and play for a few seconds with the real mouse and keys, then capture."""
    import math
    page.evaluate("window.__game.cheats.god(true)")
    if when == "boss":
        page.evaluate("window.__game.test.toBoss()")
    else:
        page.evaluate("window.__game.test.goto(%d)" % int(when))
    page.wait_for_timeout(300)
    page.evaluate("Forge.Game.cardText = null")           # no floor banner over the picture
    box = page.locator("#game").bounding_box()
    scr = lambda x, y: (box["x"] + x * box["width"] / 960, box["y"] + y * box["height"] / 540)   # noqa: E731
    end = time.time() + seconds + 1.2                      # the first second is the enemies spawning in
    held: set = set()
    page.mouse.move(*scr(480, 270))
    page.mouse.down()
    while time.time() < end:
        s = page.evaluate("() => { const g = window.__game; return { p: g.player, e: g.enemies, b: g.boss }; }")
        targets = list(s["e"]) + ([s["b"]] if s["b"] and not s["b"]["dead"] else [])
        want: set = set()
        if targets:
            p = s["p"]
            t = min(targets, key=lambda o: math.hypot(o["x"] - p["x"], o["y"] - p["y"]))
            page.mouse.move(*scr(t["x"], t["y"]))
            if math.hypot(t["x"] - p["x"], t["y"] - p["y"]) > 200:
                want = {k for k, c in (("KeyD", t["x"] > p["x"] + 30), ("KeyA", t["x"] < p["x"] - 30), ("KeyS", t["y"] > p["y"] + 30), ("KeyW", t["y"] < p["y"] - 30)) if c}
        for k in held - want:
            page.keyboard.up(k)
        for k in want - held:
            page.keyboard.down(k)
        held = want
        page.wait_for_timeout(70)
    for k in held:
        page.keyboard.up(k)
    page.mouse.up()
    page.wait_for_timeout(120)
    shot(page, path)


def make_shots(browser, index, store: Path, spec: str):
    from PIL import Image  # noqa: F401  (fail early if Pillow is missing)
    errors: list = []
    page = boot(browser, index, errors)
    n_levels = page.evaluate("window.__game.floorCount")
    out = []
    for i, part in enumerate(p for p in spec.split(",") if p.strip()):
        when, _, secs = part.strip().partition(":")
        if when != "boss" and int(when) >= n_levels:
            continue
        path = store / ("shot_%d.png" % (i + 1))
        moment(page, when, float(secs or 3), path)
        out.append((path, when))
    info = page.evaluate("""() => ({ title: window.__game.title, levels: window.__game.levels,
        cfg: { tagline: Forge.content.config.tagline || Forge.content.config.subtitle || '', footer: Forge.content.config.footer || '' },
        keys: Object.fromEntries(Object.keys(Forge.Input.bindings).map(a => [a, Forge.Input.keysLabel(a)])) })""")
    # the capsule: the title screen, fresh save
    page.evaluate("Forge.Save.reset()")
    page.evaluate("window.__game.test.title()")
    page.wait_for_timeout(1500)
    tmp = store / "_title.png"
    shot(page, tmp)
    from PIL import Image
    im = Image.open(tmp).convert("RGB")
    cw = int(round(540 * CAP_W / CAP_H))                    # 942 wide crop keeps the capsule's ratio
    x0 = (960 - cw) // 2
    cap = im.crop((x0, 0, x0 + cw, 540)).resize((CAP_W, CAP_H), Image.LANCZOS)
    cap.save(store / "capsule.png")
    tmp.unlink()
    assert Image.open(store / "capsule.png").size == (CAP_W, CAP_H)
    log("  wrote %s (%dx%d)" % (store / "capsule.png", CAP_W, CAP_H))
    if errors or page.evaluate("window.__game.errors"):
        die("errors while capturing: %s %s" % (errors, page.evaluate("window.__game.errors")))
    page.close()
    return info, out


def store_page(store: Path, info: dict, shots, version: str):
    e = html.escape
    keys = info["keys"]
    rows = "".join("<tr><td>%s</td><td>%s</td></tr>" % (e(a), e(k)) for a, k in
                   (("Move", "%s %s %s %s" % (keys["up"], keys["left"], keys["down"], keys["right"])),
                    ("Aim and shoot", "%s %s %s %s, or the mouse (hold the left button)" % (keys["aimUp"], keys["aimLeft"], keys["aimDown"], keys["aimRight"])),
                    ("Dash", keys["dash"]), ("Pause", keys["pause"])))
    imgs = "".join('<figure><img src="%s" alt="screenshot"><figcaption>%s</figcaption></figure>' %
                   (p.name, "Boss fight" if w == "boss" else e(info["levels"][int(w)])) for p, w in shots)
    lv = "".join("<li>%s</li>" % e(n) for n in info["levels"])
    (store / "index.html").write_text("""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>%(t)s</title>
<style>body{margin:0;background:#0b0f14;color:#cfdbe6;font-family:Verdana,sans-serif;line-height:1.5}
.w{max-width:900px;margin:0 auto;padding:24px}img{max-width:100%%;border-radius:8px}h1{letter-spacing:.12em}
figure{margin:18px 0}figcaption{color:#8a9bab;font-size:14px}td{padding:2px 18px 2px 0}</style></head>
<body><div class="w"><img src="capsule.png" alt="%(t)s"><h1>%(t)s</h1><p>%(tag)s</p>
<p>%(foot)s</p><h2>Floors</h2><ol>%(lv)s</ol><h2>Screenshots</h2>%(imgs)s<h2>Controls</h2><table>%(rows)s</table>
<p>Version %(v)s. Runs in any modern browser: unzip and open game/index.html. No install, no internet.</p></div></body></html>
""" % dict(t=e(info["title"]), tag=e(info["cfg"]["tagline"]), foot=e(info["cfg"]["footer"]), lv=lv, imgs=imgs, rows=rows, v=e(version)),
        encoding="utf-8")
    log("  wrote %s" % (store / "index.html"))


def build_zip(game_dir: Path, dist: Path, name: str, version: str) -> Path:
    """game/ + the kit copied into game/kit, with index.html pointing at it."""
    dist.mkdir(parents=True, exist_ok=True)
    zpath = dist / ("%s-%s.zip" % (name, version))
    src = game_dir / "game"
    index = (src / "index.html").read_text(encoding="utf-8")
    new_index = re.sub(r'(?:\.\./)+kit/', 'kit/', index)
    if new_index == index and "kit/" not in index:
        die("game/index.html does not load the kit")
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(src.rglob("*")):
            if f.is_file() and f.name != "index.html":
                z.write(f, "game/" + f.relative_to(src).as_posix())
        z.writestr("game/index.html", new_index)
        for f in sorted(KIT.iterdir()):
            if f.is_file():
                z.write(f, "game/kit/" + f.name)
        z.writestr("README.txt", "%s %s\n\nUnzip, then open game/index.html in a browser. Keyboard and mouse. Click the window once so it has focus.\n"
                   % (name, version))
    log("  wrote %s (%.0f KB)" % (zpath, zpath.stat().st_size / 1024))
    return zpath


def verify_zip(browser, zpath: Path):
    tmp = Path(tempfile.mkdtemp(prefix="forge_release_"))
    try:
        with zipfile.ZipFile(zpath) as z:
            if "game/index.html" not in z.namelist():
                die("the zip has no game/index.html")
            z.extractall(tmp)
        log("verify: loading %s" % (tmp / "game" / "index.html"))
        errors: list = []
        page = boot(browser, tmp / "game" / "index.html", errors)
        if page.evaluate("window.__game.state") != "title":
            die("the zip's game did not reach the title screen")
        page.evaluate("window.__game.test.goto(0)")
        page.keyboard.down("KeyD")
        page.keyboard.down("ArrowLeft")
        page.wait_for_timeout(1800)
        page.keyboard.up("KeyD")
        page.keyboard.up("ArrowLeft")
        st, errs = page.evaluate("window.__game.state"), page.evaluate("window.__game.errors")
        page.close()
        if errors or errs:
            die("errors when running from the zip: %s %s" % (errors, errs))
        if st != "playing":
            die("the run did not start from the zip (state=%s)" % st)
        log("verify: OK (title reached, a run played, zero errors, from a temp folder)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("game_dir", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--version", default="1.0.0")
    ap.add_argument("--shots", default="0:3,1:3,boss:2")
    ap.add_argument("--only", choices=("shots", "zip"))
    a = ap.parse_args()
    game_dir = a.game_dir.resolve()
    index = game_dir / "game" / "index.html"
    if not index.exists():
        die("%s not found" % index)
    out = (a.out or game_dir / "release").resolve()
    store, dist = out / "store", out / "dist"
    store.mkdir(parents=True, exist_ok=True)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=LAUNCH)
        if a.only != "zip":
            log("screenshots, capsule and store page")
            info, shots = make_shots(browser, index, store, a.shots)
            store_page(store, info, shots, a.version)
        if a.only != "shots":
            log("zip")
            name = re.sub(r"[^a-z0-9]+", "-", game_dir.name.lower()).strip("-")
            verify_zip(browser, build_zip(game_dir, dist, name, a.version))
        browser.close()
    log("done: %s" % out)
    return 0


if __name__ == "__main__":
    sys.exit(main())

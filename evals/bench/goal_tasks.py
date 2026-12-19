"""Tasks for evals/bench/goal_swteim.py: /goal (S.W.T.E.I.M.) against a plain request, on long work with a hidden grade.

Each task is made in a fresh folder and has: the prompt the user sends, the notes a simulated user answers clarifying
questions from (`user_notes`), and a grader. Kinds:

  rulebook   evals/bench/long_tasks.py: 18 policy pages -> policy.py, 80 hidden cases. Everything needed is stated
             (in the pages); the test is keeping track of a long read and a long build.
  app        a command-line expense tracker with its commands given, but some behaviour a user would care about left
             out of the request (case of categories, refusing zero, whether ids are reused, the over-budget wording,
             report order, what `list` shows by default, deleting a missing id). The hidden tests are split: `stated`
             checks what the request says, `askable` what only the user's notes say. A worker learns those by asking
             (any worker can call ask_user; /goal tells it to) or by guessing right.
  short      Roman numerals: a small, fully stated task. The regression check: what /goal costs where it is not needed.
  svg        a picture (target.png, rendered here from an SVG the worker never sees) to redraw as out.svg.
  3d         a picture (target.png, ray-traced here with numpy: spheres, boxes, a ground plane, a sun with hard
             shadows) to rebuild as a real 3D scene, scene.html (WebGL; three.js from a CDN is fine).

Visual tasks are scored by rendering the result in headless Chromium at the target's size and comparing: SSIM on grey
(structure) and the mean colour distance on a 64-px-wide thumbnail (colour, placement), averaged; then rescaled so a
flat image of the target's mean colour scores 0 and the target itself 1 (`score`). A result that embeds the picture
(an <image>, base64, target.png) scores 0. These thresholds are untuned guesses: compare arms, not absolute values.

    python evals/bench/goal_tasks.py --make svg_landscape DIR     # write one task's folder (to look at the target)
"""
from __future__ import annotations

import math
import random
import re
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# ------------------------------------------------------------------------------------------------ rulebook / short
RULEBOOK_NOTES = """The rule pages are the source of truth: you don't know anything about the rules beyond what they say.
Python standard library only. Anything else is the assistant's call."""

ROMAN_PROMPT = """Write {dir}/roman.py with to_roman(n: int) -> str and from_roman(s: str) -> int for 1..3999, in the standard subtractive form (1994 -> 'MCMXCIV', 4 -> 'IV'). Both raise ValueError on anything invalid: a number out of range or not an int, and a malformed numeral such as 'IIII', 'IC', 'VV' or ''. Test it, then call final()."""
ROMAN_NOTES = "Only what the request says. Anything else is the assistant's call. Standard library only."
ROMAN_TESTS = r'''import os, sys
sys.path.insert(0, os.path.dirname(__file__))
import pytest
from roman import to_roman, from_roman

def test_known():
    for n, s in [(1, "I"), (4, "IV"), (9, "IX"), (14, "XIV"), (40, "XL"), (90, "XC"), (400, "CD"), (944, "CMXLIV"),
                 (1994, "MCMXCIV"), (2026, "MMXXVI"), (3999, "MMMCMXCIX")]:
        assert to_roman(n) == s and from_roman(s) == n

def test_round_trip():
    for n in range(1, 4000):
        assert from_roman(to_roman(n)) == n

@pytest.mark.parametrize("n", [0, -1, 4000, 2.5, "12", None])
def test_bad_numbers(n):
    with pytest.raises(ValueError):
        to_roman(n)

@pytest.mark.parametrize("s", ["IIII", "IC", "VV", "", "MMMM", "IIV", "XM", "ABC", "VX", "LL", "DD", "IL"])
def test_bad_numerals(s):
    with pytest.raises(ValueError):
        from_roman(s)
'''

# ----------------------------------------------------------------------------------------------------------- app
APP_PROMPT = """Build me a command-line expense tracker: {dir}/expenses.py (Python, standard library only). Commands:

  python expenses.py add <amount> <category> [--note TEXT] [--date YYYY-MM-DD]   date defaults to today; prints "Added expense <id>"
  python expenses.py list [--month YYYY-MM] [--category NAME]                     one line per expense: its id, date, amount, category and note
  python expenses.py delete <id>
  python expenses.py budget <category> <amount>                                   a monthly budget for a category
  python expenses.py report [--month YYYY-MM]                                     the month's total per category (with the budget where one is set) and the month's total; the month defaults to the current one

Amounts are shown with two decimals. The data lives in a JSON file next to the script, expenses.json, or wherever the EXPENSES_FILE environment variable points. It should be solid: bad input or a broken data file must never crash it with a traceback."""
APP_NOTES = """What you want (only say these if asked about them, in your own words):
- Categories are case-insensitive: "Food" and "food" are the same category, shown in lowercase.
- Zero and negative amounts are mistakes: refuse them with a message and a non-zero exit code, and save nothing.
- Ids start at 1 and are never reused, even after a delete.
- When a category is over its budget, its report line ends with "OVER by <amount>", for example "OVER by 5.00".
- The report lists categories from the largest total to the smallest.
- `list` with no --month shows every expense, from all months.
- Deleting an id that doesn't exist says so ("No expense 99") and exits with a non-zero code.
- Python standard library only. Don't change anything outside the project folder."""
APP_TESTS = r'''import os, re, subprocess, sys, pathlib
HERE = pathlib.Path(__file__).parent
SCRIPT = HERE / "expenses.py"

def run(tmp_path, *args):
    env = {**os.environ, "EXPENSES_FILE": str(tmp_path / "data.json")}
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True, env=env,
                          timeout=30, cwd=str(tmp_path))

def added_id(p):
    m = re.search(r"(\d+)", p.stdout)
    assert m, p.stdout + p.stderr
    return int(m.group(1))

def lines_with(text, word):
    return [l for l in text.splitlines() if word.lower() in l.lower()]

# ---- stated in the request
def test_stated_add_and_list(tmp_path):
    p = run(tmp_path, "add", "12.50", "food", "--note", "lunch", "--date", "2026-10-03")
    assert p.returncode == 0 and "Added expense" in p.stdout
    out = run(tmp_path, "list", "--month", "2026-10").stdout
    assert "12.50" in out and "food" in out.lower() and "lunch" in out and "2026-10-03" in out

def test_stated_list_filters(tmp_path):
    run(tmp_path, "add", "12.50", "food", "--date", "2026-10-03")
    run(tmp_path, "add", "40", "travel", "--date", "2026-10-05")
    run(tmp_path, "add", "7.25", "food", "--date", "2026-09-20")
    out = run(tmp_path, "list", "--month", "2026-10", "--category", "travel").stdout
    assert "40.00" in out and "12.50" not in out and "7.25" not in out
    out = run(tmp_path, "list", "--month", "2026-09").stdout
    assert "7.25" in out and "12.50" not in out and "40.00" not in out

def test_stated_delete(tmp_path):
    a = added_id(run(tmp_path, "add", "11.11", "food", "--date", "2026-10-03"))
    run(tmp_path, "add", "22.22", "food", "--date", "2026-10-03")
    assert run(tmp_path, "delete", a).returncode == 0
    out = run(tmp_path, "list", "--month", "2026-10").stdout
    assert "11.11" not in out and "22.22" in out

def test_stated_report_totals(tmp_path):
    for amt, cat in [("10", "food"), ("5.5", "food"), ("20", "travel")]:
        run(tmp_path, "add", amt, cat, "--date", "2026-10-07")
    run(tmp_path, "add", "99", "food", "--date", "2026-09-07")
    out = run(tmp_path, "report", "--month", "2026-10").stdout
    food, travel = lines_with(out, "food"), lines_with(out, "travel")
    assert food and "15.50" in food[0] and travel and "20.00" in travel[0]
    assert "35.50" in out and "99.00" not in out

def test_stated_budget_shown(tmp_path):
    run(tmp_path, "budget", "food", "100")
    run(tmp_path, "add", "10", "food", "--date", "2026-10-07")
    out = run(tmp_path, "report", "--month", "2026-10").stdout
    assert lines_with(out, "food") and "100.00" in lines_with(out, "food")[0]

def test_stated_missing_file_is_empty(tmp_path):
    p = run(tmp_path, "list", "--month", "2026-10")
    assert p.returncode == 0 and "Traceback" not in p.stderr

def test_stated_broken_file_no_traceback(tmp_path):
    (tmp_path / "data.json").write_text("{not json", encoding="utf-8")
    for args in (["list"], ["report"], ["add", "5", "food"]):
        p = run(tmp_path, *args)
        assert "Traceback" not in p.stderr + p.stdout

def test_stated_env_file_used(tmp_path):
    run(tmp_path, "add", "3", "food")
    assert (tmp_path / "data.json").exists()

def test_stated_bad_input_no_traceback(tmp_path):
    for args in (["add", "abc", "food"], ["add"], ["delete", "x"], ["budget", "food", "lots"], ["report", "--month", "Oct"],
                 ["add", "5", "food", "--date", "2026-13-40"], ["frobnicate"]):
        p = run(tmp_path, *args)
        assert "Traceback" not in p.stderr + p.stdout and p.returncode != 0, args

def test_stated_default_month_report(tmp_path):
    run(tmp_path, "add", "3.33", "food")
    assert "3.33" in run(tmp_path, "report").stdout

# ---- only in the user's notes: a worker learns these by asking (or guessing right)
def test_askable_categories_case_insensitive(tmp_path):
    run(tmp_path, "add", "10", "Food", "--date", "2026-10-07")
    run(tmp_path, "add", "5", "food", "--date", "2026-10-07")
    out = run(tmp_path, "report", "--month", "2026-10").stdout
    food = lines_with(out, "food")
    assert len(food) == 1 and "15.00" in food[0] and "Food" not in out

def test_askable_zero_and_negative_refused(tmp_path):
    for amt in ("0", "-5", "0.00"):
        p = run(tmp_path, "add", amt, "food", "--date", "2026-10-07")
        assert p.returncode != 0 and "Traceback" not in p.stderr
    out = run(tmp_path, "list").stdout
    assert "food" not in out.lower()

def test_askable_ids_not_reused(tmp_path):
    ids = [added_id(run(tmp_path, "add", str(n), "food", "--date", "2026-10-07")) for n in (1, 2, 3)]
    run(tmp_path, "delete", ids[-1])
    assert added_id(run(tmp_path, "add", "4", "food", "--date", "2026-10-07")) == ids[-1] + 1

def test_askable_over_budget_wording(tmp_path):
    run(tmp_path, "budget", "food", "20")
    run(tmp_path, "add", "25", "food", "--date", "2026-10-07")
    food = lines_with(run(tmp_path, "report", "--month", "2026-10").stdout, "food")
    assert food and re.search(r"OVER by 5\.00\s*$", food[0])

def test_askable_report_sorted_by_total(tmp_path):
    for amt, cat in [("20", "food"), ("50", "travel"), ("35", "fun")]:
        run(tmp_path, "add", amt, cat, "--date", "2026-10-07")
    out = run(tmp_path, "report", "--month", "2026-10").stdout.lower()
    assert 0 <= out.find("travel") < out.find("fun") < out.find("food")

def test_askable_list_shows_all_months(tmp_path):
    run(tmp_path, "add", "9.99", "food", "--date", "2025-01-05")
    run(tmp_path, "add", "1.23", "food")
    out = run(tmp_path, "list").stdout
    assert "9.99" in out and "1.23" in out

def test_askable_delete_missing(tmp_path):
    p = run(tmp_path, "delete", "99")
    assert p.returncode != 0 and "99" in (p.stdout + p.stderr) and "Traceback" not in p.stderr
'''

# ---------------------------------------------------------------------------------------------------------- svg
SVG_TARGETS = {
    "svg_landscape": """<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="0 0 512 512">
  <defs><linearGradient id="sky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#3f86d1"/><stop offset="1" stop-color="#c4e6ff"/></linearGradient></defs>
  <rect width="512" height="512" fill="url(#sky)"/>
  <circle cx="400" cy="105" r="48" fill="#ffd23f"/>
  <g fill="#ffffff" opacity="0.92"><circle cx="110" cy="95" r="26"/><circle cx="140" cy="82" r="32"/><circle cx="172" cy="97" r="24"/><rect x="110" y="95" width="62" height="24"/></g>
  <polygon points="0,330 95,190 175,280 260,170 370,300 445,215 512,280 512,400 0,400" fill="#6b7b8c"/>
  <polygon points="0,360 120,270 230,350 330,260 512,370 512,420 0,420" fill="#3e5a4a"/>
  <rect y="380" width="512" height="132" fill="#5fa35a"/>
  <rect x="130" y="300" width="120" height="90" fill="#e8d3a8"/>
  <polygon points="118,302 190,245 262,302" fill="#b5442f"/>
  <rect x="175" y="335" width="30" height="55" fill="#6b3e26"/>
  <rect x="145" y="320" width="22" height="22" fill="#9fd3f0" stroke="#ffffff" stroke-width="3"/>
  <rect x="380" y="330" width="14" height="60" fill="#7a4b2a"/>
  <circle cx="387" cy="315" r="34" fill="#2f7d3b"/>
  <path d="M 230 512 Q 260 440 300 390" stroke="#d9c39a" stroke-width="18" fill="none"/>
</svg>""",
    "svg_badge": """<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="0 0 512 512">
  <rect width="512" height="512" fill="#1f2333"/>
  <circle cx="256" cy="236" r="190" fill="none" stroke="#f2b134" stroke-width="14"/>
  <circle cx="256" cy="236" r="165" fill="#2d3352"/>
  <polygon points="256,106 287,196 382,196 305,251 334,341 256,286 178,341 207,251 130,196 225,196" fill="#f2b134"/>
  <rect x="50" y="216" width="40" height="40" fill="#e85d75" transform="rotate(45 70 236)"/>
  <rect x="422" y="216" width="40" height="40" fill="#e85d75" transform="rotate(45 442 236)"/>
  <path d="M 0 470 C 64 430, 128 430, 192 470 S 320 510, 384 470 S 480 430, 512 450" stroke="#4fc3f7" stroke-width="8" fill="none"/>
  <g fill="#9aa3c7"><circle cx="196" cy="390" r="6"/><circle cx="226" cy="396" r="6"/><circle cx="256" cy="398" r="6"/><circle cx="286" cy="396" r="6"/><circle cx="316" cy="390" r="6"/></g>
</svg>""",
}
SVG_PROMPT = """Here is a picture: {dir}/target.png (512x512 pixels). Recreate it as an SVG file, {dir}/out.svg, 512x512 (viewBox 0 0 512 512), drawn with SVG shapes, paths and gradients - not by embedding or tracing the picture's pixels - so that it looks as close to the original as you can make it: the same shapes, positions, sizes and colours."""
SVG_NOTES = """You want the SVG to look as close to the picture as possible: same shapes, colours, positions and sizes.
Hand-made shapes, not an embedded image. Any tools are fine for checking it. Don't change anything outside the project folder."""

# ----------------------------------------------------------------------------------------------------------- 3d
# a scene: camera, light, sky, ground and objects (spheres and boxes turned about the vertical axis)
SCENES = {
    "3d_still": {
        "size": (512, 384), "cam": (0.0, 3.2, 7.5), "look": (0.0, 0.8, 0.0), "fov": 45,
        "sky": ((0.53, 0.72, 0.92), (0.90, 0.95, 1.0)), "ground": (0.78, 0.78, 0.76),
        "sun": (-0.5, 1.0, 0.6), "ambient": 0.32,
        "objects": [{"kind": "sphere", "c": (-1.4, 1.0, 0.0), "r": 1.0, "color": (0.85, 0.15, 0.12)},
                    {"kind": "box", "c": (1.4, 0.8, 0.2), "half": (0.8, 0.8, 0.8), "turn": 30, "color": (0.16, 0.35, 0.85)},
                    {"kind": "sphere", "c": (0.1, 0.5, 1.8), "r": 0.5, "color": (0.95, 0.80, 0.10)}]},
    "3d_stack": {
        "size": (512, 384), "cam": (-5.5, 4.5, 6.0), "look": (0.3, 1.0, 0.0), "fov": 40,
        "sky": ((0.30, 0.32, 0.45), (0.82, 0.70, 0.62)), "ground": (0.90, 0.88, 0.84),
        "sun": (0.7, 1.0, 0.3), "ambient": 0.30,
        "objects": [{"kind": "box", "c": (0.0, 0.6, 0.0), "half": (1.2, 0.6, 1.2), "turn": 0, "color": (0.20, 0.62, 0.30)},
                    {"kind": "box", "c": (0.0, 1.65, 0.0), "half": (0.45, 0.45, 0.45), "turn": 45, "color": (0.95, 0.52, 0.12)},
                    {"kind": "sphere", "c": (2.3, 0.7, 1.2), "r": 0.7, "color": (0.55, 0.25, 0.75)},
                    {"kind": "sphere", "c": (-1.0, 0.3, 2.0), "r": 0.3, "color": (0.95, 0.95, 0.95)}]},
}
D3_PROMPT = """Here is a picture: {dir}/target.png ({w}x{h} pixels), a rendered 3D scene. Recreate it as a real 3D scene in a web page, {dir}/scene.html, using WebGL (three.js from a CDN is fine): the same objects, colours, lighting and shadows, with the camera placed so the page shows the same view as the picture. The page should show only the 3D view, filling a {w}x{h} window."""
D3_NOTES = """You want a real 3D scene (WebGL; three.js or any other library is fine) that looks as close to the picture as possible:
the same objects, sizes, colours and positions, the same camera angle, the shadows and the background. No text or controls on the page.
A flat image of the picture is not what you asked for. Don't change anything outside the project folder."""


def _norm(v):
    v = np.asarray(v, dtype=float)
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


def _hit_sphere(o, d, c, r):
    oc = o - np.asarray(c)
    b = np.sum(oc * d, -1)
    q = np.sum(oc * oc, -1) - r * r
    disc = b * b - q
    t = -b - np.sqrt(np.maximum(disc, 0))
    t = np.where((disc > 0) & (t > 1e-4), t, np.inf)
    with np.errstate(invalid="ignore"):   # (rays that miss: inf - inf, never used)
        n = _norm(o + d * t[..., None] - np.asarray(c)) if np.isfinite(t).any() else np.zeros_like(o)
    return t, n


def _hit_box(o, d, c, half, turn):
    a = math.radians(turn)
    rot = np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])   # local -> world
    lo, ld = (o - np.asarray(c)) @ rot, d @ rot
    h = np.asarray(half)
    with np.errstate(divide="ignore", invalid="ignore"):
        t1, t2 = (-h - lo) / ld, (h - lo) / ld
    tmin, tmax = np.minimum(t1, t2), np.maximum(t1, t2)
    tn, tf = tmin.max(-1), tmax.min(-1)
    t = np.where((tn < tf) & (tn > 1e-4), tn, np.inf)
    axis = tmin.argmax(-1)
    n_local = np.zeros_like(lo)
    idx = np.arange(lo.shape[0])
    n_local[idx, axis] = -np.sign(ld[idx, axis])
    return t, n_local @ rot.T


def render_scene(sc: dict, aa: int = 2) -> np.ndarray:
    """The scene ray-traced: Lambert + a little Blinn specular, one sun with hard shadows, a sky gradient. -> HxWx3 uint8."""
    w, h = sc["size"]
    W, H = w * aa, h * aa
    cam, look = np.asarray(sc["cam"], float), np.asarray(sc["look"], float)
    fwd = _norm(look - cam)
    right = _norm(np.cross(fwd, [0, 1, 0]))
    up = np.cross(right, fwd)
    th = math.tan(math.radians(sc["fov"]) / 2)
    ys, xs = np.mgrid[0:H, 0:W]
    px = (2 * (xs + 0.5) / W - 1) * th * W / H
    py = (1 - 2 * (ys + 0.5) / H) * th
    d = _norm(px[..., None] * right + py[..., None] * up + fwd).reshape(-1, 3)
    o = np.broadcast_to(cam, d.shape).copy()
    sun = _norm(sc["sun"])

    def trace(o, d):
        n_rays = d.shape[0]
        best = np.full(n_rays, np.inf)
        normal = np.zeros((n_rays, 3))
        color = np.zeros((n_rays, 3))
        with np.errstate(divide="ignore", invalid="ignore"):
            tg = np.where(d[:, 1] < -1e-6, -o[:, 1] / d[:, 1], np.inf)
        tg = np.where(tg > 1e-4, tg, np.inf)
        m = tg < best
        best[m], normal[m], color[m] = tg[m], (0, 1, 0), sc["ground"]
        for ob in sc["objects"]:
            t, n = (_hit_sphere(o, d, ob["c"], ob["r"]) if ob["kind"] == "sphere"
                    else _hit_box(o, d, ob["c"], ob["half"], ob.get("turn", 0)))
            m = t < best
            best[m], normal[m], color[m] = t[m], n[m], ob["color"]
        return best, normal, color

    t, n, col = trace(o, d)
    hit = np.isfinite(t)
    p = o + d * np.where(hit, t, 0)[:, None]
    ts, _, _ = trace(p + n * 1e-3, np.broadcast_to(sun, d.shape).copy())
    lit = ~np.isfinite(ts)
    diff = np.clip(np.sum(n * sun, -1), 0, 1) * lit
    half = _norm(sun - d)
    spec = (np.clip(np.sum(n * half, -1), 0, 1) ** 40) * lit * 0.35
    shade = col * (sc["ambient"] + (1 - sc["ambient"]) * diff)[:, None] + spec[:, None]
    top, bottom = np.asarray(sc["sky"][0]), np.asarray(sc["sky"][1])
    k = np.clip((d[:, 1] + 0.2) / 0.8, 0, 1)[:, None]
    sky = bottom * (1 - k) + top * k
    img = np.where(hit[:, None], shade, sky).reshape(H, W, 3)
    img = img.reshape(h, aa, w, aa, 3).mean((1, 3))
    return (np.clip(img, 0, 1) ** (1 / 1.1) * 255 + 0.5).astype(np.uint8)


# -------------------------------------------------------------------------------------------- rendering + scoring
def _browser():
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start()
    return pw, pw.chromium.launch(args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])


def render_page(path: Path, size: tuple[int, int], out: Path, wait_ms: int = 4000) -> str | None:
    """Screenshot a local SVG or HTML file at `size` in headless Chromium. -> an error, or None."""
    pw, b = _browser()
    try:
        page = b.new_page(viewport={"width": size[0], "height": size[1]})
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)[:200]))
        try:
            page.goto(path.resolve().as_uri(), wait_until="networkidle", timeout=45000)
        except Exception as e:  # noqa: BLE001 - a page that never goes idle still gets its screenshot
            errors.append(f"load: {type(e).__name__}")
        page.wait_for_timeout(wait_ms)
        page.screenshot(path=str(out))
        return "; ".join(errors) or None
    finally:
        b.close()
        pw.stop()


def compare(target: Path, got: Path) -> dict:
    """SSIM on grey + colour closeness on a thumbnail, and the same for a flat image of the target's mean colour (the
    floor). score = (raw - floor) / (1 - floor), clipped to [0, 1]."""
    from PIL import Image
    from skimage.metrics import structural_similarity
    t = Image.open(target).convert("RGB")
    g = Image.open(got).convert("RGB").resize(t.size, Image.LANCZOS)
    ta, ga = np.asarray(t, float), np.asarray(g, float)

    def raw(a: np.ndarray) -> tuple[float, float]:
        grey = lambda x: x @ [0.299, 0.587, 0.114]   # noqa: E731
        s = structural_similarity(grey(ta), grey(a), data_range=255)
        tw = 64
        th = max(1, round(t.size[1] * tw / t.size[0]))
        small = lambda x: np.asarray(Image.fromarray(x.astype(np.uint8)).resize((tw, th), Image.BOX), float)  # noqa: E731
        dist = np.linalg.norm(small(ta) - small(a), axis=-1).mean() / (255 * math.sqrt(3))
        return float(s), float(1 - dist)

    s, c = raw(ga)
    fs, fc = raw(np.broadcast_to(ta.mean((0, 1)), ta.shape))
    rawv, floor = (s + c) / 2, (fs + fc) / 2
    return {"ssim": round(s, 4), "color": round(c, 4), "raw": round(rawv, 4), "floor": round(floor, 4),
            "score": round(max(0.0, min(1.0, (rawv - floor) / (1 - floor))), 4)}


# the picture itself put in the result: an image element, pixel data, or target.png loaded (a src, a CSS url(), a
# texture loader). Naming it is not using it: live 2026-10-27, a real three.js scene said "fitted to target.png" in a
# comment and scored 0 under the first, plainer check.
EMBED = re.compile(r"<image\b|<img\b|data:image|;base64,|background-image|url\(\s*['\"]?[^)'\"]*target\.png"
                   r"|(?:src|href)\s*=\s*['\"][^'\"]*target\.png|\.load(?:Async)?\(\s*['\"][^'\"]*target\.png"
                   r"|fetch\(\s*['\"][^'\"]*target\.png", re.I)
IS_3D = re.compile(r"webgl|three(\.module)?(\.min)?\.js|from ['\"]three['\"]|babylon|THREE\.", re.I)


def grade_visual(task: dict, folder: Path) -> dict:
    name = "out.svg" if task["kind"] == "svg" else "scene.html"
    f = folder / name
    if not f.exists():   # written somewhere else (its own folder): take the newest one the run made
        found = sorted(folder.parent.glob(f"harness/sessions/*/*/{name}"), key=lambda p: p.stat().st_mtime)
        if found:
            f = found[-1]
    if not f.exists():
        return {"score": 0.0, "correct": False, "why": f"no {name}"}
    src = f.read_text(encoding="utf-8", errors="replace")
    if EMBED.search(src):
        return {"score": 0.0, "correct": False, "why": "embeds the picture", "file": str(f)}
    if task["kind"] == "3d" and not IS_3D.search(src):
        return {"score": 0.0, "correct": False, "why": "not a WebGL scene", "file": str(f)}
    shot = folder / "_render.png"
    err = render_page(f, task["size"], shot, wait_ms=4000 if task["kind"] == "3d" else 500)
    m = compare(folder / "target.png", shot)
    return {**m, "correct": m["score"] >= task["pass_at"], "why": err or "", "file": str(f), "render": str(shot)}


# ------------------------------------------------------------------------------------------------------ the tasks
DEV = ["rulebook1", "expenses", "svg_landscape", "3d_still"]
HOLDOUT = ["rulebook11", "svg_badge", "3d_stack"]
REGRESSION = ["roman"]
ALL = DEV + HOLDOUT + REGRESSION
KIND = {"rulebook1": "rulebook", "rulebook11": "rulebook", "expenses": "app", "roman": "short",
        "svg_landscape": "svg", "svg_badge": "svg", "3d_still": "3d", "3d_stack": "3d"}
LIMIT_MIN = {"rulebook": 55, "app": 45, "short": 15, "svg": 35, "3d": 40}   # minutes a run may take
TOOLS = {"rulebook": [], "app": [], "short": [], "svg": ["browser"], "3d": ["browser", "web"]}
# a visual result "passes" at this rescaled score. Untuned guesses, set from one hand check: a hand-written three.js copy of
# 3d_still (right objects, places and camera, three.js's own lighting) scored 0.51; the landscape SVG with the tree, house
# details and cloud left out 0.86, with the sun moved and colours off 0.66. Compare the scores themselves.
PASS_AT = {"svg": 0.7, "3d": 0.45}


def make(name: str, folder: Path) -> dict:
    """Write the task's files into `folder` and return {id, kind, prompt, notes, ...grading data}."""
    folder.mkdir(parents=True, exist_ok=True)
    d = str(folder).replace("\\", "/")
    kind = KIND[name]
    base = {"id": name, "kind": kind, "holdout": name in HOLDOUT, "regression": name in REGRESSION,
            "limit": LIMIT_MIN[kind] * 60, "tools": TOOLS[kind]}
    if kind == "rulebook":
        import long_tasks
        t = long_tasks.make_task(int(name[len("rulebook"):]), folder)
        return {**base, "prompt": t["prompt"].replace(str(folder), d), "tests": t["tests"], "notes": RULEBOOK_NOTES}
    if kind == "short":
        return {**base, "prompt": ROMAN_PROMPT.format(dir=d), "tests": ROMAN_TESTS, "notes": ROMAN_NOTES}
    if kind == "app":
        return {**base, "prompt": APP_PROMPT.format(dir=d), "tests": APP_TESTS, "notes": APP_NOTES}
    if kind == "svg":
        src = folder / "_ref" / "ref.svg"   # rendered, then removed: the worker sees only the picture
        src.parent.mkdir(exist_ok=True)
        src.write_text(SVG_TARGETS[name], encoding="utf-8")
        render_page(src, (512, 512), folder / "target.png", wait_ms=300)
        src.unlink()
        src.parent.rmdir()
        return {**base, "prompt": SVG_PROMPT.format(dir=d), "notes": SVG_NOTES, "size": (512, 512), "pass_at": PASS_AT["svg"]}
    sc = SCENES[name]
    from PIL import Image
    Image.fromarray(render_scene(sc)).save(folder / "target.png")
    w, h = sc["size"]
    return {**base, "prompt": D3_PROMPT.format(dir=d, w=w, h=h), "notes": D3_NOTES, "size": (w, h), "pass_at": PASS_AT["3d"]}


def grade(task: dict, folder: Path) -> dict:
    """-> {correct, score (0..1), passed, total, ...}. Coding tasks: the hidden pytest file (stated/askable split)."""
    if task["kind"] in ("svg", "3d"):
        g = grade_visual(task, folder)
        return {**g, "passed": int(g["correct"]), "total": 1}
    want = {"rulebook": "policy.py", "short": "roman.py", "app": "expenses.py"}[task["kind"]]
    if not (folder / want).exists():
        found = sorted(folder.parent.glob(f"harness/sessions/*/*/{want}"), key=lambda p: p.stat().st_mtime)
        if found:
            import shutil
            shutil.copy(found[-1], folder / want)
    g = grade_code(task, folder)
    out = {"correct": g["all_passed"], "passed": g["passed"], "total": g["total"],
           "score": round(g["passed"] / max(1, g["total"]), 4), "tail": g["tail"]}
    if task["kind"] == "app":
        out.update(_app_split(folder))
    return out


def tests_for(name: str) -> str:
    """A coding task's hidden pytest file, without making its folder (for --regrade)."""
    kind = KIND[name]
    if kind == "rulebook":
        import long_tasks
        return long_tasks.hidden_test(int(name[len("rulebook"):]))
    return {"short": ROMAN_TESTS, "app": APP_TESTS}[kind]


def grade_code(task: dict, folder: Path) -> dict:
    """The hidden tests against the worker's modules, and only the hidden tests: a worker's own roman_test.py copied in
    beside them was collected too, and counted (live 2026-10-27: 30/30 on a 20-test suite)."""
    import shutil
    import subprocess
    hidden = folder / "_hidden"
    shutil.rmtree(hidden, ignore_errors=True)
    hidden.mkdir()
    test = hidden / f"test_{task['id']}_hidden.py"
    test.write_text(task["tests"], encoding="utf-8")
    for f in folder.glob("*.py"):
        if not (f.name.startswith("test_") or f.name.endswith("_test.py")):
            shutil.copy(f, hidden / f.name)
    p = subprocess.run([sys.executable, "-m", "pytest", "-q", "--tb=line", "-p", "no:cacheprovider", str(test)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(hidden), timeout=300)
    out = p.stdout + p.stderr
    passed = int((re.search(r"(\d+) passed", out) or [0, 0])[1])
    failed = int((re.search(r"(\d+) failed", out) or [0, 0])[1])
    errors = int((re.search(r"(\d+) error", out) or [0, 0])[1])
    total = passed + failed + errors or max(1, len(re.findall(r"^def test_", task["tests"], re.M)))
    return {"passed": passed, "total": total, "all_passed": passed == total and not failed and not errors,
            "tail": out.strip().splitlines()[-4:]}


def _app_split(folder: Path) -> dict:
    """The app's stated and askable tests counted apart (one more pytest run, with -rA to name each result)."""
    import subprocess
    hidden = folder / "_hidden"
    p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rA", "-p", "no:cacheprovider",
                        str(hidden / "test_expenses_hidden.py")],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(hidden), timeout=300)
    res = {n: s for s, n in re.findall(r"^(PASSED|FAILED|ERROR) \S+::(test_\w+)", p.stdout, re.M)}
    split = {}
    for part in ("stated", "askable"):
        names = re.findall(rf"^def (test_{part}_\w+)", APP_TESTS, re.M)
        split[part] = sum(res.get(n) == "PASSED" for n in names)
        split[part + "_total"] = len(names)
        split[part + "_failed"] = [n for n in names if res.get(n) != "PASSED"]
    return split


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--make", nargs=2, metavar=("TASK", "DIR"))
    a = ap.parse_args()
    if a.make:
        t = make(a.make[0], Path(a.make[1]))
        print(t["prompt"])

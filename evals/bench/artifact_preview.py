"""Can every kind of artifact be seen in the Artifacts panel on a phone? The real dashboard from this checkout, in a real
browser at phone size, against real files of each kind. No model is called, so it needs no Jev or worker.

    python evals/bench/artifact_preview.py                 # Chromium, phone size
    python evals/bench/artifact_preview.py --browser webkit     # Safari's engine (playwright install webkit)
    python evals/bench/artifact_preview.py --real DIR      # a real session's artifacts folder (linked, never changed); only
                                                           # the summary is kept, since the files are yours
    python evals/bench/artifact_preview.py --offline       # the saved results again

Each case is graded on what a person would see: an image with real pixels, a video and audio with a duration, a PDF or Office
page rendered, a table with rows, a page whose own script and neighbouring files ran, a list of what is in a zip, and, for what
cannot be previewed, a clear card with a working download rather than garbage or an empty box. Also: no sideways scrolling, and
a video keeps playing when the file list refreshes. Wrong if any kind shows nothing, or a phone has to leave the panel to see it.

What it cannot show: Chromium is not an iPhone. WebKit on a PC is closer, but only a real phone proves codecs and permissions.
A preview link working from a remote host with no cookie is covered in tests/test_preview.py, since this bench runs on loopback.
Results: artifact_preview_raw.json, artifact_preview_summary.txt (see evals/_out.py), screenshots in runs/artifact_preview/.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import time
import urllib.request
import wave
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE.parent))
import _out  # noqa: E402

RUNS = HERE / "runs" / "artifact_preview"
RAW = HERE / "artifact_preview_raw.json"
SUMMARY = HERE / "artifact_preview_summary.txt"
PORT = 8797


def make_files(store: Path, site: Path) -> dict[str, str]:
    """Real files of each kind. -> {file name: what a person should see}"""
    import fitz
    from PIL import Image
    store.mkdir(parents=True, exist_ok=True)
    site.mkdir(parents=True, exist_ok=True)
    want: dict[str, str] = {}

    img = Image.new("RGB", (1600, 900), (40, 120, 200))
    for name in ("photo.png", "photo.jpg", "photo.webp", "anim.gif", "scan.bmp", "scan.tiff"):
        img.save(store / name)
        want[name] = "image"
    (store / "drawing.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300"><circle cx="200" '
                                       'cy="150" r="100" fill="teal"/></svg>', encoding="utf-8")
    want["drawing.svg"] = "image"

    ffmpeg = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=24:duration=2"]
    for name, codec in (("clip.mp4", ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]),
                        ("clip.webm", ["-c:v", "libvpx-vp9"])):
        subprocess.run(ffmpeg + codec + [str(store / name)], check=True, timeout=120)
        want[name] = "video"
    subprocess.run(ffmpeg + ["-c:v", "mpeg4", str(store / "clip.avi")], check=True, timeout=120)
    want["clip.avi"] = "video-or-card"     # no browser plays this: the card must say so

    with wave.open(str(store / "tone.wav"), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(22050)
        w.writeframes(b"".join(struct.pack("<h", int(9000 * math.sin(i * 0.05))) for i in range(22050)))
    want["tone.wav"] = "audio"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(store / "tone.wav"), str(store / "tone.mp3")],
                   check=True, timeout=60)
    want["tone.mp3"] = "audio"

    pdf = fitz.open()
    for n in range(3):
        pdf.new_page().insert_text((72, 72), f"Page {n + 1} of the report", fontsize=24)
    pdf.save(store / "report.pdf")
    want["report.pdf"] = "pages:3"

    (store / "notes.txt").write_text("Plain notes.\nSecond line.\n", encoding="utf-8")
    want["notes.txt"] = "text:Second line"
    (store / "readme.md").write_text("# Title here\n\nSome **bold** words.\n", encoding="utf-8")
    want["readme.md"] = "markdown:Title here"
    (store / "data.json").write_text('{"region": "north", "total": 420.5}', encoding="utf-8")
    want["data.json"] = "text:420.5"
    (store / "sales.csv").write_text("region,amount\nnorth,420.50\nsouth,290\n", encoding="utf-8")
    want["sales.csv"] = "table:north"
    (store / "start-server.bat").write_text("@echo off\nnode server.js\n", encoding="utf-8")
    want["start-server.bat"] = "text:node server.js"
    (store / "script.py").write_text("print('hello from python')\n", encoding="utf-8")
    want["script.py"] = "text:hello from python"
    (store / "NOTES").write_text("A text file with no extension.\n", encoding="utf-8")
    want["NOTES"] = "text:no extension"
    (store / "big.log").write_text("line of the log\n" * 400000, encoding="utf-8")   # 6.4 MB
    want["big.log"] = "text:line of the log"

    (store / "single.html").write_text('<!doctype html><body><h1 id="h">not run</h1><script>document.getElementById("h")'
                                       '.textContent="script ran"</script>', encoding="utf-8")
    want["single.html"] = "page:script ran"
    # a page with neighbours, built where the worker made it: the store holds its copy, and what it was made from is recorded
    (site / "style.css").write_text("h1 { color: rgb(1, 2, 3); }", encoding="utf-8")
    (site / "main.js").write_text('document.getElementById("h").textContent = "neighbour ran";', encoding="utf-8")
    (site / "game.html").write_text('<!doctype html><head><link rel="stylesheet" href="style.css"></head><body><h1 id="h">not '
                                    'run</h1><script src="main.js"></script>', encoding="utf-8")
    (store / "game.html").write_bytes((site / "game.html").read_bytes())
    (store / ".origins").mkdir(exist_ok=True)
    (store / ".origins" / "game.html").write_text(str(site / "game.html"), encoding="utf-8")
    want["game.html"] = "page:neighbour ran"

    with zipfile.ZipFile(store / "bundle.zip", "w") as z:
        z.writestr("server.js", "x")
        z.writestr("public/index.html", "y")
    want["bundle.zip"] = "listing:public/index.html"

    try:
        import openpyxl
        wb = openpyxl.Workbook()
        wb.active.append(["region", "amount"]), wb.active.append(["north", 420.5])
        wb.save(store / "sheet.xlsx")
        want["sheet.xlsx"] = "document"
    except ImportError:
        pass
    try:
        import pptx
        deck = pptx.Presentation()
        deck.slides.add_slide(deck.slide_layouts[0]).shapes.title.text = "Quarter review"
        deck.save(store / "deck.pptx")
        want["deck.pptx"] = "document"
    except ImportError:
        pass
    package = "http://schemas.openxmlformats.org/package/2006"
    office = "http://schemas.openxmlformats.org/officeDocument/2006"
    word = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    with zipfile.ZipFile(store / "letter.docx", "w", zipfile.ZIP_DEFLATED) as z:   # (the parts Word writes; python-docx isn't a dependency)
        z.writestr("[Content_Types].xml", f'{head}<Types xmlns="{package}/content-types"><Default Extension="rels" ContentType='
                   '"application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.'
                   'wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.'
                   'openxmlformats-officedocument.wordprocessingml.styles+xml"/><Override PartName="/docProps/app.xml" ContentType='
                   '"application/vnd.openxmlformats-officedocument.extended-properties+xml"/></Types>')
        z.writestr("_rels/.rels", f'{head}<Relationships xmlns="{package}/relationships"><Relationship Id="rId1" Type="{office}/'
                   f'relationships/officeDocument" Target="word/document.xml"/><Relationship Id="rId2" Type="{office}/relationships/'
                   'extended-properties" Target="docProps/app.xml"/></Relationships>')
        z.writestr("word/document.xml", f'{head}<w:document xmlns:w="{word}"><w:body><w:p><w:r><w:t>Dear customer, thanks.</w:t></w:r>'
                   '</w:p><w:sectPr><w:pgSz w:w="12240" w:h="15840"/></w:sectPr></w:body></w:document>')
        z.writestr("word/_rels/document.xml.rels", f'{head}<Relationships xmlns="{package}/relationships"><Relationship Id="rId1" '
                   f'Type="{office}/relationships/styles" Target="styles.xml"/></Relationships>')
        z.writestr("word/styles.xml", f'{head}<w:styles xmlns:w="{word}"><w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
                   '<w:name w:val="Normal"/></w:style></w:styles>')
        z.writestr("docProps/app.xml", f'{head}<Properties xmlns="{office}/extended-properties"><Application>Microsoft Office Word'
                   '</Application></Properties>')
    want["letter.docx"] = "document"

    (store / "model.bin").write_bytes(bytes(range(256)) * 200)
    want["model.bin"] = "card"
    return want


GRADE = r"""async ([expect, name]) => {
  const pv = () => document.querySelector('#pv');
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  // polled, as a person looks: what is on the screen within 10 s, whatever events have or haven't fired
  const until = async (test) => { for (let i = 0; i < 40; i++) { const v = test(); if (v) return v; await wait(250); } return null; };
  const shownName = document.querySelector('.pvname');
  if (!shownName || shownName.innerText !== name) return {ok: false, showing: shownName && shownName.innerText};
  await until(() => pv() && !/^Reading/.test(pv().innerText) && (pv().children.length > 0));
  const cardInfo = () => { const c = pv().querySelector('.nopreview'); return c ? {card: true, download: !!c.querySelector('a[download],a.dl')} : {}; };
  const kind = expect.split(':')[0];
  if (kind === 'image') {
    await until(() => pv().querySelector('.nopreview') || (pv().querySelector('img') && pv().querySelector('img').naturalWidth > 0));
    const i = pv().querySelector('img');
    return {ok: !!i && i.naturalWidth > 0 && i.clientWidth > 0, w: i && i.naturalWidth, shown: i && i.clientWidth, ...cardInfo()};
  }
  if (kind.startsWith('video') || kind === 'audio') {
    const tag = kind === 'audio' ? 'audio' : 'video';
    await until(() => pv().querySelector('.nopreview') || (pv().querySelector(tag) && pv().querySelector(tag).duration > 0));
    const m = pv().querySelector(tag), c = cardInfo();
    if (!m) return {ok: expect.includes('card') && !!c.card && c.download, ...c};
    return {ok: m.duration > 0 && !m.error, duration: m.duration, error: m.error && m.error.code, rs: m.readyState};
  }
  if (kind === 'pages' || kind === 'document') {
    const n = kind === 'pages' ? Number(expect.split(':')[1]) : 1;
    await until(() => pv().querySelector('.nopreview') || pv().querySelectorAll('img.docpage').length >= n);
    const imgs = [...pv().querySelectorAll('img.docpage')];
    if (imgs.length < n) return {ok: false, pages: imgs.length, saw: pv().innerText.slice(0, 80), ...cardInfo()};
    imgs[0].loading = 'eager';
    await until(() => imgs[0].naturalWidth > 0);
    return {ok: imgs[0].naturalWidth > 0, pages: imgs.length, w: imgs[0].naturalWidth};
  }
  if (kind === 'card') {
    await until(() => pv().querySelector('.nopreview'));
    const c = cardInfo();
    return {ok: !!c.card && c.download, garbage: /[\u0000-\u0008]/.test(pv().innerText), ...c};
  }
  if (kind === 'any' || kind === 'page-any' || kind.startsWith('page')) return {frame: !!pv().querySelector('iframe'), want: expect};
  const want = expect.split(':').slice(1).join(':');
  await until(() => pv().innerText.includes(want));
  if (kind === 'table') { const t = pv().querySelector('table'); return {ok: !!t && t.innerText.includes(want), rows: t ? t.rows.length : 0, saw: pv().innerText.slice(0, 60)}; }
  if (kind === 'markdown') { const h = pv().querySelector('h1,h2'); return {ok: !!h && h.innerText.includes(want), saw: pv().innerText.slice(0, 60)}; }
  if (kind === 'text' || kind === 'listing') return {ok: pv().innerText.includes(want), saw: pv().innerText.slice(0, 60), ...cardInfo()};
  return {ok: false};
}"""


def real_files(store: Path, folder: Path) -> dict[str, str]:
    """A real session's files, linked in, each expected to show as what it is."""
    from jevh.web import preview
    store.mkdir(parents=True, exist_ok=True)
    want = {}
    for p in sorted(folder.iterdir()):
        if p.is_file() and not p.name.startswith("."):
            try:
                os.link(p, store / p.name)
            except OSError:
                shutil.copyfile(p, store / p.name)
            kind = preview.kind_of(p)
            want[p.name] = {"image": "image", "video": "video-or-card", "audio": "audio", "document": "document", "html": "page-any",
                            "markdown": "any", "table": "any", "text": "any", "archive": "any", "other": "card"}[kind]
    return want


def run(browser_name: str, stamp: Path, real: Path | None = None) -> dict:
    from playwright.sync_api import sync_playwright
    work = stamp / "dash"    # (its own workspace, through the home folder's config: nothing of yours is listed or changed)
    home = stamp / "home"
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(f"workspace: {json.dumps(str(work))}\n", encoding="utf-8")
    log = open(stamp / "server.log", "w", encoding="utf-8")
    cmd = [sys.executable, "-u", "-m", "jevh.web", "--port", str(PORT), "--no-browser"]
    srv = subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, env={**os.environ, "JEVH_HOME": str(home)})
    rows = []
    try:
        for _ in range(90):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{PORT}/", timeout=2)
                break
            except OSError:
                time.sleep(1)
        with sync_playwright() as p:
            b = getattr(p, browser_name).launch()
            device = p.devices["iPhone 13"]
            if browser_name == "chromium":
                device = {k: v for k, v in device.items() if k != "default_browser_type"}
            ctx = b.new_context(**{k: v for k, v in device.items() if k != "default_browser_type"})
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)[:200]))
            page.goto(f"http://127.0.0.1:{PORT}/")
            page.wait_for_selector("#input")
            page.wait_for_timeout(800)
            session = page.evaluate("fetch('/api/state', {headers: {'x-jevh-token': TOKEN}}).then((r) => r.json()).then((d) => d.session)")
            folder = work / "sessions" / session
            want = (real_files(folder / "artifacts", real) if real
                    else make_files(folder / "artifacts", folder / "u1t1-front_end_designer" / "site"))
            page.evaluate("openPanel('artifacts')")
            page.wait_for_selector(".art", timeout=15000)
            listed = page.evaluate("S.arts.map((a) => a.name)")
            for name, expect in want.items():
                row = {"name": name, "expect": expect, "listed": name in listed}
                try:
                    page.locator(".art", has=page.locator(f".n:text-is('{name}')")).first.click(timeout=5000)
                    got = page.evaluate(GRADE, [expect, name])
                    if expect == "page-any":   # (a real page: it loaded, and said nothing of a missing file)
                        got = {"ok": page.evaluate("!!document.querySelector('#pv iframe')")}
                    elif expect == "any":        # (it shows something real, not a card)
                        got = {"ok": page.evaluate("!document.querySelector('#pv .nopreview') && document.querySelector('#pv').innerText.trim().length > 0 && !/^Reading/.test(document.querySelector('#pv').innerText)")}
                    if expect.startswith("page:"):
                        frame = page.frame_locator("#pv iframe")
                        word = expect.split(":", 1)[1]
                        try:
                            text = frame.locator("#h").inner_text(timeout=6000)
                        except Exception:  # noqa: BLE001
                            text = ""
                        got = {"ok": text == word, "saw": text}
                    wide = page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 2")
                    row.update(got, sideways=wide)
                    row["ok"] = bool(got.get("ok")) and not wide
                except Exception as e:  # noqa: BLE001 - what a person would call "it doesn't work"
                    row.update(ok=False, error=f"{type(e).__name__}: {e}"[:200])
                if not real or not row["ok"]:
                    page.screenshot(path=stamp / f"{name.replace('.', '_')}.png")
                rows.append(row)
                print(f"  {'ok  ' if row['ok'] else 'FAIL'} {name:<18} {expect:<26} {json.dumps({k: v for k, v in row.items() if k not in ('name', 'expect', 'ok', 'listed')})[:110]}")
            # a video keeps playing when the list refreshes (a file arrives mid-task)
            video = next((n for n, e in want.items() if e.startswith("video") and n.endswith(".mp4")), None)
            if video:   # (a real session may have none)
                keep = {"name": "(a refresh while playing)", "expect": "same video element", "listed": True}
                try:
                    page.locator(".art", has=page.locator(f".n:text-is('{video}')")).first.click()
                    page.wait_for_selector("#pv video")
                    page.evaluate("window.__v = document.querySelector('#pv video')")
                    page.evaluate("refreshArtifacts()")
                    page.wait_for_timeout(800)
                    keep["ok"] = page.evaluate("document.querySelector('#pv video') === window.__v")
                except Exception as e:  # noqa: BLE001
                    keep.update(ok=False, error=str(e)[:200])
                rows.append(keep)
                print(f"  {'ok  ' if keep['ok'] else 'FAIL'} {keep['name']}")
            b.close()
    finally:
        srv.terminate()
        log.close()
    return {"browser": browser_name, "rows": rows, "page_errors": errors}


def report(raw: dict) -> str:
    lines = [f"artifact_preview: {raw.get('when')}, {raw.get('browser')} at phone size"]
    rows = raw.get("rows", [])
    lines.append(f"  {sum(bool(r.get('ok')) for r in rows)}/{len(rows)} seen properly; page errors: {len(raw.get('page_errors') or [])}")
    lines += [f"    FAIL {r['name']} (wanted {r['expect']}): " + json.dumps({k: v for k, v in r.items() if k not in ('name', 'expect', 'ok')})[:160]
              for r in rows if not r.get("ok")]
    lines += [f"    page error: {e}" for e in raw.get("page_errors") or []]
    return "\n".join(lines) + "\n"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--browser", default="chromium", choices=("chromium", "webkit"))
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--real", metavar="DIR", help="a real session's artifacts folder")
    _out.add_args(ap)
    a = ap.parse_args()
    dest = _out.Out.of(a)
    if a.offline:
        print(report(json.loads(dest.read(RAW).read_text(encoding="utf-8"))))
        return
    stamp = RUNS / time.strftime("%Y%m%d-%H%M%S")
    stamp.mkdir(parents=True, exist_ok=True)
    raw = {"when": time.strftime("%Y-%m-%d %H:%M"), **run(a.browser, stamp, Path(a.real) if a.real else None)}
    if a.real:   # (the names and contents are yours: nothing saved beside the bench)
        print(report(raw))
        return
    dest.write(RAW).write_text(json.dumps(raw, indent=1, ensure_ascii=False), encoding="utf-8")
    text = report(raw)
    dest.write(SUMMARY).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()

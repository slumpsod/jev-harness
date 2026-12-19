"""The desktop app on a Mac, for real: jevh/app.py with its window, menu bar icon, orb, chat bar, bubbles and hotkey, against this
machine's own Jev and worker model.

It runs `paragon app` in this process with a throwaway home (settings copied from ~/.jevh/config.yaml, nothing else of yours) and a
port of its own, then works it the way a person does: AppKit events sent to the app's own windows (clicks, a drag, keys, the
scroll wheel), and the reply read from the bubble. Events go to this app only, so it needs no permission and does not touch the
mouse or the keyboard; the app's windows do come up on the screen for a minute or two.

    python evals/bench/mac_app.py                  # everything, 3 live messages
    python evals/bench/mac_app.py --no-model       # the window, the orb and the keyboard only
    python evals/bench/mac_app.py --shots DIR      # also save pictures of the app's windows
    python evals/bench/mac_app.py --offline        # the summary again from the saved results

Wrong if: the app crashes or hangs (the watchdog ends it after --timeout), a check fails, or a message's bubble shows another
message's answer. Not covered: another app really losing and getting back the keyboard (it would mean typing into your apps).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != HERE]   # (calendar.py beside this one hides Python's own)
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(REPO))
import _out  # noqa: E402

RAW, SUMMARY = HERE / "mac_app_raw.json", HERE / "mac_app_summary.txt"
ASKS = [("What is 17 + 25? Answer with the number only.", "42"), ("What is the capital of France? One word.", "paris"),
        ("Spell the word 'orb' backwards. One word.", "bro")]


def main_call(fn, *args, timeout: float = 10):
    """fn(*args) on the main thread, and what it returned."""
    from PyObjCTools import AppHelper
    box, done = {}, threading.Event()

    def run():
        try:
            box["v"] = fn(*args)
        except Exception as e:  # noqa: BLE001
            box["e"] = e
        done.set()
    AppHelper.callAfter(run)
    if not done.wait(timeout):
        raise TimeoutError("the main thread is stuck")
    if "e" in box:
        raise box["e"]
    return box.get("v")


def until(pred, timeout: float = 10, every: float = 0.05):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v:
            return v
        time.sleep(every)
    return pred()


def screen_locked() -> bool:
    import Quartz
    return bool((Quartz.CGSessionCopyCurrentDictionary() or {}).get("CGSSessionScreenIsLocked"))


class Driver:
    def __init__(self, app, a):
        self.app, self.a, self.rows = app, a, []

    def check(self, name: str, ok, note: str = "") -> bool:
        self.rows.append({"check": name, "ok": bool(ok), "note": str(note)})
        print(f"{'ok  ' if ok else 'FAIL'} {name}{'  ' + str(note) if note else ''}", flush=True)
        return bool(ok)

    def skip(self, name: str, why: str) -> None:
        self.rows.append({"check": name, "ok": None, "note": why})
        print(f"skip {name}  {why}", flush=True)

    # -- events, to the app's own windows
    def mouse(self, layer, x: float, y: float, kind: str = "click") -> None:
        """At (x, y) in the layer's picture, its pixels, y down."""
        import AppKit

        def send():
            s, win = self.app.orb.scale, layer.panel
            where = AppKit.NSMakePoint(x / s, win.frame().size.height - y / s)
            for t in (AppKit.NSEventTypeLeftMouseDown, AppKit.NSEventTypeLeftMouseUp):
                win.sendEvent_(AppKit.NSEvent.mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_(
                    t, where, 0, AppKit.NSProcessInfo.processInfo().systemUptime(), win.windowNumber(), None, 0, 1, 1.0))
        main_call(send)

    def key(self, chars: str, code: int = 0, mods: int = 0) -> None:
        import AppKit

        def send():
            win = self.app.orb._bar.panel
            for t in (AppKit.NSEventTypeKeyDown, AppKit.NSEventTypeKeyUp):
                e = AppKit.NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
                    t, AppKit.NSMakePoint(0, 0), mods, AppKit.NSProcessInfo.processInfo().systemUptime(), win.windowNumber(), None,
                    chars, chars, False, code)
                if mods & AppKit.NSEventModifierFlagCommand and t == AppKit.NSEventTypeKeyDown and win.performKeyEquivalent_(e):
                    continue
                win.sendEvent_(e)
        main_call(send)

    def type(self, text: str) -> None:
        for c in text:
            self.key(c)

    def shot(self, name: str) -> None:
        if not self.a.shots:
            return
        import AppKit
        import Quartz
        Path(self.a.shots).mkdir(parents=True, exist_ok=True)
        orb = self.app.orb
        wins = {"window": self.app.window.native, **({"orb": orb._orb.panel, "bar": orb._bar.panel, "bubble": orb._bubble.panel} if orb else {})}
        for part, win in wins.items():
            def take(win=win, part=part):
                if not win.isVisible():
                    return
                # (a program may picture its own windows without the Screen Recording permission)
                img = Quartz.CGWindowListCreateImage(Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow,
                                                     win.windowNumber(), Quartz.kCGWindowImageBoundsIgnoreFraming)
                if img is None:
                    return
                png = AppKit.NSBitmapImageRep.alloc().initWithCGImage_(img).representationUsingType_properties_(
                    AppKit.NSBitmapImageFileTypePNG, None)
                png.writeToFile_atomically_(str(Path(self.a.shots) / f"{name}-{part}.png"), True)
            main_call(take)

    # -- the run
    def run(self) -> None:
        app = self.app
        self.window()
        self.orb()
        if not self.a.no_model:
            self.messages()
        self.check("no exception was swallowed by the orb", not app.orb.error, app.orb.error)

    def js(self, code: str):
        return self.app.window.evaluate_js(code)

    def window(self) -> None:
        import AppKit
        app = self.app
        ok = until(lambda: app.home_url and (app.window.get_current_url() or "").startswith(app.home_url), 60)
        self.check("the window shows the dashboard", ok, app.window.get_current_url())
        until(lambda: self.js("document.documentElement.dataset.app || ''") == "mac", 20)
        self.check("the page knows it is in the Mac app", self.js("document.documentElement.dataset.app") == "mac")
        w = app.window.native
        self.check("the window has no title bar of its own, and the Mac's buttons", main_call(
            lambda: w.titlebarAppearsTransparent() and w.styleMask() & AppKit.NSWindowStyleMaskFullSizeContentView
            and not w.standardWindowButton_(AppKit.NSWindowCloseButton).isHidden()))
        logo = self.js("JSON.stringify((() => { const r = document.querySelector('.rail .logo').getBoundingClientRect(); return [r.left, r.top]; })())")
        btn = main_call(lambda: (lambda f: f.origin.y + f.size.height)(w.standardWindowButton_(AppKit.NSWindowCloseButton).frame()))
        self.check("the page's logo is clear of the buttons", json.loads(logo)[1] >= 28, f"logo at {logo}, buttons {btn:.0f}")
        self.check("the menu bar icon is there", main_call(lambda: bool(app.icon.visible and app.icon._status_item.button().image())))
        self.check("the settings page asks this Mac about the hotkey", until(lambda: app.orb and app.orb.hotkey_status()["ok"], 10),
                   app.orb.hotkey_status() if app.orb else app.orb_error)
        before = main_call(lambda: w.isZoomed())
        self.js("pywebview.api.win_maximize()")
        self.check("zoom, from the page", until(lambda: main_call(lambda: w.isZoomed()) != before, 5))
        self.js("pywebview.api.win_maximize()")
        until(lambda: main_call(lambda: w.isZoomed()) == before, 5)
        self.shot("1")
        self.check("with the window up, the orb is away", not app.orb.visible)
        main_call(lambda: w.performClose_(None))
        self.check("closing the window hides it and brings the orb out",
                   until(lambda: app.orb.visible and not main_call(lambda: w.isVisible()), 5))
        self.check("...and the app leaves the Dock", until(lambda: main_call(
            lambda: AppKit.NSApplication.sharedApplication().activationPolicy()) == 1, 5))

    def orb(self) -> None:
        import AppKit
        orb = self.app.orb
        w, h = orb.size
        time.sleep(0.5)
        self.shot("2")
        ox, oy = orb._orb.pos
        self.check("clicks land on the water and pass through the corners", orb._orb.hit(ox + w / 2, oy + h / 2) and not orb._orb.hit(ox + 1, oy + 1))
        self.mouse(orb._orb, w / 2, h / 2)
        self.check("a click on the orb brings the bar out", until(lambda: orb.bar_open, 5))
        if screen_locked():
            self.skip("...with the keyboard", "the screen is locked: macOS gives no app the keyboard")
        else:
            self.check("...with the keyboard", until(lambda: main_call(lambda: orb._bar.panel.isKeyWindow()), 5))
        self.type("hello")
        self.key("\x7f", 51)
        self.check("typing, and backspace", orb.chat.text == "hell", repr(orb.chat.text))
        self.key("\uf702", 123)
        self.type("L")
        self.check("the left arrow", orb.chat.text == "helLl", repr(orb.chat.text))
        self.key("a", 0, AppKit.NSEventModifierFlagCommand)
        self.check("Cmd+A selects it all", orb.chat.all_selected)
        self.type("\u00e9\u65e5")
        self.check("typing over a selection, letters outside ASCII", orb.chat.text == "\u00e9\u65e5", repr(orb.chat.text))
        main_call(lambda: orb._bar.view.setMarkedText_selectedRange_replacementRange_("ni", AppKit.NSMakeRange(2, 0), AppKit.NSMakeRange(0, 0)))
        self.check("an input method's unfinished text is shown, not typed", orb._marked == "ni" and orb.chat.text == "\u00e9\u65e5")
        main_call(lambda: orb._bar.view.insertText_replacementRange_("\u4f60", AppKit.NSMakeRange(0, 0)))
        self.check("...and typed when it is done", orb.chat.text == "\u00e9\u65e5\u4f60" and not orb._marked, repr(orb.chat.text))
        until(lambda: orb._bar_w >= 420 * orb.scale, 5)
        self.shot("3")
        self.key("\x1b", 53)
        self.check("Esc tucks it away", until(lambda: not orb.bar_open and not orb._bar.visible, 5))
        orb.chat.text, orb.chat.caret = "", 0
        main_call(lambda: orb._keys.fire())
        self.check("the hotkey brings it out", until(lambda: orb.bar_open, 5))
        main_call(lambda: orb._keys.fire())
        self.check("...and tucks it away", until(lambda: not orb.bar_open, 5))
        self.check("a click elsewhere tucks it away", self.elsewhere())

        def drag():
            x, y = orb._orb.pos
            orb._drag = [*orb._cursor(), x, y, True]
            orb._orb.move(200, y + 60)
            orb._mouse_up("orb", 0, 0)
        main_call(drag)
        self.check("let go on the left half, it settles at the left edge", until(lambda: orb._target is None and orb._orb.pos[0] < 60, 5), orb._orb.pos)
        self.check("...and where it is is saved", until(lambda: self.app.conf.get("orb_pos") == list(orb._orb.pos), 3), self.app.conf.get("orb_pos"))

    def elsewhere(self) -> bool:
        orb = self.app.orb
        main_call(orb._open_bar)
        until(lambda: main_call(lambda: orb._bar.panel.isKeyWindow()), 3)
        main_call(lambda: orb._bar.panel.resignKeyWindow())
        return until(lambda: not orb.bar_open, 5)

    def messages(self) -> None:
        orb = self.app.orb
        for i, (ask, want) in enumerate(ASKS):
            t0 = time.time()
            if not orb.bar_open:
                self.mouse(orb._orb, orb.size[0] / 2, orb.size[1] / 2)
                until(lambda: orb.bar_open, 5)
            self.type(ask)
            self.key("\r", 36)
            self.check(f"message {i + 1}: the bubble says it went", until(lambda: (orb.chat.bubble or {}).get("kind") == "waiting", 5))
            if i == 0:
                time.sleep(1.5)
                self.shot("4")
            b = until(lambda: orb.chat.bubble if (orb.chat.bubble or {}).get("kind") in ("reply", "error") and not orb.chat.pending else None,
                      self.a.reply_timeout, 0.2) or {}
            self.check(f"message {i + 1}: its own answer comes back", want in (b.get("text") or "").lower() and b.get("you") == ask,
                       f"{time.time() - t0:.1f} s: {(b.get('text') or str(orb.chat.bubble))[:80]!r}")
            if i == 0:
                time.sleep(0.4)
                self.shot("5")
                r = orb._regions.get("copy")
                if r:
                    import AppKit
                    pb = AppKit.NSPasteboard.generalPasteboard()
                    old = main_call(lambda: pb.stringForType_(AppKit.NSPasteboardTypeString))
                    self.mouse(orb._bubble, (r[0] + r[2]) / 2, (r[1] + r[3]) / 2)
                    got = main_call(lambda: pb.stringForType_(AppKit.NSPasteboardTypeString))
                    self.check("Copy puts the reply on the clipboard", got == b.get("text"))
                    if old is not None:
                        main_call(lambda: (pb.clearContents(), pb.setString_forType_(old, AppKit.NSPasteboardTypeString)))


def summary(rows: list[dict]) -> str:
    bad, skipped = [r for r in rows if r["ok"] is False], [r for r in rows if r["ok"] is None]
    return "\n".join([f"The Mac app: {len(rows) - len(bad) - len(skipped)}/{len(rows) - len(skipped)} checks"
                      + (f", {len(skipped)} not run" if skipped else "")]
                     + [f"  skip {r['check']}: {r['note']}" for r in skipped] + [f"  FAIL {r['check']}: {r['note']}" for r in bad]
                     + [f"  ok   {r['check']}" + (f" ({r['note']})" if r["note"] else "") for r in rows if r["ok"]]) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--no-model", action="store_true")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--shots", help="a folder for pictures of the app's windows")
    ap.add_argument("--port", type=int, default=8791)
    ap.add_argument("--timeout", type=float, default=600)
    ap.add_argument("--reply-timeout", type=float, default=180)
    _out.add_args(ap)
    a = ap.parse_args()
    out = _out.Out.of(a)
    if a.offline:
        print(summary(json.loads(out.read(RAW).read_text(encoding="utf-8"))))
        return 0
    if sys.platform != "darwin":
        sys.exit("this bench runs the app on a Mac")
    raw_to, sum_to = out.write(RAW), out.write(SUMMARY)   # (found with your own settings, before the home changes)
    tmp = Path(tempfile.mkdtemp(prefix="jevh-mac-app-"))
    home = tmp / "home"
    home.mkdir()
    mine = Path(os.environ.get("JEVH_HOME") or Path.home() / ".jevh") / "config.yaml"
    import yaml
    conf = yaml.safe_load(mine.read_text(encoding="utf-8")) if mine.is_file() else {}
    conf = {k: v for k, v in (conf or {}).items() if k in ("jev", "providers", "models")}
    conf["workspace"] = str(tmp / "workspace")
    (home / "config.yaml").write_text(yaml.safe_dump(conf), encoding="utf-8")
    os.environ.update(JEVH_HOME=str(home), JEVH_DEVICE_HOME=str(tmp / "device"), JEVH_NO_LEARN="1")
    from jevh import app as desktop
    desktop.SINGLE_PORT = a.port + 1
    app = desktop.App({"role": "hub", "port": a.port})
    drv = Driver(app, a)
    crashed, quit_at = [], []

    def drive():
        try:
            drv.run()
        except Exception as e:  # noqa: BLE001
            import traceback
            crashed.append(traceback.format_exc())
            drv.check("the run got to its end", False, f"{type(e).__name__}: {e}")
        quit_at.append(time.time())
        app.quit()

    def watchdog():
        time.sleep(a.timeout)
        import faulthandler
        faulthandler.dump_traceback()
        print("FAIL the app is stuck", flush=True)
        os._exit(3)
    threading.Thread(target=watchdog, daemon=True).start()
    threading.Thread(target=drive, daemon=True).start()
    app.run()
    took = time.time() - quit_at[0] if quit_at else 0
    drv.check("Quit ends the app", quit_at and took < 12, f"after {took:.1f} s")
    print("\n".join(crashed))
    raw_to.write_text(json.dumps(drv.rows, indent=1), encoding="utf-8")
    sum_to.write_text(summary(drv.rows), encoding="utf-8")
    print(summary(drv.rows).splitlines()[0], "->", sum_to)
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if all(r["ok"] is not False for r in drv.rows) else 1


if __name__ == "__main__":
    sys.exit(main())

"""macOS plumbing for the `desktop` tool: the same dozen methods as `_winui.WinUI`, over the Accessibility (AX) API, Quartz
events and AppKit. `desktop.py` is unchanged in what it decides; this layer hands it the shapes it already knows:

- a window's `hwnd` is its CGWindowID (the number the window server gives it), `exe` the app's name, `cls` the window's
  AX subrole (AXStandardWindow, AXDialog...), `owner` the app's main window for a dialog, floating panel or sheet-like window;
- a snapshot element carries the UI Automation control-type number of the nearest Windows equivalent (`ROLE_CT`: AXButton
  -> 50000 Button, AXTextField -> 50004 Edit, AXTextArea -> 50030 Document, a tab -> 50019 TabItem...), so `kind_of`,
  `build_elements` and Jev's questions see a Mac window the way they see a Windows one;
- "patterns" are AX actions and attributes: invoke = AXPress, select = AXSelected (or AXPress on a tab or radio), toggle =
  AXPress on a checkbox or switch, expand = AXShowMenu / AXPress on a pop-up, value = a settable AXValue;
- keys and the mouse are Quartz events at the HID level, so they are real input. `ctrl` in a combo means Command (the
  Mac's Ctrl: ctrl+a/c/v/x/z/s/n/w/q... are Cmd+ on a Mac, and the tool's own read-back uses ctrl+a); write `control`
  for the real Control key and `alt` or `option` for Option. ctrl+end / ctrl+home are Cmd+Down / Cmd+Up (end of text).

Needs pyobjc-framework-ApplicationServices, -Quartz and -Cocoa (`pip install -e ".[desktop]"` on a Mac) and, like any app
that drives other apps, the macOS permissions for the Python that runs it: Accessibility (to read windows and send
input) and Screen Recording (desktop.look()'s screenshots). Without Accessibility every call stops with a clear message
saying where to turn it on. Everything is imported on first use, so importing this module elsewhere is harmless.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import time

IS_MAC = sys.platform == "darwin"

# AX role (and a few subroles) -> the UI Automation control type desktop.py reasons with (_winui.CONTROL_TYPES)
ROLE_CT = {
    "AXButton": 50000, "AXCheckBox": 50002, "AXComboBox": 50003, "AXPopUpButton": 50003, "AXTextField": 50004,
    "AXSearchField": 50004, "AXLink": 50005, "AXImage": 50006, "AXRow": 50007, "AXCell": 50007, "AXList": 50008,
    "AXTable": 50008, "AXMenu": 50009, "AXMenuBar": 50010, "AXMenuItem": 50011, "AXMenuBarItem": 50011,
    "AXProgressIndicator": 50012, "AXBusyIndicator": 50012, "AXLevelIndicator": 50012, "AXRadioButton": 50013,
    "AXScrollBar": 50014, "AXSlider": 50015, "AXIncrementor": 50016, "AXStepper": 50016, "AXTabGroup": 50018,
    "AXStaticText": 50020, "AXHeading": 50020, "AXToolbar": 50021, "AXHelpTag": 50022, "AXOutline": 50023,
    "AXBrowser": 50023, "AXGroup": 50026, "AXRadioGroup": 50026, "AXLayoutArea": 50026, "AXLayoutItem": 50026,
    "AXSplitGroup": 50033, "AXScrollArea": 50033, "AXWebArea": 50030, "AXTextArea": 50030, "AXMenuButton": 50031,
    "AXDisclosureTriangle": 50000, "AXColorWell": 50000, "AXDateField": 50004, "AXTimeField": 50004,
    "AXWindow": 50032, "AXSheet": 50032, "AXDrawer": 50033, "AXSplitter": 50038, "AXRuler": 50038, "AXGrid": 50036,
    "AXColumn": 50034, "AXValueIndicator": 50027, "AXUnknown": 50025, "AXDockItem": 50000, "AXGrowArea": 50027,
}
SKIP_ROLES = {"AXValueIndicator", "AXGrowArea", "AXRuler", "AXSplitter"}
MAX_ELEMENTS, MAX_DEPTH = 2500, 60
ATTRS = ["AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXHelp", "AXValue", "AXPosition", "AXSize", "AXEnabled",
         "AXFocused", "AXSelected", "AXExpanded", "AXIdentifier", "AXChildren", "AXPlaceholderValue", "AXRoleDescription"]

# macOS virtual key codes (Events.h, ANSI layout)
KEYCODE = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13, "e": 14,
    "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27,
    "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41,
    "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "`": 50,
    "enter": 36, "return": 36, "tab": 48, "space": 49, "backspace": 51, "esc": 53, "escape": 53, "delete": 117,
    "del": 117, "forwarddelete": 117, "home": 115, "end": 119, "pageup": 116, "pagedown": 121, "left": 123,
    "right": 124, "down": 125, "up": 126, "help": 114, "insert": 114,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101, "f10": 109,
    "f11": 103, "f12": 111, "f13": 105, "f14": 107, "f15": 113, "f16": 106, "f17": 64, "f18": 79, "f19": 80, "f20": 90,
}
CMD, SHIFT, CONTROL, OPTION = 0x100000, 0x20000, 0x40000, 0x80000
MODIFIER_FLAGS = {"ctrl": CMD, "cmd": CMD, "command": CMD, "win": CMD, "windows": CMD, "meta": CMD, "super": CMD,
                  "shift": SHIFT, "control": CONTROL, "macctrl": CONTROL, "alt": OPTION, "option": OPTION, "opt": OPTION}
MODIFIER_CODES = {CMD: 55, SHIFT: 56, CONTROL: 59, OPTION: 58}
SHIFTED = {'!': '1', '@': '2', '#': '3', '$': '4', '%': '5', '^': '6', '&': '7', '*': '8', '(': '9', ')': '0', '_': '-',
           '+': '=', '{': '[', '}': ']', '|': '\\', ':': ';', '"': "'", '<': ',', '>': '.', '?': '/', '~': '`'}
REMAP = {"end": ("down", CMD), "home": ("up", CMD)}   # with Command: end/start of the text, as Ctrl+End/Home on Windows


def parse_combo(combo: str) -> tuple[int, int]:
    """'ctrl+shift+n' -> (key code, modifier flags). `ctrl` is Command; `control` the Control key. ValueError if unknown."""
    parts = [p.strip().lower() for p in re.split(r"\s*\+\s*(?=.)", combo.strip()) if p.strip()]
    if not parts:
        raise ValueError("no key given")
    flags = 0
    for p in parts[:-1]:
        if p not in MODIFIER_FLAGS:
            raise ValueError(f"only the last part of {combo!r} can be a plain key")
        flags |= MODIFIER_FLAGS[p]
    last = parts[-1]
    if last in MODIFIER_FLAGS:   # a modifier alone ("press cmd")
        return MODIFIER_CODES[MODIFIER_FLAGS[last]], 0
    if last in SHIFTED:
        last, flags = SHIFTED[last], flags | SHIFT
    if len(last) == 1 and last.isalpha() and last != last.lower():
        last, flags = last.lower(), flags | SHIFT
    if last not in KEYCODE:
        raise ValueError(f"unknown key {last!r}")
    if last in REMAP and flags & CMD:
        last, extra = REMAP[last]
        flags |= extra
    return KEYCODE[last], flags


def role_ct(role: str, subrole: str = "", parent_role: str = "") -> int:
    """The UIA control type for an AX element (`ROLE_CT`), with the cases a role alone gets wrong: a tab is a radio
    button inside a tab group, a switch is a checkbox, a secure field is a field (with `pw`), an outline's row a tree item."""
    if role == "AXRadioButton" and (subrole == "AXTabButton" or parent_role == "AXTabGroup"):
        return 50019
    if role == "AXRow" and parent_role == "AXOutline":
        return 50024
    if subrole == "AXSearchField":
        return 50004
    if role == "AXCheckBox" or subrole == "AXSwitch":
        return 50002
    if subrole in ("AXCloseButton", "AXMinimizeButton", "AXZoomButton", "AXFullScreenButton"):
        return 50000
    return ROLE_CT.get(role, 50025)


def _need_mac() -> None:
    if not IS_MAC:
        raise RuntimeError("this backend drives macOS (the Accessibility API); this is not a Mac")


class MacUI:
    """The real macOS backend. Same methods and returned shapes as `_winui.WinUI`."""

    def __init__(self) -> None:
        _need_mac()
        from jevh.tools import need
        need("desktop")
        import AppKit
        import ApplicationServices as AS
        import Quartz
        self.AS, self.Q, self.AK = AS, Quartz, AppKit
        if not AS.AXIsProcessTrusted():
            from jevh.tools import ToolUnavailable
            exe = os.path.realpath(sys.executable)
            raise ToolUnavailable(
                "the desktop tool can't drive apps on this Mac yet: macOS hasn't given it Accessibility permission. Don't try "
                "to work around this; tell the user to open System Settings > Privacy & Security > Accessibility, click +, "
                f"add {exe} (press Cmd+Shift+G in the file picker and paste that path), switch it on, then restart the "
                "dashboard (or jevh). For desktop.look() screenshots, add the same file under Screen Recording.")
        self.system = AS.AXUIElementCreateSystemWide()
        AS.AXUIElementSetMessagingTimeout(self.system, 3.0)   # a frozen app must not freeze the tool
        self.win_el: dict[int, object] = {}     # CGWindowID -> its AXUIElement (from the last windows() call)
        self.win_meta: dict[int, dict] = {}
        self.enhanced: set[int] = set()         # pids whose Chromium/Electron tree was switched on

    # ------------------------------------------------------------------ AX helpers
    def _get(self, el, attr: str):
        err, val = self.AS.AXUIElementCopyAttributeValue(el, attr, None)
        return val if err == 0 else None

    def _get_many(self, el, attrs: list[str]) -> dict:
        err, vals = self.AS.AXUIElementCopyMultipleAttributeValues(el, attrs, 0, None)
        out = {}
        if err != 0 or vals is None:
            for a in attrs:   # (some elements refuse the batch call)
                out[a] = self._get(el, a)
            return out
        for a, v in zip(attrs, vals):
            # an attribute the element doesn't have comes back as an AXValue holding an error
            if v is not None and type(v).__name__.startswith("AXValue") and self.AS.AXValueGetType(v) == self.AS.kAXValueAXErrorType:
                v = None
            out[a] = v
        return out

    def _point(self, v) -> tuple[float, float] | None:
        if v is None:
            return None
        ok, p = self.AS.AXValueGetValue(v, self.AS.kAXValueCGPointType, None)
        return (p.x, p.y) if ok else None

    def _size(self, v) -> tuple[float, float] | None:
        if v is None:
            return None
        ok, s = self.AS.AXValueGetValue(v, self.AS.kAXValueCGSizeType, None)
        return (s.width, s.height) if ok else None

    def _rect_of(self, pos, size) -> tuple[int, int, int, int]:
        p, s = self._point(pos), self._size(size)
        if not p or not s:
            return (0, 0, 0, 0)
        return (int(p[0]), int(p[1]), int(p[0] + s[0]), int(p[1] + s[1]))

    def _settable(self, el, attr: str) -> bool:
        err, ok = self.AS.AXUIElementIsAttributeSettable(el, attr, None)
        return err == 0 and bool(ok)

    def _actions(self, el) -> list[str]:
        err, names = self.AS.AXUIElementCopyActionNames(el, None)
        return list(names or []) if err == 0 else []

    def _perform(self, el, action: str) -> bool:
        return self.AS.AXUIElementPerformAction(el, action) == 0

    def _set(self, el, attr: str, value) -> bool:
        return self.AS.AXUIElementSetAttributeValue(el, attr, value) == 0

    def _app(self, pid: int):
        app = self.AS.AXUIElementCreateApplication(pid)
        self.AS.AXUIElementSetMessagingTimeout(app, 3.0)
        if pid not in self.enhanced:   # Chromium and Electron build their AX tree only when asked to
            self.enhanced.add(pid)
            self._set(app, "AXManualAccessibility", True)
            self._set(app, "AXEnhancedUserInterface", True)
        return app

    @staticmethod
    def _text(v) -> str:
        if v is None:
            return ""
        if isinstance(v, str):
            return v
        try:
            return str(v) if isinstance(v, (int, float)) else ""
        except Exception:  # noqa: BLE001
            return ""

    # ------------------------------------------------------------------ windows
    def windows(self) -> list[dict]:
        """On-screen app windows, front to back (the window server's order), each matched to its AX window."""
        Q, AK = self.Q, self.AK
        info = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements,
                                            Q.kCGNullWindowID) or []
        front_pid = AK.NSWorkspace.sharedWorkspace().frontmostApplication().processIdentifier()
        apps = {a.processIdentifier(): a for a in AK.NSWorkspace.sharedWorkspace().runningApplications()}
        out, ax_by_pid, seen = [], {}, set()
        for w in info:
            if w.get("kCGWindowLayer", 0) != 0:   # menus, the Dock, status items: not app windows
                continue
            pid, wid = int(w["kCGWindowOwnerPID"]), int(w["kCGWindowNumber"])
            b = w.get("kCGWindowBounds") or {}
            rect = (int(b.get("X", 0)), int(b.get("Y", 0)), int(b.get("X", 0) + b.get("Width", 0)),
                    int(b.get("Y", 0) + b.get("Height", 0)))
            if rect[2] - rect[0] < 40 or rect[3] - rect[1] < 30:
                continue
            app = apps.get(pid)
            if app is not None and app.activationPolicy() != AK.NSApplicationActivationPolicyRegular:
                continue   # background agents and helpers
            name = str(app.localizedName()) if app is not None else str(w.get("kCGWindowOwnerName") or "")
            if pid not in ax_by_pid:
                ax_by_pid[pid] = self._ax_windows(pid)
            el, title, sub, main = self._match(ax_by_pid[pid], rect, w.get("kCGWindowName"))
            if el is None:
                continue
            seen.add(wid)
            self.win_el[wid] = el
            out.append({"hwnd": wid, "pid": pid, "exe": name, "title": title or name, "cls": sub or "AXWindow",
                        "rect": rect, "minimized": False, "foreground": pid == front_pid and main,
                        "owner": 0, "tool": sub in ("AXFloatingWindow", "AXSystemFloatingWindow"),
                        "enabled": True, "_main": main})
        # minimized windows are not on screen: list them from AX, behind the rest
        for pid, wins in ax_by_pid.items():
            for el, d in wins:
                if d["minimized"]:
                    wid = self._fake_id(pid, d)
                    self.win_el[wid] = el
                    out.append({"hwnd": wid, "pid": pid, "exe": out_name(apps, pid), "title": d["title"],
                                "cls": d["sub"] or "AXWindow", "rect": d["rect"], "minimized": True, "foreground": False,
                                "owner": 0, "tool": False, "enabled": True, "_main": False})
        # a dialog (a separate window of the same app over its main one) is owned by that main window
        for d in out:
            if d["cls"] in ("AXDialog", "AXSystemDialog"):
                main = next((m for m in out if m["pid"] == d["pid"] and m is not d and m["cls"] == "AXStandardWindow"
                             and not m["minimized"]), None)
                if main:
                    d["owner"] = main["hwnd"]
        self.win_meta = {d["hwnd"]: d for d in out}
        for d in out:
            d.pop("_main", None)
        return out

    def _ax_windows(self, pid: int) -> list[tuple[object, dict]]:
        app = self._app(pid)
        wins = self._get(app, "AXWindows") or []
        main = self._get(app, "AXMainWindow")
        out = []
        for el in wins:
            a = self._get_many(el, ["AXTitle", "AXSubrole", "AXPosition", "AXSize", "AXMinimized", "AXMain"])
            out.append((el, {"title": self._text(a["AXTitle"]), "sub": self._text(a["AXSubrole"]),
                             "rect": self._rect_of(a["AXPosition"], a["AXSize"]), "minimized": bool(a["AXMinimized"]),
                             "main": bool(a["AXMain"]) or (main is not None and el == main)}))
        return out

    @staticmethod
    def _match(wins: list, rect: tuple, cg_title) -> tuple:
        best, score = None, 1e9
        for el, d in wins:
            if d["minimized"]:
                continue
            r = d["rect"]
            s = sum(abs(a - b) for a, b in zip(r, rect))
            if cg_title and d["title"] == cg_title:
                s -= 5
            if s < score:
                best, score = (el, d), s
        if best is None or score > 40:
            return None, "", "", False
        return best[0], best[1]["title"], best[1]["sub"], best[1]["main"]

    @staticmethod
    def _fake_id(pid: int, d: dict) -> int:
        return -(abs(hash((pid, d["title"], d["rect"]))) % 2_000_000_000) - 1   # (minimized: no window-server number)

    def _win(self, hwnd: int):
        el = self.win_el.get(hwnd)
        if el is None:
            self.windows()
            el = self.win_el.get(hwnd)
        if el is None:
            raise LookupError("that window is gone")
        return el

    def foreground(self) -> int:
        for w in self.windows():
            if w["foreground"]:
                return w["hwnd"]
        return 0

    def in_front(self, hwnd: int) -> bool:
        """Is `hwnd`'s app frontmost with that window (or a sheet or dialog over it) focused?"""
        meta = self.win_meta.get(hwnd) or next((w for w in self.windows() if w["hwnd"] == hwnd), None)
        if not meta:
            return False
        front = self.AK.NSWorkspace.sharedWorkspace().frontmostApplication()
        if front is None or front.processIdentifier() != meta["pid"]:
            return False
        focused = self._get(self._app(meta["pid"]), "AXFocusedWindow")
        if focused is None:
            return True
        el = self.win_el.get(hwnd)
        if focused == el:
            return True
        owner = next((w for w in self.win_meta.values() if w["owner"] == hwnd and self.win_el.get(w["hwnd"]) == focused), None)
        return owner is not None or self._text(self._get(focused, "AXSubrole")) in ("AXDialog", "AXSystemDialog")

    def focus(self, hwnd: int) -> bool:
        meta = self.win_meta.get(hwnd) or next((w for w in self.windows() if w["hwnd"] == hwnd), None)
        if not meta:
            return False
        el = self._win(hwnd)
        if meta.get("minimized"):
            self._set(el, "AXMinimized", False)
        app = self.AK.NSRunningApplication.runningApplicationWithProcessIdentifier_(meta["pid"])
        for attempt in range(3):
            if app is not None:
                app.activateWithOptions_(self.AK.NSApplicationActivateIgnoringOtherApps)
            self._set(el, "AXMain", True)
            self._perform(el, "AXRaise")
            for _ in range(10):
                if self.in_front(hwnd):
                    return True
                time.sleep(0.05)
            if attempt == 1:   # the last resort, as on Windows: a real click on the window's own title strip
                r = meta["rect"]
                self.click_at((r[0] + r[2]) // 2, r[1] + 12)
                time.sleep(0.15)
        return self.in_front(hwnd)

    def close_window(self, hwnd: int) -> None:
        btn = self._get(self._win(hwnd), "AXCloseButton")
        if btn is not None:
            self._perform(btn, "AXPress")

    def open(self, target: str) -> None:
        """An app by name ('TextEdit', 'notes'), a path, or a URL: what `open` does in Terminal."""
        t = target.strip()
        if re.match(r"^[a-z][a-z0-9+.-]*:", t) or os.path.exists(os.path.expanduser(t)):
            cmd = ["open", os.path.expanduser(t)]
        else:
            cmd = ["open", "-a", t]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        if r.returncode != 0:
            raise FileNotFoundError((r.stderr or r.stdout).strip() or f"could not open {target!r}")

    # ------------------------------------------------------------------ the tree
    def snapshot(self, hwnd: int) -> list[dict]:
        """Every element of the window (sheets included) and of the app's open menus, in document order, as the same raw
        dicts `_winui.WinUI.snapshot` returns."""
        root = self._win(hwnd)
        meta = self.win_meta.get(hwnd, {})
        out: list[dict] = []
        self._walk(root, hwnd, out, 0, "AXWindow", meta.get("rect"))
        if meta.get("pid"):   # an open menu (a pop-up's list, a context menu, the menu bar's) belongs to the app, not the window
            app = self._app(meta["pid"])
            for child in self._get(app, "AXChildren") or []:
                role = self._text(self._get(child, "AXRole"))
                if role == "AXMenu":
                    self._walk(child, hwnd, out, 0, "AXApplication", None)
                elif role == "AXMenuBar":
                    for item in (self._get(child, "AXChildren") or [])[1:]:   # File, Edit, View... (not the Apple menu)
                        self._walk(item, hwnd, out, 0, "AXMenuBar", None, shallow=True)
        if len(out) < 12 and meta.get("pid") in self.enhanced:   # Chromium just switched its tree on: one more look
            time.sleep(0.4)
            out = []
            self._walk(root, hwnd, out, 0, "AXWindow", meta.get("rect"))
        return out

    def _walk(self, el, hwnd: int, out: list, depth: int, parent_role: str, win_rect, shallow: bool = False) -> None:
        if len(out) >= MAX_ELEMENTS or depth > MAX_DEPTH:
            return
        a = self._get_many(el, ATTRS)
        role, sub = self._text(a["AXRole"]), self._text(a["AXSubrole"])
        children = a["AXChildren"] or []
        if depth > 0 and role not in SKIP_ROLES:
            out.append(self._raw(el, hwnd, a, role, sub, parent_role, win_rect))
        if shallow:
            return
        if role == "AXMenuItem" and not children:
            return
        for c in children:
            self._walk(c, hwnd, out, depth + 1, role, win_rect)
            if len(out) >= MAX_ELEMENTS:
                return

    def _raw(self, el, hwnd: int, a: dict, role: str, sub: str, parent_role: str, win_rect) -> dict:
        ct = role_ct(role, sub, parent_role)
        value = a["AXValue"]
        title = self._text(a["AXTitle"])
        desc = self._text(a["AXDescription"])
        name = title or desc
        if not name and ct in (50020, 50005):   # static text and links carry their words in AXValue
            name = self._text(value)
        if not name and ct in (50004, 50030):
            name = self._text(a["AXPlaceholderValue"])
        actions = self._actions(el)
        value_settable = self._settable(el, "AXValue")
        rect = self._rect_of(a["AXPosition"], a["AXSize"])
        off = rect[2] - rect[0] <= 0 or rect[3] - rect[1] <= 0
        if win_rect and not off:
            off = rect[2] <= win_rect[0] or rect[0] >= win_rect[2] or rect[3] <= win_rect[1] or rect[1] >= win_rect[3]
        toggle = None
        if ct in (50002, 50013) and isinstance(value, (int, float)):
            toggle = int(value)
        expanded = a["AXExpanded"]
        avail = {
            "invoke": "AXPress" in actions or "AXPick" in actions,
            "value": value_settable and ct in (50004, 50030, 50003, 50015, 50016),
            "toggle": ct == 50002,
            "select": ct in (50007, 50019, 50024, 50013) or (ct != 50002 and self._settable(el, "AXSelected")),
            "expand": "AXShowMenu" in actions or role in ("AXPopUpButton", "AXComboBox", "AXMenuButton",
                                                          "AXDisclosureTriangle", "AXMenuBarItem"),
            "scroll": role == "AXScrollArea",
            "text": isinstance(value, str),
        }
        return {"el": el, "hwnd": hwnd, "ct": ct, "name": name, "rect": rect, "off": off,
                "enabled": a["AXEnabled"] is not False, "cls": role + (f":{sub}" if sub else ""),
                "aid": self._text(a["AXIdentifier"]), "help": self._text(a["AXHelp"]),
                "pw": sub == "AXSecureTextField", "value": value if isinstance(value, str) else None,
                "readonly": not value_settable, "toggle": toggle,
                "selected": bool(a["AXSelected"]) if a["AXSelected"] is not None else None,
                "expand": (1 if expanded else 0) if expanded is not None else None, "avail": avail}

    # ------------------------------------------------------------------ "patterns"
    def invoke(self, raw: dict, select_first: bool = False) -> str:
        """Act on a control through AX, no mouse: toggle, select, press or expand. Returns which."""
        el, a = raw["el"], raw["avail"]
        order = ["toggle", "select", "invoke", "expand"] if select_first else ["toggle", "invoke", "select", "expand"]
        for name in order:
            if not a.get(name):
                continue
            if name in ("toggle", "invoke") and self._perform(el, "AXPress"):
                return name
            if name == "select":
                if raw["ct"] in (50019, 50013) and self._perform(el, "AXPress"):   # tabs and radios are pressed
                    return name
                if self._set(el, "AXSelected", True):
                    return name
            if name == "expand" and self.expand(raw):
                return name
        raise RuntimeError("no AX action to act with")

    def expand(self, raw: dict) -> bool:
        el = raw["el"]
        if raw["cls"].startswith("AXDisclosureTriangle") or raw["cls"].startswith("AXRow"):
            if self._set(el, "AXExpanded", True):
                return True
        return self._perform(el, "AXShowMenu") or (raw["avail"].get("expand") and self._perform(el, "AXPress"))

    def collapse(self, raw: dict) -> None:
        if not self._set(raw["el"], "AXExpanded", False):
            self._perform(raw["el"], "AXCancel") or self.keys("escape")

    def get_value(self, raw: dict) -> str | None:
        v = self._get(raw["el"], "AXValue")
        return v if isinstance(v, str) else (None if v is None else self._text(v))

    def set_value(self, raw: dict, text: str) -> None:
        if not self._set(raw["el"], "AXValue", text):
            raise RuntimeError("the field would not take a value")

    def set_focus(self, raw: dict) -> None:
        self._set(raw["el"], "AXFocused", True)

    def toggle_state(self, raw: dict) -> int | None:
        v = self._get(raw["el"], "AXValue")
        return int(v) if isinstance(v, (int, float)) else None

    def scroll(self, raw: dict | None, hwnd: int, dy: int) -> bool:
        rect = raw["rect"] if raw else self.window_rect(hwnd)
        self.click_at((rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2, move_only=True)
        self.wheel(-dy * 3)
        return True

    def window_rect(self, hwnd: int) -> tuple[int, int, int, int]:
        a = self._get_many(self._win(hwnd), ["AXPosition", "AXSize"])
        return self._rect_of(a["AXPosition"], a["AXSize"])

    # ------------------------------------------------------------------ input
    def _post(self, ev) -> None:
        self.Q.CGEventPost(self.Q.kCGHIDEventTap, ev)

    def _key(self, code: int, down: bool, flags: int = 0) -> None:
        ev = self.Q.CGEventCreateKeyboardEvent(None, code, down)
        self.Q.CGEventSetFlags(ev, flags)
        self._post(ev)

    def keys(self, combo: str, times: int = 1, delay: float = 0.05) -> None:
        code, flags = parse_combo(combo)
        mods = [c for f, c in MODIFIER_CODES.items() if flags & f]
        for _ in range(max(1, times)):
            held = 0
            for f, c in MODIFIER_CODES.items():
                if flags & f:
                    held |= f
                    self._key(c, True, held)
            self._key(code, True, flags)
            self._key(code, False, flags)
            for c in reversed(mods):
                f = next(k for k, v in MODIFIER_CODES.items() if v == c)
                held &= ~f
                self._key(c, False, held)
            time.sleep(delay)

    def type_text(self, text: str, delay: float = 0.004) -> None:
        """Real key events carrying the text itself (any character, any keyboard layout)."""
        text = text.replace("\r\n", "\n")
        for ch in text:
            if ch == "\n":
                self.keys("enter", delay=delay)
                continue
            for down in (True, False):
                ev = self.Q.CGEventCreateKeyboardEvent(None, 0, down)
                self.Q.CGEventKeyboardSetUnicodeString(ev, len(ch.encode("utf-16-le")) // 2, ch)
                self.Q.CGEventSetFlags(ev, 0)
                self._post(ev)
            time.sleep(delay)

    def get_clipboard(self) -> str | None:
        pb = self.AK.NSPasteboard.generalPasteboard()
        s = pb.stringForType_(self.AK.NSPasteboardTypeString)
        return str(s) if s is not None else None

    def set_clipboard(self, text: str | None) -> None:
        pb = self.AK.NSPasteboard.generalPasteboard()
        pb.clearContents()
        if text is not None:
            pb.setString_forType_(text, self.AK.NSPasteboardTypeString)

    def paste(self, text: str) -> None:
        old = self.get_clipboard()
        self.set_clipboard(text)
        time.sleep(0.05)
        self.keys("cmd+v")
        time.sleep(0.25)
        self.set_clipboard(old)

    def click_at(self, x: int, y: int, button: str = "left", double: bool = False, move_only: bool = False) -> None:
        Q = self.Q
        pt = Q.CGPointMake(x, y)
        kinds = {"left": (Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp, Q.kCGMouseButtonLeft),
                 "right": (Q.kCGEventRightMouseDown, Q.kCGEventRightMouseUp, Q.kCGMouseButtonRight),
                 "middle": (Q.kCGEventOtherMouseDown, Q.kCGEventOtherMouseUp, Q.kCGMouseButtonCenter)}
        down, up, btn = kinds.get(button, kinds["left"])
        self._post(Q.CGEventCreateMouseEvent(None, Q.kCGEventMouseMoved, pt, btn))
        if move_only:
            time.sleep(0.03)
            return
        for n in ((1, 2) if double else (1,)):
            for kind in (down, up):
                ev = Q.CGEventCreateMouseEvent(None, kind, pt, btn)
                Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventClickState, n)
                self._post(ev)
            time.sleep(0.03)

    def wheel(self, clicks: int) -> None:
        ev = self.Q.CGEventCreateScrollWheelEvent(None, self.Q.kCGScrollEventUnitLine, 1, int(clicks))
        self._post(ev)

    def screenshot(self, path: str, rect: tuple[int, int, int, int] | None = None) -> str:
        cmd = ["screencapture", "-x"]
        if rect:
            cmd += ["-R", f"{rect[0]},{rect[1]},{rect[2] - rect[0]},{rect[3] - rect[1]}"]
        subprocess.run(cmd + [path], check=True, timeout=30)
        if not os.path.exists(path):
            raise RuntimeError("macOS took no screenshot: the Python running this needs Screen Recording permission "
                               f"(System Settings > Privacy & Security > Screen Recording: add {shlex.quote(os.path.realpath(sys.executable))})")
        return path


def out_name(apps: dict, pid: int) -> str:
    app = apps.get(pid)
    return str(app.localizedName()) if app is not None else ""

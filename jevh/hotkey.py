"""The orb chat's global hotkey: written as text ("Alt+Win+J"), saved in the Settings tab (appearance.orb_hotkey),
registered by the desktop app (jevh/orb.py, RegisterHotKey) on each computer. Screen-free, so it is tested anywhere.

The default, Alt+Win+J (J for Jev), is free in Windows and its Game Bar, types no character, and can't be AltGr on a
European keyboard (Ctrl+Alt is). Ctrl+Alt+Space was the first choice, but another app already held it on the laptop it
was checked on (2026-11-28; quick-entry hotkeys of desktop assistants like that key). Another app may hold any key: registering then fails, and the Settings tab says so
(App.orb_hotkey_status), so another can be picked.

On a Mac (jevh/orb_mac.py, RegisterEventHotKey) the same saved text is read with the Mac's keys in the same places: Win is
Command, Alt is Option, Ctrl is Control. So one setting on the hub serves Windows and Mac computers alike, and the default is
Option+Command+J there. `mac` gives the Mac's key code, and refuses what would break typing or editing on a Mac.
"""
from __future__ import annotations

import sys

DEFAULT = "Alt+Win+J"
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
MODS = {"ctrl": ("Ctrl", MOD_CONTROL), "control": ("Ctrl", MOD_CONTROL), "alt": ("Alt", MOD_ALT),
        "shift": ("Shift", MOD_SHIFT), "win": ("Win", MOD_WIN), "windows": ("Win", MOD_WIN), "meta": ("Win", MOD_WIN)}
ORDER = ["Ctrl", "Alt", "Shift", "Win"]
NAMED = {"space": ("Space", 0x20), "enter": ("Enter", 0x0D), "tab": ("Tab", 0x09), "backspace": ("Backspace", 0x08),
         "insert": ("Insert", 0x2D), "delete": ("Delete", 0x2E), "home": ("Home", 0x24), "end": ("End", 0x23),
         "pageup": ("PageUp", 0x21), "pagedown": ("PageDown", 0x22), "up": ("Up", 0x26), "down": ("Down", 0x28),
         "left": ("Left", 0x25), "right": ("Right", 0x27), "`": ("`", 0xC0), "-": ("-", 0xBD), "=": ("=", 0xBB),
         "[": ("[", 0xDB), "]": ("]", 0xDD), ";": (";", 0xBA), "'": ("'", 0xDE), ",": (",", 0xBC), ".": (".", 0xBE),
         "/": ("/", 0xBF), "\\": ("\\", 0xDC)}
# what Windows keeps for itself, or what almost every app uses: refused, so the hotkey never breaks typing
RESERVED = {"Alt+Space", "Ctrl+Space", "Win+Space", "Alt+Tab", "Alt+F4", "Ctrl+Alt+Delete", "Ctrl+Shift+Escape",
            "Alt+Shift", "Ctrl+Escape", "Win+L", "Win+D", "Win+Tab", "Win+E", "Win+R", "Win+V", "Win+X", "Win+I"}


# the Mac's: key codes are places on the keyboard (Events.h, ANSI layout), the modifiers are Carbon's
MAC_MODS = {"Ctrl": (0x1000, "\u2303"), "Alt": (0x800, "\u2325"), "Shift": (0x200, "\u21e7"), "Win": (0x100, "\u2318")}
MAC_KEYS = {"A": 0, "S": 1, "D": 2, "F": 3, "H": 4, "G": 5, "Z": 6, "X": 7, "C": 8, "V": 9, "B": 11, "Q": 12, "W": 13, "E": 14,
            "R": 15, "Y": 16, "T": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27,
            "8": 28, "0": 29, "]": 30, "O": 31, "U": 32, "[": 33, "I": 34, "P": 35, "Enter": 36, "L": 37, "J": 38, "'": 39, "K": 40,
            ";": 41, "\\": 42, ",": 43, "/": 44, "N": 45, "M": 46, ".": 47, "Tab": 48, "Space": 49, "`": 50, "Backspace": 51,
            "Delete": 117, "Home": 115, "End": 119, "PageUp": 116, "PageDown": 121, "Left": 123, "Right": 124, "Down": 125,
            "Up": 126, "F1": 122, "F2": 120, "F3": 99, "F4": 118, "F5": 96, "F6": 97, "F7": 98, "F8": 100, "F9": 101, "F10": 109,
            "F11": 103, "F12": 111, "F13": 105, "F14": 107, "F15": 113, "F16": 106, "F17": 64, "F18": 79, "F19": 80, "F20": 90}
# a global hotkey takes the key from every app: Command with one of these is how every Mac app is worked
MAC_RESERVED = {f"Win+{k}" for k in "ACVXZSQWHMNOPFTR"} | {f"Win+{k}" for k in (
    "Tab", "Space", "`", ",", "-", "=", "Left", "Right", "Up", "Down", "Backspace", "Enter")} | {
    "Shift+Win+Z", "Shift+Win+Tab", "Shift+Win+3", "Shift+Win+4", "Shift+Win+5", "Shift+Win+Q", "Shift+Win+S", "Shift+Win+V",
    "Ctrl+Win+Q", "Ctrl+Win+Space", "Ctrl+Win+F", "Alt+Win+H", "Alt+Win+D"}


class HotkeyError(ValueError):
    pass


def _key(name: str) -> tuple[str, int]:
    low = name.strip().lower()
    if low in NAMED:
        return NAMED[low]
    if len(low) == 1 and (low.isalpha() or low.isdigit()):
        return low.upper(), ord(low.upper())
    if low.startswith("f") and low[1:].isdigit() and 1 <= int(low[1:]) <= 24:
        return f"F{int(low[1:])}", 0x6F + int(low[1:])
    raise HotkeyError(f"{name.strip() or '(nothing)'} is not a key that can be used")


def parse(spec: str) -> tuple[str, int, int]:
    """"ctrl + alt + space" -> ("Ctrl+Alt+Space", modifiers for RegisterHotKey, virtual-key code). Raises HotkeyError."""
    parts = [p for p in str(spec or "").replace(" ", "").split("+")]
    if str(spec or "").strip().endswith("++"):   # "Ctrl++": the plus key
        parts = parts[:-2] + ["="]
    if not parts or not parts[-1]:
        raise HotkeyError("pick a key to go with the modifiers")
    mods, names = 0, set()
    for p in parts[:-1]:
        m = MODS.get(p.lower())
        if m is None:
            raise HotkeyError(f"{p} is not Ctrl, Alt, Shift or Win")
        names.add(m[0])
        mods |= m[1]
    key, vk = _key(parts[-1])
    if not names:
        raise HotkeyError("use Ctrl, Alt or Win with it, so typing never sets it off")
    if names == {"Shift"}:
        raise HotkeyError("Shift alone with a key is just typing: add Ctrl, Alt or Win")
    text = "+".join([n for n in ORDER if n in names] + [key])
    if text in RESERVED:
        raise HotkeyError(f"{text} belongs to Windows")
    return text, mods, vk


def normalize(spec: str | None) -> str:
    """The hotkey as it is saved: "" (none) or its tidy text. Raises HotkeyError."""
    if spec is None or not str(spec).strip() or str(spec).strip().lower() in ("off", "none"):
        return ""
    text = parse(spec)[0]
    if sys.platform == "darwin":   # (the hub is a Mac: its own keys are looked after too)
        mac(text)
    return text


# ---------------------------------------------------------------------- on a Mac
def mac_symbols(text: str) -> str:
    """"Alt+Win+J" as a Mac writes it: the modifiers' symbols, then the key."""
    *mods, key = text.split("+") if text else [""]
    return "".join(s for name, (_, s) in MAC_MODS.items() if name in mods) + key


def mac(spec: str) -> tuple[str, int, int]:
    """"Alt+Win+J" -> ("Alt+Win+J", the Mac's key code, Carbon's modifiers). Raises HotkeyError."""
    text = parse(spec)[0]
    *mods, key = text.split("+")
    if key not in MAC_KEYS:
        raise HotkeyError(f"a Mac keyboard has no {key} key")
    if text in MAC_RESERVED:
        raise HotkeyError(f"{mac_symbols(text)} belongs to macOS and its apps")
    if not {"Ctrl", "Win"} & set(mods) and len(key) == 1:
        raise HotkeyError("Option with a key types a character on a Mac: add Command or Control")
    return text, MAC_KEYS[key], sum(MAC_MODS[m][0] for m in mods)

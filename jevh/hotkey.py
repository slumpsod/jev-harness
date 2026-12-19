"""The orb chat's global hotkey: written as text ("Alt+Win+J"), saved in the Settings tab (appearance.orb_hotkey),
registered by the desktop app (jevh/orb.py, RegisterHotKey) on each computer. Screen-free, so it is tested anywhere.

The default, Alt+Win+J (J for Jev), is free in Windows and its Game Bar, types no character, and can't be AltGr on a
European keyboard (Ctrl+Alt is). Ctrl+Alt+Space was the first choice, but another app already held it on the laptop it
was checked on (2026-11-28; quick-entry hotkeys of desktop assistants like that key). Another app may hold any key: registering then fails, and the Settings tab says so
(App.orb_hotkey_status), so another can be picked.
"""
from __future__ import annotations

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
    return parse(spec)[0]

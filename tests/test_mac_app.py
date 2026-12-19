"""The app on a Mac, the parts that need no screen: the hotkey's Mac names, Paragon.app, the login item, commands a device
asks about first, the chat bar's fonts, the Telegram bridge's calendar (the rest, live: evals/bench/mac_app.py)."""
from __future__ import annotations

import importlib.util
import os
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

from jevh import hotkey
from jevh.devices import ops

ROOT = Path(__file__).resolve().parent.parent
mac_only = pytest.mark.skipif(sys.platform != "darwin", reason="a Mac's own tools")


# ---- the hotkey
def test_a_hotkey_in_the_macs_codes_and_signs():
    code, mods = hotkey.mac("Alt+Win+J")[-2:] if len(hotkey.mac("Alt+Win+J")) > 2 else hotkey.mac("Alt+Win+J")
    assert {code, mods} == {38, 0x800 | 0x100}
    assert hotkey.mac_symbols("Alt+Win+J") == "\u2325\u2318J"


@pytest.mark.parametrize("spec", ["Win+C", "Win+Space", "Shift+Win+4"])
def test_keys_every_mac_app_uses_are_refused(spec):
    with pytest.raises(hotkey.HotkeyError):
        hotkey.mac(spec)


# ---- what a device asks about first
@pytest.mark.parametrize("cmd", ["rm notes.txt", "rm -rf build", "diskutil eraseDisk APFS X disk4", "find . -name '*.o' -delete",
                                 "launchctl bootout gui/501/x", "osascript -e 'tell app \"Finder\" to empty trash'", "sudo reboot",
                                 "brew uninstall git"])
def test_mac_commands_that_destroy_are_asked_about(cmd):
    assert ops.RISKY.search(cmd)


@pytest.mark.parametrize("cmd", ["ls -la", "git rm old.py", "docker rm box", "brew install git", "diskutil list", "find . -name x",
                                 "launchctl list", "defaults read com.apple.dock"])
def test_plain_mac_commands_are_not(cmd):
    assert not ops.RISKY.search(cmd)


# ---- Paragon.app, the login item
@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    return tmp_path


@mac_only
def test_the_app_bundle_opens_this_python(home):
    from jevh import macapp
    app = macapp.install_bundle(python="/tmp/a folder/python")
    assert app == home / "Applications" / "Paragon.app"
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    run = app / "Contents/MacOS" / info["CFBundleExecutable"]
    assert os.access(run, os.X_OK) and "'/tmp/a folder/python' -m jevh app" in run.read_text()
    subprocess.run(["bash", "-n", str(run)], check=True)
    subprocess.run(["codesign", "--verify", "--strict", str(app)], check=True, capture_output=True)
    macapp.install_bundle()   # again, over itself


@mac_only
def test_another_app_of_that_name_is_left_alone(home):
    from jevh import macapp
    info = home / "Applications/Paragon.app/Contents/Info.plist"
    info.parent.mkdir(parents=True)
    info.write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.someone.else"}))
    with pytest.raises(RuntimeError):
        macapp.install_bundle()
    assert plistlib.loads(info.read_bytes())["CFBundleIdentifier"] == "com.someone.else"


@mac_only
def test_start_at_login_is_a_launch_agent(home):
    from jevh import macapp
    macapp.set_login_item(True)
    f = macapp.login_item()
    assert home in f.parents
    subprocess.run(["plutil", "-lint", str(f)], check=True, capture_output=True)
    assert plistlib.loads(f.read_bytes())["ProgramArguments"] == [sys.executable, "-m", "jevh", "app", "--hidden"]
    macapp.install_bundle()
    macapp.set_login_item(True)
    assert plistlib.loads(f.read_bytes())["ProgramArguments"][0] == "/usr/bin/open"
    macapp.set_login_item(False)
    macapp.set_login_item(False)
    assert not f.exists()


# ---- fonts
@mac_only
def test_letters_san_francisco_lacks_come_from_another_font():
    from jevh import orb_chat_art as art
    f = art.font(16)
    assert [(s, g is f) for _, s, g in art._pieces("\u00e9 \u65e5\u672c ok", f)] == [("\u00e9 ", True), ("\u65e5\u672c", False), (" ok", True)]
    assert art.text_len(f, "plain") == f.getlength("plain")


# ---- the Telegram bridge follows the calendar
@pytest.fixture
def bridge():
    spec = importlib.util.spec_from_file_location("telegram_bridge_under_test", ROOT / "mac" / "telegram_bridge.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    b = object.__new__(mod.Bridge)
    b.last_chat, b.allowed = 7, {7}
    b.sent = []
    b.tg = type("T", (), {"send": lambda self, chat, text, *a: b.sent.append((chat, text))})()
    return b


def test_a_calendar_tasks_answer_goes_to_telegram_in_full(bridge):
    asked = []
    bridge.dash = type("D", (), {"request": lambda self, m, p: asked.append(p) or {"runs": [{"answer": "the whole answer"}]}})()
    bridge.on_calendar_done({"status": "ok", "id": 3, "task": "Email check", "answer": "the wh"})
    assert asked == ["/api/calendar/runs?id=3&limit=1"]
    assert bridge.sent == [(7, "\u23f0 Email check\n\nthe whole answer")]
    bridge.on_calendar_done({"status": "missed", "id": 3, "task": "Email check"})
    assert len(bridge.sent) == 1


def test_the_bridges_names_are_the_calendars():
    """(it imports and asks for these only when a reminder or a run comes: a rename would go unnoticed)"""
    from jevh.calendar import DAYS, RepeatExpr
    assert DAYS and RepeatExpr("0 9 * * 1-5")
    server = (ROOT / "jevh/web/server.py").read_text(encoding="utf-8")
    assert "/api/calendar/runs" in server
    assert any("calendar_done" in p.read_text(encoding="utf-8") for p in (ROOT / "jevh").rglob("*.py"))


# ---- quit and open again
@pytest.mark.skipif(os.name == "nt", reason="POSIX sockets")
def test_a_port_is_free_right_after_the_dashboard_on_it_quit():
    """Its last connections linger (TIME_WAIT): the app waited, gave up and opened with no dashboard."""
    import socket

    from jevh.app import port_taken
    from jevh.restart import port_free
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen()
    port = server.getsockname()[1]
    assert port_taken(port) and not port_free(port)
    client = socket.create_connection(("127.0.0.1", port))
    theirs = server.accept()[0]
    for s in (theirs, client, server):   # (the server's side first: the lingering one is on its port)
        s.close()
    assert not port_taken(port) and port_free(port)

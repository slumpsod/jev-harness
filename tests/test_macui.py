"""The macOS desktop backend's pure parts (no Mac, no permissions needed): key combos and the AX role -> UIA type map.
The backend itself is driven live by evals/bench/desktop_mac.py."""
import sys

import pytest

from jevh.tools import _macui as M
from jevh.tools import desktop


def test_ctrl_is_command_and_control_is_the_control_key():
    assert M.parse_combo("ctrl+a") == (M.KEYCODE["a"], M.CMD)
    assert M.parse_combo("cmd+shift+n") == (M.KEYCODE["n"], M.CMD | M.SHIFT)
    assert M.parse_combo("control+c") == (M.KEYCODE["c"], M.CONTROL)
    assert M.parse_combo("alt+tab") == (M.KEYCODE["tab"], M.OPTION)
    assert M.parse_combo("option+left") == (M.KEYCODE["left"], M.OPTION)


def test_the_tools_own_combos_mean_the_same_on_a_mac():
    assert M.parse_combo("ctrl+end") == (M.KEYCODE["down"], M.CMD)    # end of the text
    assert M.parse_combo("ctrl+home") == (M.KEYCODE["up"], M.CMD)
    assert M.parse_combo("enter")[0] == 36 and M.parse_combo("escape")[0] == 53
    assert M.parse_combo("delete")[0] == 117 and M.parse_combo("backspace")[0] == 51   # forward delete, as on Windows


def test_shifted_characters_and_bad_combos():
    assert M.parse_combo("ctrl+?") == (M.KEYCODE["/"], M.CMD | M.SHIFT)
    assert M.parse_combo("A") == (M.KEYCODE["a"], 0)   # (combos are case-blind, as on Windows: "ctrl+N" is ctrl+n)
    for bad in ("", "ctrl+nosuchkey", "a+b"):
        with pytest.raises(ValueError):
            M.parse_combo(bad)


def test_roles_become_the_control_types_desktop_reasons_with():
    assert M.role_ct("AXButton") == 50000
    assert M.role_ct("AXTextField") == 50004
    assert M.role_ct("AXTextField", "AXSecureTextField") == 50004
    assert M.role_ct("AXTextArea") == 50030
    assert M.role_ct("AXPopUpButton") == 50003
    assert M.role_ct("AXRadioButton", "AXTabButton") == 50019
    assert M.role_ct("AXRadioButton", "", "AXTabGroup") == 50019
    assert M.role_ct("AXRadioButton", "", "AXRadioGroup") == 50013
    assert M.role_ct("AXCheckBox", "AXSwitch") == 50002
    assert M.role_ct("AXRow", "", "AXOutline") == 50024
    assert M.role_ct("AXRow", "", "AXTable") == 50007
    assert M.role_ct("AXSomethingNew") == 50025


def test_a_mac_raw_element_gets_the_same_kinds_as_on_windows():
    def raw(ct, name="x", **kw):
        r = {"ct": ct, "name": name, "help": "", "pw": False, "readonly": False, "cls": "", "value": None,
             "avail": {"invoke": False, "value": False, "toggle": False, "select": False, "expand": False,
                       "scroll": False, "text": False}}
        r.update(kw)
        return r
    assert desktop.kind_of(raw(M.role_ct("AXButton"), avail={**raw(0)["avail"], "invoke": True})) == "button"
    assert desktop.kind_of(raw(M.role_ct("AXTextField"))) == "text field"
    assert desktop.kind_of(raw(M.role_ct("AXTextField", "AXSecureTextField"), pw=True)) == "password"
    assert desktop.kind_of(raw(M.role_ct("AXTextArea"), avail={**raw(0)["avail"], "value": True})) == "text area"
    assert desktop.kind_of(raw(M.role_ct("AXPopUpButton"))) == "dropdown"
    assert desktop.kind_of(raw(M.role_ct("AXRadioButton", "AXTabButton"))) == "tab"


def test_mac_shortcuts_that_close_or_quit_need_a_yes():
    for combo in ("cmd+q", "cmd+w", "cmd+delete", "control+cmd+q"):
        assert combo in desktop.RISKY_KEYS


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
def test_the_backend_is_chosen_on_a_mac(monkeypatch):
    called = {}

    class Fake:
        def __init__(self):
            called["mac"] = True
    monkeypatch.setattr(M, "MacUI", Fake)
    desktop._backend(None)
    assert called == {"mac": True}

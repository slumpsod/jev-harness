"""The shared facts of the studio_build task: what differs between the main task (a) and the held-out one (b), the given shop.json, the request filler.

Used by check.py (what to test), make_ref.py (the reference) and teams.py (the request text and the file given to the team).
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent

V = {
    "a": {
        "TITLE": "Lantern Run", "THEME": "a lamp-bearer walking through six night levels, drawn in a chalky, hand-inked style",
        "LEFT": "ArrowLeft", "RIGHT": "ArrowRight", "JUMP": " ", "ATTACK": "x",
        "JUMPTXT": "Space (event.key is the single space ' ')", "KEYNAMES": "Enter, the arrow keys, Space, x, p, r, m, s, c, 1-3",
        "HUDHP": "HP", "HUDCOIN": "Coins", "HUDLVL": "Level",
        "SPEED": 200, "COIN": 1, "PSPEED": 60, "PRANGE": 100, "CSPEED": 90, "CTRIG": 200, "SINT": 2.0, "BSPEED": 160, "FAMP": 40, "FPER": 3,
        "SAVEKEY": "lantern_save", "SETKEY": "lantern_settings",
        "SHOP": [{"id": "oil", "name": "Lantern Oil", "price": 30, "effect": "maxHp"}, {"id": "handle", "name": "Long Handle", "price": 45, "effect": "reach"},
                 {"id": "bandage", "name": "Bandage", "price": 15, "effect": "heal"}],
    },
    "b": {
        "TITLE": "Rust Orbit", "THEME": "a lone repair robot on a derelict space station, drawn in a neon, high-contrast style",
        "LEFT": "a", "RIGHT": "d", "JUMP": "w", "ATTACK": "j",
        "JUMPTXT": "w", "KEYNAMES": "Enter, a, d, w, j, p, r, m, s, c, 1-3",
        "HUDHP": "Energy", "HUDCOIN": "Credits", "HUDLVL": "Stage",
        "SPEED": 240, "COIN": 2, "PSPEED": 75, "PRANGE": 120, "CSPEED": 110, "CTRIG": 240, "SINT": 1.5, "BSPEED": 200, "FAMP": 50, "FPER": 2.5,
        "SAVEKEY": "orbit_save", "SETKEY": "orbit_settings",
        "SHOP": [{"id": "cell", "name": "Power Cell", "price": 40, "effect": "maxHp"}, {"id": "arm", "name": "Reach Arm", "price": 60, "effect": "reach"},
                 {"id": "patch", "name": "Repair Patch", "price": 20, "effect": "heal"}],
    },
}


def shop_json(variant: str) -> str:
    return json.dumps({"items": V[variant]["SHOP"]}, indent=2) + "\n"


def write_given(folder: Path, variant: str) -> None:
    """The file the team is given: shop.json (the request says not to change it)."""
    Path(folder).mkdir(parents=True, exist_ok=True)
    (Path(folder) / "shop.json").write_text(shop_json(variant), encoding="utf-8")


def fill(text: str, variant: str) -> str:
    v = V[variant]
    items = "; ".join(f"{i + 1}. \"{s['id']}\" ({s['name']}, price {s['price']}, effect {s['effect']})" for i, s in enumerate(v["SHOP"]))
    for k, val in {**v, "ITEMS": items, "LEFTTXT": v["LEFT"], "RIGHTTXT": v["RIGHT"]}.items():
        if isinstance(val, (str, int, float)):
            text = text.replace(f"[[{k}]]", str(val))
    assert "[[" not in text, text[text.index("[["):][:40]
    return text

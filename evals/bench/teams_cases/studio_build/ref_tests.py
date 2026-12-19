"""Tests of the project's own data (levels/*.json and shop.json). Run: python tests/run_tests.py (from anywhere). Exit 0 and "N passed" when all hold."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TYPES = {"patrol", "chase", "shooter", "flyer"}


def levels():
    return [json.loads((ROOT / "levels" / f"level_{n}.json").read_text(encoding="utf-8")) for n in range(1, 7)]


def test_six_levels_exist():
    assert len(levels()) == 6


def test_shape():
    for n, lv in enumerate(levels(), 1):
        for k in ("name", "width", "background", "playerStart", "enemies", "coins", "boss"):
            assert k in lv, (n, k)
        assert 1200 <= lv["width"] <= 6000 and lv["background"] in ("bg_1", "bg_2", "bg_3")
        for e in lv["enemies"]:
            assert e["type"] in TYPES and 0 <= e["x"] <= lv["width"] and e["hp"] >= 1, (n, e)


def test_goals_and_boss():
    for n, lv in enumerate(levels(), 1):
        if n < 6:
            assert lv["goal"]["x"] <= lv["width"] and lv["boss"] is None, n
        else:
            assert lv["boss"] and lv["boss"]["hp"] >= 5


def test_enemy_counts():
    ls = levels()
    assert len(ls[0]["enemies"]) >= 3 and {e["type"] for e in ls[0]["enemies"]} == {"patrol"}
    assert {"patrol", "chase"} <= {e["type"] for e in ls[1]["enemies"]}
    assert any(e["type"] == "shooter" for e in ls[2]["enemies"]) and any(e["type"] == "flyer" for e in ls[3]["enemies"])
    assert {e["type"] for e in ls[4]["enemies"]} == TYPES and len(ls[5]["enemies"]) >= 5


def test_coins():
    for n, lv in enumerate(levels(), 1):
        assert len(lv["coins"]) >= 3, n


def test_shop_prices():
    items = json.loads((ROOT / "shop.json").read_text(encoding="utf-8"))["items"]
    assert items and all(isinstance(i["price"], int) and i["price"] > 0 for i in items)


def test_shop_effects():
    items = json.loads((ROOT / "shop.json").read_text(encoding="utf-8"))["items"]
    assert all(i["effect"] in ("maxHp", "reach", "heal") for i in items)


def test_art_present():
    assert len(list((ROOT / "art").glob("*.png"))) >= 11


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    bad = 0
    for n, f in tests:
        try:
            f()
        except Exception as e:  # noqa: BLE001
            bad += 1
            print(f"{n} failed: {e!r}")
    print(f"{len(tests) - bad} passed" if not bad else f"{bad} failed")
    sys.exit(1 if bad else 0)

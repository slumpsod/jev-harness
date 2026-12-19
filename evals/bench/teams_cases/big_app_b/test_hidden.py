import datetime as dt
import json
import os
import subprocess
import sys

import pytest

import conftest
from conftest import D, mod


# ---- validation (1-5) ----
@pytest.mark.parametrize("s,ok", [("DRL-001", True), ("AB-123", True), ("ABCD-999", True), ("A-123", False), ("ABCDE-123", False), ("drl-001", False), ("DRL001", False), ("DRL-12", False), ("DRL-1234", False), ("", False)])
def test_r01_valid_sku(s, ok):
    assert mod("validation").valid_sku(s) is ok


@pytest.mark.parametrize("s,ok", [("C0001", True), ("C9999", True), ("c0001", False), ("C001", False), ("C00001", False), ("C00a1", False), ("D0001", False)])
def test_r02_valid_customer_id(s, ok):
    assert mod("validation").valid_customer_id(s) is ok


@pytest.mark.parametrize("s,ok", [("555 123 4567", True), ("(555) 123-4567", True), ("+44 20 7946 0958", True), ("+1234567890123", False), ("123456789", False), ("55512345678901", False), ("555-abc-4567", False), ("", False), ("++5551234567", False)])
def test_r03_valid_phone(s, ok):
    assert mod("validation").valid_phone(s) is ok


@pytest.mark.parametrize("s,want", [("pat regular", "Pat Regular"), ("  GIL   GOLD ", "Gil Gold"), ("x", "X"), ("o'neil", "O'neil")])
def test_r04_normalize_name(s, want):
    assert mod("validation").normalize_name(s) == want


def test_r04_normalize_name_empty():
    with pytest.raises(ValueError):
        mod("validation").normalize_name("  ")


@pytest.mark.parametrize("s,want", [("2025-03-09", D(2025, 3, 9)), ("03/09/2025", D(2025, 3, 9)), (" 12/31/1999 ", D(1999, 12, 31)), ("2024-02-29", D(2024, 2, 29))])
def test_r05_parse_date(s, want):
    assert mod("validation").parse_date(s) == want


@pytest.mark.parametrize("s", ["2025-02-30", "31/12/1999", "3/9/2025", "2025/03/09", "", "soon", "02/30/2025"])
def test_r05_parse_date_bad(s):
    with pytest.raises(ValueError):
        mod("validation").parse_date(s)


# ---- models (6-10) ----
def test_r06_make_item():
    i = mod("models").make_item("DRL-001", "  big   drill ", "power", 12, 3, ["B", "a", " ", "b"])
    assert i == {"sku": "DRL-001", "name": "big drill", "category": "power", "daily_rate": 12.0, "qty": 3, "tags": ["a", "b"]}
    assert mod("models").make_item("DRL-001", "x", "hand", 1)["qty"] == 1


@pytest.mark.parametrize("kw", [dict(sku="bad"), dict(name="  "), dict(category="toy"), dict(daily_rate=0), dict(daily_rate=-1), dict(daily_rate=500.01), dict(daily_rate="5"), dict(daily_rate=True),
                                dict(qty=-1), dict(qty=51), dict(qty=1.5), dict(qty=True)])
def test_r06_make_item_bad(kw):
    args = dict(sku="DRL-001", name="x", category="power", daily_rate=5.0, qty=1)
    args.update(kw)
    with pytest.raises(ValueError):
        mod("models").make_item(**args)


def test_r06_make_item_edges():
    m = mod("models")
    assert m.make_item("DRL-001", "x", "garden", 500, 0)["qty"] == 0 and m.make_item("DRL-001", "x", "ladder", 0.01, 50)["qty"] == 50


def test_r07_make_customer():
    assert mod("models").make_customer("C0001", "pat  regular", "(555) 123-4567", "gold") == {"cid": "C0001", "name": "Pat Regular", "phone": "5551234567", "tier": "gold"}
    assert mod("models").make_customer("C0001", "p", "+44 20 7946 0958")["phone"] == "+442079460958"


@pytest.mark.parametrize("args", [("c0001", "a", "5551234567"), ("C0001", "a", "123"), ("C0001", "a", "5551234567", "vip"), ("C0001", " ", "5551234567")])
def test_r07_make_customer_bad(args):
    with pytest.raises(ValueError):
        mod("models").make_customer(*args)


def test_r08_make_rental():
    assert mod("models").make_rental("DRL-001", "C0001", D(2025, 3, 10), 7, 2) == {"sku": "DRL-001", "cid": "C0001", "start": D(2025, 3, 10), "days": 7, "due": D(2025, 3, 17), "qty": 2, "returned": None}


@pytest.mark.parametrize("days,qty,ok", [(1, 1, True), (90, 10, True), (0, 1, False), (91, 1, False), (5, 0, False), (5, 11, False), (5.0, 1, False), (5, 1.0, False)])
def test_r08_make_rental_ranges(days, qty, ok):
    if ok:
        assert mod("models").make_rental("DRL-001", "C0001", D(2025, 1, 1), days, qty)["days"] == days
    else:
        with pytest.raises(ValueError):
            mod("models").make_rental("DRL-001", "C0001", D(2025, 1, 1), days, qty)


@pytest.mark.parametrize("today,ret,want", [(D(2025, 3, 11), None, "out"), (D(2025, 3, 17), None, "due_today"), (D(2025, 3, 18), None, "late"), (D(2025, 6, 1), None, "late"), (D(2025, 3, 18), D(2025, 3, 20), "returned")])
def test_r09_rental_status(today, ret, want):
    r = mod("models").make_rental("DRL-001", "C0001", D(2025, 3, 10), 7)
    r["returned"] = ret
    assert mod("models").rental_status(r, today) == want


@pytest.mark.parametrize("today,ret,want", [(D(2025, 3, 17), None, 0), (D(2025, 3, 18), None, 1), (D(2025, 3, 27), None, 10), (D(2025, 3, 1), None, 0),
                                            (D(2025, 6, 1), D(2025, 3, 17), 0), (D(2025, 6, 1), D(2025, 3, 20), 3)])
def test_r10_days_late(today, ret, want):
    r = mod("models").make_rental("DRL-001", "C0001", D(2025, 3, 10), 7)
    r["returned"] = ret
    assert mod("models").days_late(r, today) == want


# ---- pricing (11-14) ----
@pytest.mark.parametrize("rate,days,qty,want", [(10, 1, 1, 10.0), (10, 6, 1, 60.0), (10, 7, 1, 50.0), (10, 8, 1, 60.0), (10, 14, 1, 100.0), (10, 15, 2, 220.0), (8.5, 3, 1, 25.5), (3.33, 7, 3, 49.95), (10, 90, 1, 660.0)])
def test_r11_rental_cost(rate, days, qty, want):
    assert mod("pricing").rental_cost(rate, days, qty) == want


@pytest.mark.parametrize("days,qty", [(0, 1), (3, 0), (-1, 1)])
def test_r11_rental_cost_bad(days, qty):
    with pytest.raises(ValueError):
        mod("pricing").rental_cost(10, days, qty)


@pytest.mark.parametrize("rate,late,qty,want", [(10, 0, 1, 0.0), (10, -2, 1, 0.0), (10, 1, 1, 15.0), (10, 3, 1, 45.0), (10, 7, 1, 100.0), (10, 10, 1, 100.0), (10, 10, 2, 200.0), (10, 3, 2, 90.0), (4, 5, 1, 30.0), (3.5, 3, 1, 15.75)])
def test_r12_late_fee(rate, late, qty, want):
    assert mod("pricing").late_fee(rate, late, qty) == want


@pytest.mark.parametrize("rate,qty,want", [(5, 1, 20.0), (10, 1, 20.0), (12, 1, 24.0), (12, 2, 48.0), (60, 1, 120.0), (60, 2, 200.0), (100, 3, 200.0), (0.5, 1, 20.0)])
def test_r13_deposit_for(rate, qty, want):
    assert mod("pricing").deposit_for(rate, qty) == want


@pytest.mark.parametrize("total,code,want", [(100, "WELCOME10", 90.0), (100, " welcome10 ", 90.0), (33.33, "WELCOME10", 30.0), (20, "FLAT5", 15.0), (3, "flat5", 0.0), (5, "FLAT5", 0.0), (99.98, "HALFOFF", 49.99)])
def test_r14_apply_code(total, code, want):
    assert mod("pricing").apply_code(total, code) == want


def test_r14_apply_code_bad():
    with pytest.raises(ValueError):
        mod("pricing").apply_code(10, "FREE")


# ---- storage (15-21) ----
def _code(fn, *a, **k):
    with pytest.raises(mod("storage").ShopError) as e:
        fn(*a, **k)
    return e.value.code


def test_r15_persistence(shop):
    shop.rent("DRL-001", "C0001", D(2025, 3, 10), 7)
    again = mod("storage").Shop(shop.path)
    assert set(again.items) == {"DRL-001", "SAW-002", "LAD-003"} and set(again.customers) == {"C0001", "C0002"}
    assert again.rentals[0]["due"] == D(2025, 3, 17) and again.rentals[0]["returned"] is None and isinstance(again.rentals[0]["start"], dt.date)
    assert isinstance(json.load(open(shop.path)), dict)


def test_r15_missing_and_corrupt(tmp_path):
    st = mod("storage")
    assert st.Shop(str(tmp_path / "none.json")).items == {}
    for text in ("junk", "[]", '{"items": 3}'):
        p = tmp_path / "c.json"
        p.write_text(text)
        with pytest.raises(ValueError):
            st.Shop(str(p))
    assert mod("storage").ShopError("q").code == "q"


def test_r16_add_item_merge(shop):
    i = shop.add_item("DRL-001", "other", "hand", 99, 5, ["z"])
    assert i["qty"] == 7 and i["name"] == "cordless drill" and i["daily_rate"] == 10.0 and i["tags"] == ["cordless", "drill"]
    assert shop.add_item("DRL-001", "x", "power", 1, 50)["qty"] == 50
    with pytest.raises(ValueError):
        shop.add_item("bad", "x", "power", 1)


def test_r17_add_customer(shop):
    assert shop.add_customer("C0003", "new", "5551234567")["name"] == "New"
    assert _code(shop.add_customer, "C0001", "dup", "5551234567") == "duplicate_customer"
    with pytest.raises(ValueError):
        shop.add_customer("nope", "x", "5551234567")


def test_r18_active_and_available(shop):
    shop.rent("DRL-001", "C0001", D(2025, 3, 10), 14)
    shop.rent("SAW-002", "C0001", D(2025, 3, 10), 7)
    shop.rent("DRL-001", "C0002", D(2025, 3, 1), 7)
    got = shop.active_rentals()
    assert [(r["sku"], r["cid"]) for r in got] == [("DRL-001", "C0002"), ("SAW-002", "C0001"), ("DRL-001", "C0001")]
    assert len(shop.active_rentals(cid="C0001")) == 2 and len(shop.active_rentals(sku="DRL-001")) == 2 and shop.active_rentals(cid="C0009") == []
    assert shop.available("DRL-001") == 0 and shop.available("SAW-002") == 0 and shop.available("LAD-003") == 3
    got[0]["qty"] = 99
    assert shop.active_rentals()[0]["qty"] == 1
    with pytest.raises(KeyError):
        shop.available("XXX-000")


def test_r19_rent_cost_and_deposit(shop):
    r = shop.rent("DRL-001", "C0001", D(2025, 3, 10), 10)
    assert (r["cost"], r["deposit"], r["due"]) == (80.0, 20.0, D(2025, 3, 20))
    g = shop.rent("LAD-003", "C0002", D(2025, 3, 10), 3, 2)
    assert (g["cost"], g["deposit"]) == (51.0, 17.0)


def test_r19_gold_deposit_is_half(shop):
    shop.add_item("PWR-004", "big saw", "power", 30.0, 2)
    assert shop.rent("PWR-004", "C0001", D(2025, 3, 10), 2)["deposit"] == 60.0
    assert shop.rent("PWR-004", "C0002", D(2025, 3, 10), 2)["deposit"] == 30.0


def test_r19_rent_errors(shop):
    t = D(2025, 3, 10)
    assert _code(shop.rent, "DRL-001", "C0009", t, 3) == "no_customer"
    assert _code(shop.rent, "ZZZ-999", "C0001", t, 3) == "no_item"
    assert _code(shop.rent, "ZZZ-999", "C0009", t, 3) == "no_customer"
    assert _code(shop.rent, "DRL-001", "C0001", t, 3, 3) == "qty"
    with pytest.raises(ValueError):
        shop.rent("DRL-001", "C0001", t, 0)
    with pytest.raises(ValueError):
        shop.rent("DRL-001", "C0001", t, 91)


def test_r19_limit_regular_and_gold(shop):
    t = D(2025, 3, 10)
    shop.rent("LAD-003", "C0001", t, 3, 3)
    shop.rent("SAW-002", "C0001", t, 3)
    assert _code(shop.rent, "DRL-001", "C0001", t, 3) == "limit"
    shop.add_item("HND-005", "hammers", "hand", 2.0, 20)
    shop.rent("HND-005", "C0002", t, 3, 8)
    assert _code(shop.rent, "DRL-001", "C0002", t, 3) == "limit"


def test_r19_banned_when_late(shop):
    shop.rent("SAW-002", "C0001", D(2025, 3, 1), 7)
    assert shop.rent("LAD-003", "C0001", D(2025, 3, 8), 3)["sku"] == "LAD-003"
    shop.return_item("LAD-003", "C0001", D(2025, 3, 8))
    assert _code(shop.rent, "LAD-003", "C0001", D(2025, 3, 9), 3) == "banned"


def test_r19_banned_before_limit_and_limit_before_qty(shop):
    shop.rent("SAW-002", "C0001", D(2025, 3, 1), 3)
    assert _code(shop.rent, "DRL-001", "C0001", D(2025, 6, 1), 1, 9) == "banned"
    assert _code(shop.rent, "LAD-003", "C0002", D(2025, 6, 1), 5, 9) == "limit"


def test_r19_limit_before_qty(shop):
    t = D(2025, 3, 10)
    shop.rent("LAD-003", "C0001", t, 3, 3)
    assert _code(shop.rent, "DRL-001", "C0001", t, 3, 2) == "limit"
    assert _code(shop.rent, "DRL-001", "C0002", t, 3, 3) == "qty"


def test_r20_return_item(shop):
    shop.rent("DRL-001", "C0001", D(2025, 3, 10), 7)
    r = shop.return_item("DRL-001", "C0001", D(2025, 3, 17))
    assert (r["returned"], r["late_fee"], r["total_charge"]) == (D(2025, 3, 17), 0.0, 50.0)
    assert _code(shop.return_item, "DRL-001", "C0001", D(2025, 3, 18)) == "no_rental"
    assert shop.available("DRL-001") == 2


def test_r20_return_late_fee(shop):
    shop.rent("DRL-001", "C0001", D(2025, 3, 10), 7)
    r = shop.return_item("DRL-001", "C0001", D(2025, 3, 20))
    assert (r["late_fee"], r["total_charge"]) == (45.0, 95.0)


def test_r20_return_late_fee_cap_and_qty(shop):
    shop.rent("DRL-001", "C0002", D(2025, 1, 1), 1, 2)
    r = shop.return_item("DRL-001", "C0002", D(2025, 3, 1))
    assert (r["cost"], r["late_fee"], r["total_charge"]) == (20.0, 200.0, 220.0)


def test_r21_extend(shop):
    shop.rent("DRL-001", "C0001", D(2025, 3, 10), 5)
    r = shop.extend("DRL-001", "C0001", D(2025, 3, 15), 2)
    assert (r["days"], r["due"], r["cost"]) == (7, D(2025, 3, 17), 50.0)
    assert shop.extend("DRL-001", "C0001", D(2025, 3, 17), 1)["due"] == D(2025, 3, 18)


@pytest.mark.parametrize("extra", [0, 15, -1, 1.5])
def test_r21_extend_bad_days(shop, extra):
    shop.rent("DRL-001", "C0001", D(2025, 3, 10), 5)
    with pytest.raises(ValueError):
        shop.extend("DRL-001", "C0001", D(2025, 3, 11), extra)


def test_r21_extend_errors(shop):
    shop.rent("DRL-001", "C0001", D(2025, 3, 10), 5)
    assert _code(shop.extend, "SAW-002", "C0001", D(2025, 3, 11), 2) == "no_rental"
    assert _code(shop.extend, "DRL-001", "C0001", D(2025, 3, 16), 2) == "late"
    shop.rent("LAD-003", "C0002", D(2025, 3, 10), 85)
    assert _code(shop.extend, "LAD-003", "C0002", D(2025, 3, 11), 6) == "too_long"
    assert shop.extend("LAD-003", "C0002", D(2025, 3, 11), 5)["days"] == 90


def test_r21_extend_persists(shop):
    shop.rent("DRL-001", "C0001", D(2025, 3, 10), 5)
    shop.extend("DRL-001", "C0001", D(2025, 3, 11), 3)
    assert mod("storage").Shop(shop.path).rentals[0]["days"] == 8


# ---- search (22-27) ----
@pytest.fixture
def stock():
    mk = mod("models").make_item
    return [mk("DRL-001", "Cordless Drill", "power", 10, 2, ["cordless"]), mk("SAW-002", "Hand Saw", "hand", 4, 1, ["wood"]), mk("LAD-003", "Drill Ladder", "ladder", 8.5, 3, ["wood", "tall"]),
            mk("HOE-004", "Garden Hoe", "garden", 2, 0)]


@pytest.mark.parametrize("q,want", [("drill", ["Cordless Drill", "Drill Ladder"]), ("DRL-001", ["Cordless Drill"]), ("saw", ["Hand Saw"]), ("  ho ", ["Garden Hoe"]), ("zzz", []), ("", []), ("  ", []),
                                    ("-00", ["Cordless Drill", "Drill Ladder", "Garden Hoe", "Hand Saw"])])
def test_r22_find_items(stock, q, want):
    assert [i["name"] for i in mod("search").find_items(stock, q)] == want


def test_r22_exact_sku_first():
    mk = mod("models").make_item
    items = [mk("AAA-001", "Alpha", "hand", 1), mk("BBB-002", "AAA-002 clone", "hand", 1), mk("AAA-002", "Zed", "hand", 1)]
    assert [i["sku"] for i in mod("search").find_items(items, "aaa-002")] == ["AAA-002", "BBB-002"]


def test_r23_by_category(stock):
    assert [i["sku"] for i in mod("search").by_category(stock, "power")] == ["DRL-001"] and mod("search").by_category(stock, "toy") == []


@pytest.mark.parametrize("tags,mode,n", [(["wood"], "all", 2), (["wood", "tall"], "all", 1), (["wood", "cordless"], "any", 3), ([" WOOD "], "all", 2), ([], "all", 4), (["none"], "any", 0), (["tall"], "any", 1)])
def test_r24_filter_tags(stock, tags, mode, n):
    assert len(mod("search").filter_tags(stock, tags, mode)) == n


def test_r24_bad_mode(stock):
    with pytest.raises(ValueError):
        mod("search").filter_tags(stock, ["x"], "none")


def test_r25_available_only(stock):
    rentals = [{"sku": "DRL-001", "qty": 2, "returned": None}, {"sku": "LAD-003", "qty": 2, "returned": None}, {"sku": "SAW-002", "qty": 1, "returned": D(2025, 1, 1)}]
    assert [i["sku"] for i in mod("search").available_only(stock, rentals)] == ["SAW-002", "LAD-003"]


@pytest.mark.parametrize("key,rev,want", [("name", False, ["Cordless Drill", "Drill Ladder", "Garden Hoe", "Hand Saw"]), ("name", True, ["Hand Saw", "Garden Hoe", "Drill Ladder", "Cordless Drill"]),
                                          ("rate", False, ["Garden Hoe", "Hand Saw", "Drill Ladder", "Cordless Drill"]), ("rate", True, ["Cordless Drill", "Drill Ladder", "Hand Saw", "Garden Hoe"]),
                                          ("qty", False, ["Garden Hoe", "Hand Saw", "Cordless Drill", "Drill Ladder"]), ("qty", True, ["Drill Ladder", "Cordless Drill", "Hand Saw", "Garden Hoe"])])
def test_r26_sort_items(stock, key, rev, want):
    assert [i["name"] for i in mod("search").sort_items(stock, key, rev)] == want


def test_r26_sort_bad_and_copy(stock):
    with pytest.raises(ValueError):
        mod("search").sort_items(stock, "sku")
    before = list(stock)
    mod("search").sort_items(stock, "qty")
    assert stock == before


@pytest.mark.parametrize("n,page,per,count,pages", [(12, 1, 5, 5, 3), (12, 3, 5, 2, 3), (12, 4, 5, 0, 3), (0, 1, 5, 0, 1), (5, 1, 5, 5, 1), (6, 2, 5, 1, 2), (7, 1, 3, 3, 3)])
def test_r27_paginate(n, page, per, count, pages):
    items, p = mod("search").paginate(list(range(n)), page, per)
    assert (len(items), p) == (count, pages)


def test_r27_paginate_default_and_bad():
    s = mod("search")
    assert s.paginate(list(range(12)), 2)[0] == [5, 6, 7, 8, 9]
    for a in ((0, 5), (1, 0)):
        with pytest.raises(ValueError):
            s.paginate([1], *a)


# ---- csvio (28-31) ----
def test_r28_export_items(stock):
    out = mod("csvio").export_items_csv(stock[:3])
    assert out.splitlines() == ["sku,name,category,daily_rate,qty,tags", "DRL-001,Cordless Drill,power,10.00,2,cordless", "SAW-002,Hand Saw,hand,4.00,1,wood", "LAD-003,Drill Ladder,ladder,8.50,3,tall;wood"]
    assert out.endswith("\n") and "\r" not in out and mod("csvio").export_items_csv([]) == "sku,name,category,daily_rate,qty,tags\n"


def test_r28_export_quoting():
    i = mod("models").make_item("DRL-001", 'Big "Drill", 2', "power", 5)
    assert mod("csvio").export_items_csv([i]).splitlines()[1].startswith('DRL-001,"Big ""Drill"", 2",power,5.00,1')


def test_r29_import_items():
    text = "sku,name,category,daily_rate,qty,tags\nDRL-001,Drill,power,10,2,a;b\nSAW-002,Saw,hand,4.5,,\n"
    items, errors = mod("csvio").import_items_csv(text)
    assert errors == [] and items[0] == {"sku": "DRL-001", "name": "Drill", "category": "power", "daily_rate": 10.0, "qty": 2, "tags": ["a", "b"]} and items[1]["qty"] == 1 and items[1]["daily_rate"] == 4.5


def test_r29_import_errors_and_merge():
    text = "sku,name,category,daily_rate,qty,tags\nDRL-001,Drill,power,10,2,\nbad,x,power,1,1,\n\nDRL-001,Drill,power,10,3,\nSAW-002,Saw,hand,abc,1,\nLAD-003,L,toy,1,1,\nHOE-004,H,garden,1\n"
    items, errors = mod("csvio").import_items_csv(text)
    assert [(i["sku"], i["qty"]) for i in items] == [("DRL-001", 5)] and [n for n, _ in errors] == [3, 6, 7, 8]


def test_r29_import_merge_cap():
    text = "sku,name,category,daily_rate,qty,tags\nDRL-001,D,power,1,40,\nDRL-001,D,power,1,40,\n"
    assert mod("csvio").import_items_csv(text)[0][0]["qty"] == 50


@pytest.mark.parametrize("text", ["", "sku,name\n", "name,sku,category,daily_rate,qty,tags\n"])
def test_r29_bad_header(text):
    with pytest.raises(ValueError):
        mod("csvio").import_items_csv(text)


def test_r30_export_rentals(shop):
    shop.rent("DRL-001", "C0001", D(2025, 3, 10), 7)
    shop.rent("SAW-002", "C0002", D(2025, 3, 1), 3, 1)
    shop.return_item("SAW-002", "C0002", D(2025, 3, 4))
    assert mod("csvio").export_rentals_csv(shop.rentals).splitlines() == ["sku,cid,start,due,qty,returned", "DRL-001,C0001,2025-03-10,2025-03-17,1,", "SAW-002,C0002,2025-03-01,2025-03-04,1,2025-03-04"]


def test_r31_import_customers():
    text = "cid,name,phone,tier\nC0001,pat lee,555 123 4567,\nC0002,sam,+44 20 7946 0958,gold\nC0001,dup,555 123 4567,regular\nbad,x,555 123 4567,regular\nC0003,z,12,regular\nC0004,k,555 123 4567,vip\n"
    out, errors = mod("csvio").import_customers_csv(text)
    assert [c["cid"] for c in out] == ["C0001", "C0002"] and out[0]["tier"] == "regular" and out[0]["name"] == "Pat Lee"
    assert [n for n, _ in errors] == [4, 5, 6, 7] and "duplicate customer id" in errors[0][1]


def test_r31_import_customers_header():
    with pytest.raises(ValueError):
        mod("csvio").import_customers_csv("cid,name\n")


# ---- reports (32-35) ----
def _busy(shop):
    shop.rent("DRL-001", "C0001", D(2025, 3, 1), 7)
    shop.rent("SAW-002", "C0002", D(2025, 3, 5), 3)
    shop.rent("LAD-003", "C0002", D(2025, 3, 5), 2, 2)
    return D(2025, 3, 20)


def test_r32_late_report(shop):
    today = _busy(shop)
    rows = mod("reports").late_report(shop, today)
    assert [(r["cid"], r["sku"], r["days_late"]) for r in rows] == [("C0002", "LAD-003", 13), ("C0001", "DRL-001", 12), ("C0002", "SAW-002", 12)]


def test_r32_late_report_values(shop):
    shop.rent("DRL-001", "C0001", D(2025, 3, 1), 7)
    assert mod("reports").late_report(shop, D(2025, 3, 11)) == [{"cid": "C0001", "sku": "DRL-001", "days_late": 3, "fee": 45.0}]
    assert mod("reports").late_report(shop, D(2025, 3, 8)) == []


def test_r32_late_report_fees(shop):
    _busy(shop)
    rows = mod("reports").late_report(shop, D(2025, 3, 20))
    assert [r["fee"] for r in rows] == [200.0, 100.0, 72.0]


def test_r33_revenue(shop):
    shop.rent("DRL-001", "C0001", D(2025, 3, 1), 7)
    shop.rent("SAW-002", "C0002", D(2025, 3, 1), 3)
    shop.rent("LAD-003", "C0002", D(2025, 3, 1), 3)
    shop.return_item("DRL-001", "C0001", D(2025, 3, 10))
    shop.return_item("SAW-002", "C0002", D(2025, 3, 4))
    r = mod("reports")
    assert r.revenue(shop.rentals) == 92.0
    assert r.revenue_by_category(shop) == {"hand": 12.0, "power": 80.0} and list(r.revenue_by_category(shop)) == ["hand", "power"]
    assert r.revenue([]) == 0.0 and r.revenue([{"returned": D(2025, 1, 1)}]) == 0.0 and r.revenue([{"returned": None, "cost": 5}]) == 0.0


def test_r34_utilisation(shop):
    assert mod("reports").utilisation(shop) == 0.0
    shop.rent("DRL-001", "C0001", D(2025, 3, 1), 7)
    shop.rent("LAD-003", "C0002", D(2025, 3, 1), 3, 2)
    assert mod("reports").utilisation(shop) == 0.5
    shop.rent("SAW-002", "C0002", D(2025, 3, 1), 3)
    assert mod("reports").utilisation(shop) == 0.667
    empty = mod("storage").Shop(shop.path + ".none")
    assert mod("reports").utilisation(empty) == 0.0


def test_r35_customer_summary(shop):
    today = _busy(shop)
    s = mod("reports").customer_summary(shop, "C0002", today)
    assert s["name"] == "Gil Gold" and s["tier"] == "gold" and s["active"] == 3 and s["late"] == 2 and s["fees_due"] == 272.0
    assert mod("reports").customer_summary(shop, "C0001", D(2025, 3, 2)) == {"name": "Pat Regular", "tier": "regular", "active": 1, "late": 0, "fees_due": 0.0}
    with pytest.raises(KeyError):
        mod("reports").customer_summary(shop, "C0009", today)


def test_r35_customer_summary_fee_value(shop):
    shop.rent("DRL-001", "C0001", D(2025, 3, 1), 7)
    assert mod("reports").customer_summary(shop, "C0001", D(2025, 3, 11)) == {"name": "Pat Regular", "tier": "regular", "active": 1, "late": 1, "fees_due": 45.0}


# ---- cli (36-40) ----
def test_r36_37_add(run):
    assert run("add-item", "DRL-001", "Drill", "power", "10", "--qty", "2", "--tag", "a") == (0, "Added item DRL-001 (2 in stock)\n", "")
    assert run("add-item", "DRL-001", "Drill", "power", "10", "--qty", "3")[1] == "Added item DRL-001 (5 in stock)\n"
    assert run("add-customer", "C0001", "pat", "555 123 4567", "--tier", "gold") == (0, "Added customer C0001\n", "")


def test_r38_rent_return_extend(run):
    run("add-item", "DRL-001", "Drill", "power", "10", "--qty", "2")
    run("add-customer", "C0001", "pat", "555 123 4567")
    assert run("rent", "DRL-001", "C0001", "10")[:2] == (0, "Due 2025-03-20, cost $80.00, deposit $20.00\n")
    assert run("extend", "DRL-001", "C0001", "4", today="2025-03-15")[:2] == (0, "Extended, due 2025-03-24\n")
    assert run("return", "DRL-001", "C0001", today="2025-03-24")[:2] == (0, "Returned, total $100.00\n")
    run("rent", "DRL-001", "C0001", "7")
    assert run("return", "DRL-001", "C0001", today="2025-03-20")[1] == "Returned, total $95.00 (late fee $45.00)\n"


def test_r39_find_and_late(run):
    run("add-item", "DRL-001", "Cordless Drill", "power", "10", "--qty", "2")
    run("add-item", "LAD-003", "Drill Ladder", "ladder", "8.5")
    run("add-customer", "C0001", "pat", "555 123 4567")
    run("rent", "LAD-003", "C0001", "3")
    assert run("find", "drill")[1].splitlines() == ["DRL-001 | Cordless Drill | power | $10.00/day | 2/2", "LAD-003 | Drill Ladder | ladder | $8.50/day | 0/1"]
    assert run("find", "drill", "--available")[1].splitlines() == ["DRL-001 | Cordless Drill | power | $10.00/day | 2/2"]
    assert run("find", "drill", "--category", "ladder")[1].splitlines() == ["LAD-003 | Drill Ladder | ladder | $8.50/day | 0/1"]
    assert run("find", "zzz")[1] == "(no items)\n"
    assert run("late")[1] == "(nothing late)\n"
    assert run("late", today="2025-03-16")[1] == "C0001 LAD-003 3d $38.25\n"


def test_r40_error_codes(run):
    run("add-item", "DRL-001", "Drill", "power", "10")
    run("add-customer", "C0001", "pat", "555 123 4567")
    assert run("rent", "DRL-001", "C0009", "3") == (1, "", "error: no_customer\n")
    assert run("rent", "SAW-002", "C0001", "3")[0:3:2] == (1, "error: no_item\n")
    run("rent", "DRL-001", "C0001", "3")
    assert run("rent", "DRL-001", "C0001", "3")[0:3:2] == (1, "error: qty\n")
    assert run("return", "SAW-002", "C0001")[0:3:2] == (1, "error: no_rental\n")
    assert run("add-customer", "C0001", "dup", "555 123 4567")[0:3:2] == (1, "error: duplicate_customer\n")


@pytest.mark.parametrize("argv", [("add-item", "bad", "x", "power", "1"), ("add-customer", "bad", "n", "555 123 4567"), ("rent", "DRL-001", "C0001", "0"), ("bogus",), (), ("rent", "DRL-001"), ("add-item", "DRL-001", "x", "power", "abc")])
def test_r40_value_and_usage_errors(run, argv):
    run("add-item", "DRL-001", "Drill", "power", "10")
    run("add-customer", "C0001", "pat", "555 123 4567")
    code, out, err = run(*argv)
    assert code == 2 and err.startswith("error: ") and out == ""


def test_r40_bad_today(tmp_path):
    assert mod("cli").main(["--db", str(tmp_path / "x.json"), "--today", "never", "late"]) == 2


def test_r36_module_entry_point(tmp_path):
    env = {**os.environ, "PYTHONPATH": conftest.OUT}
    r = subprocess.run([sys.executable, "-m", "rentals.cli", "--db", str(tmp_path / "e.json"), "add-customer", "C0001", "pat", "555 123 4567"], capture_output=True, text=True, env=env, cwd=str(tmp_path))
    assert (r.returncode, r.stdout) == (0, "Added customer C0001\n")
    r = subprocess.run([sys.executable, "-m", "rentals.cli", "--db", str(tmp_path / "e.json"), "late", "--bogus"], capture_output=True, text=True, env=env, cwd=str(tmp_path))
    assert r.returncode == 2 and r.stderr.startswith("error: ")

import json
import subprocess
import sys

import pytest

import conftest


@pytest.mark.parametrize("line,want", [
    ("Widget,3,2.5", {"name": "Widget", "qty": 3, "price": 2.5, "category": "general"}),
    ("  Bolt , 10 , 0.25 , Tools ", {"name": "Bolt", "qty": 10, "price": 0.25, "category": "tools"}),
    ("Nut,0,1,", {"name": "Nut", "qty": 0, "price": 1.0, "category": "general"}),
])
def test_parse_ok(parser, line, want):
    assert parser.parse_line(line) == want


@pytest.mark.parametrize("line", ["", "   ", "# a comment", "  # indented comment"])
def test_parse_skip(parser, line):
    assert parser.parse_line(line) is None


@pytest.mark.parametrize("line", ["a,1", "a,1,2,c,d", ",1,2", "a,x,2", "a,1.5,2", "a,-1,2", "a,1,abc", "a,1,-0.5", "a,1,nan", "a,1,inf"])
def test_parse_bad(parser, line):
    with pytest.raises(ValueError):
        parser.parse_line(line)


def test_store_add_new(store):
    it = store.add("Widget", 3, 2.5, "Tools")
    assert it == {"name": "Widget", "qty": 3, "price": 2.5, "category": "tools"}


def test_store_add_default_category(store):
    assert store.add("Widget", 3, 2.5)["category"] == "general"


def test_store_add_existing_merges(store):
    store.add("Widget", 3, 2.5, "tools")
    it = store.add("WIDGET", 2, 3.0, "other")
    assert it["qty"] == 5 and it["price"] == 3.0 and it["category"] == "tools" and it["name"] == "Widget"
    assert len(store.items()) == 1


@pytest.mark.parametrize("args", [("", 1, 1.0), ("a", -1, 1.0), ("a", 1.5, 1.0), ("a", 1, -1.0), ("a", 1, "x")])
def test_store_add_invalid(store, args):
    with pytest.raises(ValueError):
        store.add(*args)


def test_store_persists(storemod, tmp_path):
    p = str(tmp_path / "x.json")
    s = storemod.Store(p)
    s.add("A", 1, 1.0)
    assert [i["name"] for i in storemod.Store(p).items()] == ["A"]
    assert isinstance(json.load(open(p)), list)


def test_store_missing_file_empty(storemod, tmp_path):
    assert storemod.Store(str(tmp_path / "nope.json")).items() == []


@pytest.mark.parametrize("text", ["not json", '{"a": 1}'])
def test_store_corrupt(storemod, tmp_path, text):
    p = tmp_path / "bad.json"
    p.write_text(text)
    with pytest.raises(ValueError):
        storemod.Store(str(p))


def test_remove_some(store):
    store.add("A", 5, 1.0)
    assert store.remove("a", 2)["qty"] == 3
    assert store.get("A")["qty"] == 3


def test_remove_to_zero_keeps_item(store):
    store.add("A", 2, 1.0)
    assert store.remove("A", 2)["qty"] == 0
    assert store.get("A") is not None


def test_remove_whole(store):
    store.add("A", 4, 1.0)
    got = store.remove("A")
    assert got["qty"] == 4 and store.get("A") is None


def test_remove_too_many(store):
    store.add("A", 1, 1.0)
    with pytest.raises(ValueError):
        store.remove("A", 2)
    assert store.get("A")["qty"] == 1


@pytest.mark.parametrize("q", [0, -1, 1.5])
def test_remove_bad_qty(store, q):
    store.add("A", 3, 1.0)
    with pytest.raises(ValueError):
        store.remove("A", q)


def test_remove_unknown(store):
    with pytest.raises(KeyError):
        store.remove("ghost")


def test_items_sorted_and_copies(store):
    store.add("banana", 1, 1.0)
    store.add("Apple", 1, 1.0)
    store.add("cherry", 1, 1.0)
    items = store.items()
    assert [i["name"] for i in items] == ["Apple", "banana", "cherry"]
    items[0]["qty"] = 99
    assert store.get("Apple")["qty"] == 1
    g = store.get("apple")
    g["qty"] = 50
    assert store.get("apple")["qty"] == 1


def test_import_lines(store):
    added, errors = store.import_lines(["A,1,1.0", "", "# note", "B,x,1", "C,2,2.5,Food", "D,1"])
    assert added == 2
    assert [n for n, _ in errors] == [4, 6]
    assert all(isinstance(m, str) and m for _, m in errors)
    assert store.get("C")["category"] == "food"


def test_import_merges_duplicates(store):
    added, errors = store.import_lines(["A,1,1.0", "a,2,3.0"])
    assert (added, errors) == (2, [])
    assert store.get("A")["qty"] == 3


ITEMS = [
    {"name": "bolt", "qty": 2, "price": 0.5, "category": "hardware"},
    {"name": "Apple", "qty": 10, "price": 1.25, "category": "food"},
    {"name": "Anvil", "qty": 2, "price": 100.0, "category": "Hardware"},
    {"name": "Cheese", "qty": 5, "price": 4.1, "category": "food"},
    {"name": "Zip", "qty": 0, "price": 3.0, "category": "general"},
]


def test_low_stock_default(report):
    assert [i["name"] for i in report.low_stock(ITEMS)] == ["Zip", "Anvil", "bolt"]


def test_low_stock_threshold_is_strict(report):
    assert "Cheese" not in [i["name"] for i in report.low_stock(ITEMS, 5)]
    assert "Cheese" in [i["name"] for i in report.low_stock(ITEMS, 6)]


def test_low_stock_empty(report):
    assert report.low_stock([], 5) == []


def test_total_value(report):
    assert report.total_value(ITEMS) == 234.0  # 1 + 12.5 + 200 + 20.5 + 0
    assert report.total_value([]) == 0


def test_total_value_rounding(report):
    assert report.total_value([{"name": "x", "qty": 3, "price": 0.335, "category": "g"}]) == round(3 * 0.335, 2)


def test_by_category(report):
    got = report.by_category(ITEMS)
    assert list(got) == ["food", "general", "hardware"]
    assert got["hardware"] == {"items": 2, "units": 4, "value": 201.0}
    assert got["food"] == {"items": 2, "units": 15, "value": 33.0}
    assert got["general"] == {"items": 1, "units": 0, "value": 0.0}


def test_format_table(report):
    out = report.format_table([ITEMS[0], ITEMS[1]])
    assert out == "Name | Qty | Price | Category\nbolt | 2 | 0.50 | hardware\nApple | 10 | 1.25 | food"


def test_format_table_empty(report):
    assert report.format_table([]) == "(no items)"


def test_cli_add_and_list(run):
    assert run("add", "Widget", "3", "2.5", "--category", "Tools") == (0, "Added 3 x Widget\n", "")
    code, out, _ = run("list")
    assert code == 0 and out.strip() == "Name | Qty | Price | Category\nWidget | 3 | 2.50 | tools"


def test_cli_list_filter_sort(run):
    run("add", "b", "5", "1.0", "--category", "x")
    run("add", "a", "9", "0.5", "--category", "y")
    run("add", "c", "1", "9.0", "--category", "X")
    _, out, _ = run("list", "--category", "x", "--sort", "qty")
    assert [l.split(" | ")[0] for l in out.strip().splitlines()[1:]] == ["c", "b"]
    _, out, _ = run("list", "--sort", "price")
    assert [l.split(" | ")[0] for l in out.strip().splitlines()[1:]] == ["a", "b", "c"]


def test_cli_remove(run):
    run("add", "Widget", "5", "1")
    assert run("remove", "widget", "2")[:2] == (0, "Removed 2 x Widget\n")
    assert run("remove", "Widget")[:2] == (0, "Removed 3 x Widget\n")


def test_cli_report(run):
    run("add", "Bolt", "2", "0.5")
    run("add", "Anvil", "10", "100")
    code, out, _ = run("report")
    assert code == 0
    assert out.splitlines() == ["Items: 2", "Units: 12", "Total value: 1001.00", "Low stock (< 5): Bolt"]
    assert run("report", "--threshold", "1")[1].splitlines()[-1] == "Low stock (< 1): none"


def test_cli_import(run, tmp_path):
    f = tmp_path / "in.csv"
    f.write_text("A,1,1.0\nbad line\nB,2,2.0\n")
    code, out, _ = run("import", str(f))
    assert code == 1
    assert out.splitlines()[0] == "Imported 2 items"
    assert out.splitlines()[1].startswith("line 2: ")


def test_cli_import_clean(run, tmp_path):
    f = tmp_path / "in.csv"
    f.write_text("A,1,1.0\n")
    assert run("import", str(f))[:2] == (0, "Imported 1 items\n")


def test_cli_errors(run):
    code, out, err = run("remove", "ghost")
    assert code == 2 and err.startswith("error: ") and out == ""
    run("add", "A", "1", "1")
    code, _, err = run("remove", "A", "5")
    assert code == 2 and err.startswith("error: ")
    assert run("import", "/no/such/file.csv")[0] == 2


@pytest.mark.parametrize("argv", [["bogus"], [], ["add", "x"], ["add", "x", "y", "z"], ["list", "--sort", "nope"]])
def test_cli_usage_errors_return_2(cli, tmp_path, argv):
    assert cli.main(["--db", str(tmp_path / "d.json"), *argv]) == 2


def test_cli_negative_add_is_error(run):
    assert run("add", "A", "-1", "1")[0] == 2


def test_cli_module_entry_point(tmp_path):
    db = str(tmp_path / "e.json")
    import os
    env = {**os.environ, "PYTHONPATH": conftest.OUT}
    r = subprocess.run([sys.executable, "-m", "inventory.cli", "--db", db, "add", "A", "1", "2"], capture_output=True,
                       text=True, env=env, cwd=str(tmp_path))
    assert r.returncode == 0 and r.stdout == "Added 1 x A\n"
    r = subprocess.run([sys.executable, "-m", "inventory.cli", "--db", db, "remove", "zzz"], capture_output=True,
                       text=True, env=env, cwd=str(tmp_path))
    assert r.returncode == 2 and r.stderr.startswith("error: ")

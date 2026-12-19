import json
import os
import subprocess
import sys

import pytest

import conftest


@pytest.mark.parametrize("line,want", [
    ("Buy milk;2", {"title": "Buy milk", "priority": 2, "due": None, "tags": []}),
    (" Pay rent ; 1 ; 2025-03-01 ", {"title": "Pay rent", "priority": 1, "due": "2025-03-01", "tags": []}),
    ("X;5;;b, A,b,,", {"title": "X", "priority": 5, "due": None, "tags": ["a", "b"]}),
    ("Y;3;2024-02-29;Home", {"title": "Y", "priority": 3, "due": "2024-02-29", "tags": ["home"]}),
])
def test_parse_ok(parser, line, want):
    assert parser.parse_line(line) == want


@pytest.mark.parametrize("line", ["", "  ", "# x", "   # y"])
def test_parse_skip(parser, line):
    assert parser.parse_line(line) is None


@pytest.mark.parametrize("line", ["only title", "a;1;2025-01-01;t;extra", ";2", "a;x", "a;0", "a;6", "a;2.5", "a;1;2025-02-30",
                                  "a;1;2025-1-5", "a;1;tomorrow", "a;1;2025-13-01"])
def test_parse_bad(parser, line):
    with pytest.raises(ValueError):
        parser.parse_line(line)


def test_add_defaults(store):
    assert store.add("A") == {"id": 1, "title": "A", "priority": 3, "due": None, "tags": [], "done": False}


def test_add_full_and_ids(store):
    store.add("A")
    it = store.add(" B ", 1, "2025-05-05", ["Z", "a", "z"])
    assert it == {"id": 2, "title": "B", "priority": 1, "due": "2025-05-05", "tags": ["a", "z"], "done": False}


@pytest.mark.parametrize("kw", [dict(title=""), dict(title="  "), dict(title="a", priority=0), dict(title="a", priority=6),
                                dict(title="a", priority=2.0), dict(title="a", priority="2"), dict(title="a", due="2025-02-30")])
def test_add_invalid(store, kw):
    with pytest.raises(ValueError):
        store.add(**kw)
    assert store.items(include_done=True) == []


def test_ids_never_reused(storemod, tmp_path):
    p = str(tmp_path / "s.json")
    s = storemod.Store(p)
    s.add("a")
    s.add("b")
    s.delete(2)
    assert s.add("c")["id"] == 3
    s.delete(3)
    s2 = storemod.Store(p)
    assert s2.add("d")["id"] == 4


def test_persist_roundtrip(storemod, tmp_path):
    p = str(tmp_path / "s.json")
    s = storemod.Store(p)
    s.add("a", 2, "2025-01-01", ["t"])
    s.done(1)
    t = storemod.Store(p)
    assert t.get(1) == {"id": 1, "title": "a", "priority": 2, "due": "2025-01-01", "tags": ["t"], "done": True}


def test_missing_file(storemod, tmp_path):
    assert storemod.Store(str(tmp_path / "none.json")).items() == []


@pytest.mark.parametrize("text", ["nope", "[]", '{"items": []}'])
def test_corrupt_file(storemod, tmp_path, text):
    p = tmp_path / "b.json"
    p.write_text(text)
    with pytest.raises(ValueError):
        storemod.Store(str(p))


def test_done_and_idempotent(store):
    store.add("a")
    assert store.done(1)["done"] is True
    assert store.done(1)["done"] is True
    assert store.items() == []
    assert len(store.items(include_done=True)) == 1


def test_unknown_ids(store):
    with pytest.raises(KeyError):
        store.done(9)
    with pytest.raises(KeyError):
        store.delete(9)
    with pytest.raises(KeyError):
        store.edit(9, title="x")
    assert store.get(9) is None


def test_delete(store):
    store.add("a")
    assert store.delete(1)["title"] == "a"
    assert store.get(1) is None


def test_edit_fields(store):
    store.add("a", 3, "2025-01-01", ["x"])
    it = store.edit(1, title=" new ", priority=1, due=None, tags=["B", "a"])
    assert it["title"] == "new" and it["priority"] == 1 and it["due"] is None and it["tags"] == ["a", "b"]
    assert store.get(1) == it


@pytest.mark.parametrize("kw", [dict(color="red"), dict(priority=9), dict(title=""), dict(due="2025-99-99"), dict(done=True)])
def test_edit_invalid_changes_nothing(store, kw):
    store.add("a", 3)
    before = store.get(1)
    with pytest.raises(ValueError):
        store.edit(1, title="changed", **kw) if "title" not in kw else store.edit(1, **kw)
    assert store.get(1) == before


def test_items_sorted(store):
    store.add("p3-nodue", 3)
    store.add("p3-late", 3, "2025-06-01")
    store.add("p3-early", 3, "2025-01-01")
    store.add("p1", 1)
    store.add("p3-early-too", 3, "2025-01-01")
    assert [i["title"] for i in store.items()] == ["p1", "p3-early", "p3-early-too", "p3-late", "p3-nodue"]


def test_items_are_copies(store):
    store.add("a", tags=["x"])
    i = store.items()[0]
    i["title"] = "hacked"
    i["tags"].append("y")
    assert store.get(1)["title"] == "a" and store.get(1)["tags"] == ["x"]
    g = store.get(1)
    g["tags"].append("q")
    assert store.get(1)["tags"] == ["x"]


def test_import_lines(store):
    added, errors = store.import_lines(["a;1", "", "# c", "b;9", "c;2;2025-01-01;t", "d"])
    assert added == 2 and [n for n, _ in errors] == [4, 6]
    assert store.get(2)["tags"] == ["t"]


T = [
    {"id": 1, "title": "a", "priority": 1, "due": "2025-01-10", "tags": ["x", "y"], "done": False},
    {"id": 2, "title": "b", "priority": 3, "due": "2025-01-05", "tags": ["x"], "done": False},
    {"id": 3, "title": "c", "priority": 3, "due": "2025-01-05", "tags": [], "done": False},
    {"id": 4, "title": "d", "priority": 2, "due": "2024-12-01", "tags": ["x"], "done": True},
    {"id": 5, "title": "e", "priority": 3, "due": None, "tags": ["z"], "done": False},
]


def test_overdue(report):
    assert [i["id"] for i in report.overdue(T, "2025-01-11")] == [2, 3, 1]


def test_overdue_today_not_overdue(report):
    assert [i["id"] for i in report.overdue(T, "2025-01-05")] == []
    assert [i["id"] for i in report.overdue(T, "2025-01-06")] == [2, 3]


def test_summary(report):
    assert report.summary(T) == {"open": 4, "done": 1, "by_priority": {1: 1, 3: 3}}
    assert list(report.summary(T)["by_priority"]) == [1, 3]
    assert report.summary([]) == {"open": 0, "done": 0, "by_priority": {}}


def test_by_tag(report):
    got = report.by_tag(T)
    assert got == {"x": 2, "y": 1, "z": 1} and list(got) == ["x", "y", "z"]


def test_format_list(report):
    assert report.format_list(T[:2]) == "[ ] 1 P1 a (due 2025-01-10) #x #y\n[ ] 2 P3 b (due 2025-01-05) #x"
    assert report.format_list([T[3], T[4]]) == "[x] 4 P2 d (due 2024-12-01) #x\n[ ] 5 P3 e #z"
    assert report.format_list([T[2]]) == "[ ] 3 P3 c (due 2025-01-05)"


def test_format_list_empty(report):
    assert report.format_list([]) == "(nothing to do)"


def test_cli_add_list(run):
    assert run("add", "Buy milk", "--priority", "2", "--due", "2025-01-02", "--tag", "Home", "--tag", "shop")[:2] == (0, "Added #1: Buy milk\n")
    run("add", "Other")
    code, out, _ = run("list")
    assert code == 0
    assert out.splitlines() == ["[ ] 1 P2 Buy milk (due 2025-01-02) #home #shop", "[ ] 2 P3 Other"]


def test_cli_done_list_all(run):
    run("add", "A")
    run("add", "B", "--priority", "1")
    assert run("done", "2")[:2] == (0, "Done #2\n")
    assert run("list")[1].splitlines() == ["[ ] 1 P3 A"]
    assert run("list", "--all")[1].splitlines() == ["[x] 2 P1 B", "[ ] 1 P3 A"]


def test_cli_list_tag(run):
    run("add", "A", "--tag", "x")
    run("add", "B", "--tag", "y")
    assert run("list", "--tag", "X")[1].splitlines() == ["[ ] 1 P3 A #x"]
    assert run("list", "--tag", "nope")[1] == "(nothing to do)\n"


def test_cli_overdue(run):
    run("add", "Late", "--due", "2025-01-01")
    run("add", "Fine", "--due", "2025-02-01")
    assert run("overdue", "--today", "2025-01-15")[1] == "[ ] 1 P3 Late (due 2025-01-01)\n"
    assert run("overdue", "--today", "2024-01-01")[1] == "(nothing overdue)\n"
    assert run("overdue", "--today", "bad")[0] == 2


def test_cli_summary(run):
    run("add", "A", "--priority", "1")
    run("add", "B")
    run("add", "C")
    run("done", "3")
    assert run("summary")[1].splitlines() == ["Open: 2", "Done: 1", "By priority: P1=1, P3=1"]


def test_cli_summary_empty(run):
    assert run("summary")[1].splitlines() == ["Open: 0", "Done: 0", "By priority: none"]


def test_cli_import(run, tmp_path):
    f = tmp_path / "t.txt"
    f.write_text("a;1\nbad\nb;2;2025-01-01\n")
    code, out, _ = run("import", str(f))
    assert code == 1 and out.splitlines()[0] == "Imported 2 tasks" and out.splitlines()[1].startswith("line 2: ")
    g = tmp_path / "ok.txt"
    g.write_text("c;1\n")
    assert run("import", str(g))[:2] == (0, "Imported 1 tasks\n")


def test_cli_errors(run):
    for argv in (["done", "7"], ["add", ""], ["add", "x", "--priority", "9"], ["add", "x", "--due", "2025-02-30"], ["import", "/no/file"]):
        code, out, err = run(*argv)
        assert code == 2 and err.startswith("error: ") and out == "", argv


@pytest.mark.parametrize("argv", [["bogus"], [], ["done"], ["done", "abc"], ["overdue"]])
def test_cli_usage_errors_return_2(cli, tmp_path, argv):
    assert cli.main(["--db", str(tmp_path / "d.json"), *argv]) == 2


def test_cli_module_entry_point(tmp_path):
    env = {**os.environ, "PYTHONPATH": conftest.OUT}
    db = str(tmp_path / "e.json")
    r = subprocess.run([sys.executable, "-m", "todo.cli", "--db", db, "add", "A"], capture_output=True, text=True, env=env, cwd=str(tmp_path))
    assert r.returncode == 0 and r.stdout == "Added #1: A\n"
    r = subprocess.run([sys.executable, "-m", "todo.cli", "--db", db, "done", "5"], capture_output=True, text=True, env=env, cwd=str(tmp_path))
    assert r.returncode == 2 and r.stderr.startswith("error: ")

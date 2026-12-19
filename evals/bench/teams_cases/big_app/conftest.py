import datetime as dt
import importlib
import os
import sys

import pytest

OUT = os.environ["TEAMS_OUT"]
if OUT not in sys.path:
    sys.path.insert(0, OUT)
D = dt.date


def mod(name):
    return importlib.import_module(f"library.{name}")


@pytest.fixture
def lib(tmp_path):
    st = mod("storage")
    lb = st.Library(str(tmp_path / "lib.json"))
    lb.add_book("978-3-16-148410-0", "Alpha Book", "ann lee", 2, 1999, ["x"])
    lb.add_book("9780306406157", "Beta Book", "bob o'neil", 1, 2005, ["y", "x"])
    lb.add_book("9780470059029", "Gamma", "cy young", 1)
    lb.add_member("M00001", "pat standard", "Pat@Example.com")
    lb.add_member("M00002", "sam premium", "sam@example.org", "premium")
    lb.add_member("M00003", "stu student", "stu@example.org", "student")
    return lb


@pytest.fixture
def run(tmp_path, capsys):
    cli = mod("cli")
    db = str(tmp_path / "cli.json")

    def go(*argv, today="2025-03-10"):
        code = cli.main(["--db", db, "--today", today, *argv])
        c = capsys.readouterr()
        return code, c.out, c.err
    return go


ISBN1, ISBN2, ISBN3 = "9783161484100", "9780306406157", "9780470059029"

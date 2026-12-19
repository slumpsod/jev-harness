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
    return importlib.import_module(f"rentals.{name}")


@pytest.fixture
def shop(tmp_path):
    sh = mod("storage").Shop(str(tmp_path / "shop.json"))
    sh.add_item("DRL-001", "cordless drill", "power", 10.0, 2, ["cordless", "Drill"])
    sh.add_item("SAW-002", "hand saw", "hand", 4.0, 1, ["wood"])
    sh.add_item("LAD-003", "ladder 3m", "ladder", 8.5, 3)
    sh.add_customer("C0001", "pat regular", "555 123 4567")
    sh.add_customer("C0002", "gil gold", "+44 20 7946 0958", "gold")
    return sh


@pytest.fixture
def run(tmp_path, capsys):
    cli = mod("cli")
    db = str(tmp_path / "cli.json")

    def go(*argv, today="2025-03-10"):
        code = cli.main(["--db", db, "--today", today, *argv])
        c = capsys.readouterr()
        return code, c.out, c.err
    return go



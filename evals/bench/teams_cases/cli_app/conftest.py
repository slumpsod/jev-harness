import importlib
import os
import sys

import pytest

OUT = os.environ["TEAMS_OUT"]
if OUT not in sys.path:
    sys.path.insert(0, OUT)
PKG = "inventory"


def _mod(name):
    return importlib.import_module(f"{PKG}.{name}")


@pytest.fixture
def parser():
    return _mod("parser")


@pytest.fixture
def storemod():
    return _mod("store")


@pytest.fixture
def report():
    return _mod("report")


@pytest.fixture
def cli():
    return _mod("cli")


@pytest.fixture
def store(storemod, tmp_path):
    return storemod.Store(str(tmp_path / "db.json"))


@pytest.fixture
def run(cli, tmp_path, capsys):
    db = str(tmp_path / "db.json")

    def go(*argv):
        code = cli.main(["--db", db, *argv])
        cap = capsys.readouterr()
        return code, cap.out, cap.err
    return go

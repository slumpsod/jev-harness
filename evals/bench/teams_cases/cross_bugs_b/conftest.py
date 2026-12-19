import importlib
import os
import sys

import pytest

OUT = os.environ["TEAMS_OUT"]
if OUT not in sys.path:
    sys.path.insert(0, OUT)


def _m(name):
    return importlib.import_module(f"shipping.{name}")


@pytest.fixture
def weights():
    return _m("weights")


@pytest.fixture
def parser():
    return _m("parser")


@pytest.fixture
def pricing():
    return _m("pricing")


@pytest.fixture
def stock():
    return _m("stock")


@pytest.fixture
def invoice():
    return _m("invoice")

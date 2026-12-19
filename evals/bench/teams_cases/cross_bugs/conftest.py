import importlib
import os
import sys

import pytest

OUT = os.environ["TEAMS_OUT"]
if OUT not in sys.path:
    sys.path.insert(0, OUT)


def _m(name):
    return importlib.import_module(f"metrics.{name}")


@pytest.fixture
def units():
    return _m("units")


@pytest.fixture
def collector():
    return _m("collector")


@pytest.fixture
def aggregate():
    return _m("aggregate")


@pytest.fixture
def alerts():
    return _m("alerts")


@pytest.fixture
def report():
    return _m("report")


@pytest.fixture
def pipeline():
    return _m("pipeline")

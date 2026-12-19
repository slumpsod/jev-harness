import importlib
import os
import sys

import pytest

OUT = os.environ["TEAMS_OUT"]
if OUT not in sys.path:
    sys.path.insert(0, OUT)


@pytest.fixture
def m():
    return importlib.import_module("datekit")

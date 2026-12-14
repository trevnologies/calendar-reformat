import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "calendar_reformat", ROOT / "calendar-reformat.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def cr():
    return _load_module()


@pytest.fixture(scope="session")
def fixtures_dir():
    return FIXTURES

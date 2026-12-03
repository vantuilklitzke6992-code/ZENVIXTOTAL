import atexit
import os
import sys
import tempfile
from pathlib import Path

import pytest

_ORIGINAL_APP_ENV = os.environ.get("APP_ENV")
_ORIGINAL_DATABASE_BACKEND = os.environ.get("DATABASE_BACKEND")
os.environ["APP_ENV"] = "test"
os.environ["DATABASE_BACKEND"] = "sqlite"

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import utils.db as db_module

_test_database_fd, _test_database_name = tempfile.mkstemp(
    prefix="zenvix-tests-", suffix=".db", dir=PROJECT_ROOT
)
os.close(_test_database_fd)
test_database_path = Path(_test_database_name)
db_module.DATABASE_PATH = str(test_database_path)


def _remove_test_database():
    try:
        test_database_path.unlink(missing_ok=True)
    except OSError:
        pass


atexit.register(_remove_test_database)


def pytest_sessionfinish(session, exitstatus):
    _remove_test_database()


def pytest_unconfigure(config):
    if _ORIGINAL_APP_ENV is None:
        os.environ.pop("APP_ENV", None)
    else:
        os.environ["APP_ENV"] = _ORIGINAL_APP_ENV

    if _ORIGINAL_DATABASE_BACKEND is None:
        os.environ.pop("DATABASE_BACKEND", None)
    else:
        os.environ["DATABASE_BACKEND"] = _ORIGINAL_DATABASE_BACKEND


@pytest.fixture(autouse=True)
def isolate_database_environment(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_BACKEND", "sqlite")

import os
import shutil
import sys
import uuid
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

_ORIGINAL_DATABASE_PATH = db_module.DATABASE_PATH
_TEST_TEMP_PARENT = Path(__file__).resolve().parent
_TEST_TEMP_PREFIX = ".zenvix-pytest-"
_test_database_dir = _TEST_TEMP_PARENT / f"{_TEST_TEMP_PREFIX}{uuid.uuid4().hex}"
_test_database_dir.mkdir(exist_ok=False)
_test_database_dir = _test_database_dir.resolve()
test_database_path = (_test_database_dir / "test.sqlite3").resolve()
db_module.DATABASE_PATH = str(test_database_path)


def _report_cleanup_failure(directory, error):
    paths = [directory, test_database_path]
    try:
        pending = [directory]
        while pending:
            current = pending.pop()
            with os.scandir(current) as entries:
                for entry in entries:
                    entry_path = Path(entry.path)
                    paths.append(entry_path)
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(entry_path)
    except OSError as listing_error:
        listing_note = f" Conteudo nao listavel: {listing_error}."
    else:
        listing_note = ""

    unique_paths = list(dict.fromkeys(str(path) for path in paths))
    sys.stderr.write(
        "[pytest-temp-cleanup] Falha ao remover o diretorio temporario "
        f"{directory}: {error}.{listing_note} Caminhos preservados ou "
        f"esperados: {', '.join(unique_paths)}\n"
    )
    sys.stderr.flush()


def _report_unsafe_cleanup_target(directory):
    sys.stderr.write(
        "[pytest-temp-cleanup] Recusa a remocao de caminho nao pertencente "
        f"a fixture: {directory}\n"
    )
    sys.stderr.flush()


def _remove_owned_test_directory(directory, remove_tree=None):
    directory = Path(directory).absolute()
    remove_tree = remove_tree or shutil.rmtree
    if (
        directory.name.startswith(_TEST_TEMP_PREFIX)
        and directory.parent.resolve() == _TEST_TEMP_PARENT
        and not directory.is_symlink()
    ):
        try:
            remove_tree(directory)
        except FileNotFoundError:
            return True
        except OSError as error:
            _report_cleanup_failure(directory, error)
            return False
        return not directory.exists()

    _report_unsafe_cleanup_target(directory)
    return False


_test_database_cleanup_done = False


def pytest_sessionfinish(session, exitstatus):
    global _test_database_cleanup_done
    if _test_database_cleanup_done:
        return
    _test_database_cleanup_done = True
    _remove_owned_test_directory(_test_database_dir)


def pytest_configure(config):
    # Pytest's tmp_path fixtures must use the same verified, session-owned root.
    config.option.basetemp = str(_test_database_dir / "pytest-tmp")


def pytest_unconfigure(config):
    db_module.DATABASE_PATH = _ORIGINAL_DATABASE_PATH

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


@pytest.fixture
def test_temp_directory_tools():
    def create_directory():
        path = _TEST_TEMP_PARENT / f"{_TEST_TEMP_PREFIX}{uuid.uuid4().hex}"
        path.mkdir(exist_ok=False)
        return path.resolve()

    return create_directory, _remove_owned_test_directory

import sqlite3
from pathlib import Path

import app as app_module
import utils.db as db_module
from utils.db import get_db


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _test_database_path():
    return Path(db_module.DATABASE_PATH).resolve()


def test_test_database_uses_owned_isolated_absolute_path():
    path = _test_database_path()
    assert path.is_absolute()
    assert path.parent.is_relative_to(PROJECT_ROOT / "tests")
    assert path.parent.name.startswith(".zenvix-pytest-")
    assert path.parent.is_dir()
    assert path != (PROJECT_ROOT / "database.db").resolve()


def test_test_database_opens_and_accepts_queries():
    with app_module.app.app_context():
        db = get_db()
        row = db.execute("SELECT 1 AS value").fetchone()
        database_row = db.execute("PRAGMA database_list").fetchone()

    assert row["value"] == 1
    assert Path(database_row["file"]).resolve() == _test_database_path()
    assert _test_database_path().is_file()


def test_owned_temporary_directory_is_removed_normally(
    test_temp_directory_tools,
):
    create_directory, remove_directory = test_temp_directory_tools
    directory = create_directory()
    marker = directory / "marker.txt"
    marker.write_text("fixture-owned", encoding="utf-8")

    assert remove_directory(directory)
    assert not directory.exists()


def test_cleanup_failure_is_reported_and_preserves_files(
    test_temp_directory_tools, capsys,
):
    create_directory, remove_directory = test_temp_directory_tools
    directory = create_directory()
    marker = directory / "marker.txt"
    marker.write_text("must remain during failure", encoding="utf-8")

    def deny_removal(_path):
        raise PermissionError("simulated access denial")

    try:
        assert not remove_directory(directory, remove_tree=deny_removal)
        assert marker.is_file()
        error_output = capsys.readouterr().err
        assert str(directory) in error_output
        assert str(marker) in error_output
    finally:
        assert remove_directory(directory)


def test_sqlite_connection_closes_after_app_context():
    with app_module.app.app_context():
        connection = get_db()

    try:
        connection.execute("SELECT 1")
    except sqlite3.ProgrammingError:
        pass
    else:
        raise AssertionError("A conexão SQLite permaneceu aberta após o contexto.")

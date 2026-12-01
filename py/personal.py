"""Persistent overrides shared by this ComfyUI installation, keyed by source dictionary."""
import sqlite3
from contextlib import contextmanager, closing
from pathlib import Path

import folder_paths


def database_path():
    return Path(folder_paths.get_user_directory()) / "yp-tagforge-plus" / "translations.sqlite3"


@contextmanager
def database():
    path = database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE IF NOT EXISTS edits (dictionary TEXT, tag TEXT, translation TEXT, "
                     "PRIMARY KEY(dictionary, tag))")
        yield conn


def overrides(filename):
    if not database_path().is_file():
        return {}
    with database() as conn:
        return dict(conn.execute("SELECT tag,translation FROM edits WHERE dictionary=? ORDER BY tag", (filename,)))


def edit(filename, tag, translation):
    with database() as conn:
        if translation is None:
            conn.execute("DELETE FROM edits WHERE dictionary=? AND tag=?", (filename, tag))
        else:
            conn.execute("INSERT OR REPLACE INTO edits VALUES (?,?,?)", (filename, tag, translation))

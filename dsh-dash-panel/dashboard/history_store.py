"""Per-workspace uploads and last report pointers. No data in the plugin directory."""
from contextlib import contextmanager, closing
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
from uuid import uuid4


@contextmanager
def database():
    path = Path(os.environ["ACMI_HISTORY_DB"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA secure_delete=ON")
        db.execute("PRAGMA auto_vacuum=FULL")
        db.execute("""CREATE TABLE IF NOT EXISTS uploads (
            id TEXT PRIMARY KEY, filename TEXT NOT NULL, uploaded_at TEXT NOT NULL,
            content BLOB NOT NULL, source TEXT)""")
        db.execute("CREATE TABLE IF NOT EXISTS reports (session TEXT PRIMARY KEY, upload TEXT)")
        yield db


def save(filename, raw):
    entry = dict(id=uuid4().hex, filename=filename,
                 uploaded_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"))
    with database() as db:
        db.execute("INSERT INTO uploads VALUES (:id,:filename,:uploaded_at,:content,:source)",
                   dict(entry, content=raw, source=None))
    return entry


def entries():
    with database() as db:
        return [dict(row) for row in db.execute(
            "SELECT id,filename,uploaded_at FROM uploads ORDER BY rowid DESC")]


def remember(session, ident):
    with database() as db:
        return db.execute("INSERT OR REPLACE INTO reports SELECT ?,id FROM uploads WHERE id=?",
                          (session, ident)).rowcount


def previous(session):
    with database() as db:
        row = db.execute("SELECT upload FROM reports WHERE session=?", (session,)).fetchone()
        return row[0] if row else None


def read(entry_id):
    with database() as db:
        return db.execute("SELECT * FROM uploads WHERE id=?", (entry_id,)).fetchone()


def delete(entry_id):
    with database() as db:
        db.execute("DELETE FROM reports WHERE upload=?", (entry_id,))
        return db.execute("DELETE FROM uploads WHERE id=?", (entry_id,)).rowcount

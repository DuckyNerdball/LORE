"""The reader's own preferences kept on the server.

One so far: whether a newly added book is processed at once (`users.auto_process`).
NULL means they have not chosen: nothing starts by itself, and the app asks when
they first set a book up.
"""
from __future__ import annotations

import sqlite3

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lore.central.models import ServerSetting, User

# Set once a local library's earlier behaviour has been carried over (below).
LOCAL_ADOPTED = "reader_first_local"


def auto_process(session: Session, user_id: str) -> bool | None:
    return session.scalar(sa.select(User.auto_process).where(User.id == user_id))


def set_auto_process(session: Session, user_id: str, on: bool) -> None:
    session.execute(sa.update(User).where(User.id == user_id).values(auto_process=on))


def adopt_local_library(session: Session, user_id: str, library_db) -> None:
    """Local mode has no accounts to migrate, so this runs once, the first
    time the web app asks: a library that was already processing its books
    goes on doing so; a fresh one starts with the choice unmade."""
    if session.get(ServerSetting, LOCAL_ADOPTED) is not None:
        return
    if _has_processed(library_db):
        set_auto_process(session, user_id, True)
    session.add(ServerSetting(key=LOCAL_ADOPTED, value={}))


def _has_processed(path) -> bool:
    if not path.is_file():
        return False
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return conn.execute("SELECT 1 FROM books WHERE status = 'graphed'"
                            " UNION ALL SELECT 1 FROM book_jobs LIMIT 1").fetchone() is not None
    except sqlite3.Error:  # no tables yet: nothing was processed
        return False
    finally:
        conn.close()

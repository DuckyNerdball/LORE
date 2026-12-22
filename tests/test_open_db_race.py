"""A new library's first requests arrive together: one creates it, the others
wait, none fails."""
from __future__ import annotations

import threading
from pathlib import Path

from lore.db.sqlite import MIGRATIONS, open_db, schema_version


def test_opening_a_new_library_from_many_threads_at_once(tmp_path: Path) -> None:
    errors: list[BaseException] = []
    for attempt in range(5):
        path = tmp_path / str(attempt) / "lore.db"
        start = threading.Barrier(6)

        def open_once() -> None:
            start.wait()
            try:
                conn = open_db(path)
                assert schema_version(conn) == MIGRATIONS[-1][0]
                conn.close()
            except BaseException as exc:  # noqa: BLE001 - reported below
                errors.append(exc)

        threads = [threading.Thread(target=open_once) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    assert errors == []

"""SQLite catalog/job store with a linear, idempotent migration runner."""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

MIGRATIONS: list[tuple[int, list[str]]] = [
    (
        1,
        [
            """
            CREATE TABLE books (
                id         TEXT PRIMARY KEY,          -- content hash of source file
                title      TEXT NOT NULL,
                author     TEXT,
                source     TEXT NOT NULL DEFAULT 'upload',
                file_path  TEXT NOT NULL,
                status     TEXT NOT NULL DEFAULT 'registered',
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """,
            """
            CREATE TABLE jobs (
                id         INTEGER PRIMARY KEY,
                kind       TEXT NOT NULL,
                book_id    TEXT REFERENCES books(id),
                state      TEXT NOT NULL DEFAULT 'queued',
                detail     TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """,
            """
            CREATE TABLE quota_ledger (
                id               INTEGER PRIMARY KEY,
                run_ref          TEXT NOT NULL,
                gpu_hours_est    REAL NOT NULL,
                gpu_hours_actual REAL,
                week             TEXT NOT NULL,       -- ISO week, e.g. 2026-W34
                created_at       TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """,
        ],
    ),
    (
        2,
        [
            """
            CREATE TABLE chunks (
                id          TEXT PRIMARY KEY,
                book_id     TEXT NOT NULL REFERENCES books(id),
                chapter_seq INTEGER NOT NULL,
                scene_seq   INTEGER NOT NULL,
                seq         INTEGER NOT NULL,
                text        TEXT NOT NULL,
                created_at  TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """,
            "CREATE INDEX idx_chunks_book ON chunks(book_id)",
        ],
    ),
    (3, ["ALTER TABLE jobs ADD COLUMN error TEXT"]),
    (
        4,
        [
            """
            CREATE TABLE gemini_ledger (
                id    INTEGER PRIMARY KEY,
                day   TEXT NOT NULL,        -- local date, e.g. 2026-09-24
                model TEXT NOT NULL,        -- gemini-3.5-flash-lite
                count INTEGER NOT NULL DEFAULT 0
            )
            """,
            "CREATE UNIQUE INDEX idx_gemini_ledger_day_model"
            " ON gemini_ledger(day, model)",
        ],
    ),
    # Story position (2026-10-28): which series a book belongs to and where.
    # Both optional; two books are ordered only when both are set.
    (
        5,
        [
            "ALTER TABLE books ADD COLUMN series TEXT",
            "ALTER TABLE books ADD COLUMN series_index REAL",
        ],
    ),
    # Resumable processing (2026-10-28): one row per book saying where its
    # processing stands. Times are ISO-8601 UTC strings.
    (
        6,
        [
            """
            CREATE TABLE book_jobs (
                book_id        TEXT PRIMARY KEY REFERENCES books(id),
                stage          TEXT NOT NULL,
                state          TEXT NOT NULL,     -- running, waiting_quota, failed, done, idle
                done_items     INTEGER NOT NULL DEFAULT 0,
                total_items    INTEGER NOT NULL DEFAULT 0,
                stopped_reason TEXT,
                resumable_at   TEXT,              -- set only when waiting_quota
                updated_at     TEXT NOT NULL
            )
            """,
        ],
    ),
    # Disambiguation answers saved but not yet applied by a reload.
    (7, ["ALTER TABLE book_jobs ADD COLUMN needs_reload INTEGER NOT NULL DEFAULT 0"]),
    # Story beats (2026-10-28): quote-anchored moments per chapter part, and
    # the entity names each involves (entity_id is filled in by relink).
    (
        8,
        [
            """
            CREATE TABLE beats (
                id          TEXT PRIMARY KEY,
                book_id     TEXT NOT NULL REFERENCES books(id),
                chapter_seq INTEGER NOT NULL,
                part        INTEGER NOT NULL DEFAULT 0,
                chunk_id    TEXT NOT NULL,
                kind        TEXT NOT NULL,
                text        TEXT NOT NULL,
                quote       TEXT NOT NULL,
                created_at  TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """,
            "CREATE INDEX idx_beats_part ON beats(book_id, chapter_seq, part)",
            """
            CREATE TABLE beat_entities (
                beat_id   TEXT NOT NULL REFERENCES beats(id) ON DELETE CASCADE,
                position  INTEGER NOT NULL,
                name      TEXT NOT NULL,
                entity_id TEXT,
                PRIMARY KEY (beat_id, position)
            )
            """,
            "CREATE INDEX idx_beat_entities_entity ON beat_entities(entity_id)",
            "CREATE INDEX idx_beat_entities_name ON beat_entities(name)",
        ],
    ),
    # Worlds (2026-10-29): a world is the unit an entity may be shared
    # within. Backfill: one world per distinct series, one per series-less
    # book named after it (suffixed with the book id when the title is
    # already a world's name, or another series-less book has it too).
    # world_id stays nullable in the table (SQLite cannot add NOT NULL
    # without a default); ingest_book always sets it.
    (
        9,
        [
            """
            CREATE TABLE worlds (
                id         INTEGER PRIMARY KEY,
                name       TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """,
            "ALTER TABLE books ADD COLUMN world_id INTEGER REFERENCES worlds(id)",
            "CREATE INDEX idx_books_world ON books(world_id)",
            # Series group by one collation: trimmed and case-folded, the
            # same as worlds.suggest_world. The world takes the spelling of
            # the series' first book.
            "INSERT INTO worlds (name) SELECT name FROM ("
            "SELECT trim(series) AS name, MIN(rowid) AS first_row FROM books"
            " WHERE series IS NOT NULL AND trim(series) <> ''"
            " GROUP BY lower(trim(series))) ORDER BY lower(name)",
            "UPDATE books SET world_id = (SELECT w.id FROM worlds w"
            " WHERE lower(w.name) = lower(trim(books.series)))"
            " WHERE series IS NOT NULL AND trim(series) <> ''",
            "INSERT INTO worlds (name) SELECT CASE WHEN EXISTS"
            " (SELECT 1 FROM worlds w WHERE lower(w.name) = lower(b.title))"
            " OR EXISTS (SELECT 1 FROM books b2 WHERE b2.world_id IS NULL"
            " AND lower(b2.title) = lower(b.title) AND b2.rowid < b.rowid)"
            " THEN b.title || ' (' || substr(b.id, 1, 8) || ')' ELSE b.title END"
            " FROM books b WHERE b.world_id IS NULL ORDER BY b.rowid",
            "UPDATE books SET world_id = COALESCE("
            "(SELECT w.id FROM worlds w WHERE w.name = books.title || ' (' || substr(books.id, 1, 8) || ')'),"
            " (SELECT w.id FROM worlds w WHERE w.name = books.title))"
            " WHERE world_id IS NULL",
        ],
    ),
    # Where an unfinished move is going: Continue (web or CLI) needs the
    # target world to rerun `remove`/`reassign`. Cleared when the job is done.
    (10, ["ALTER TABLE book_jobs ADD COLUMN move_world_id INTEGER"]),
    # One-time reconcile marker: a library graphed before worlds may have an
    # entity fused across books that migration 9 put in different worlds.
    # `worlds.ensure_reconciled` merges those worlds at the first graph open
    # and writes the single row.
    (
        11,
        [
            """
            CREATE TABLE world_reconcile (
                id      INTEGER PRIMARY KEY CHECK (id = 1),
                done_at TEXT NOT NULL DEFAULT (datetime('now')),
                merged  INTEGER NOT NULL DEFAULT 0
            )
            """,
        ],
    ),
    # Codex (2026-10-30): quote-verified profiles of significant entities,
    # built at ingest per world. `codex_summaries` has one row per entity (the
    # hashes say what the entry was built from); `codex_entries` its statements,
    # each pinned to the chunk that holds its quote. Entity ids are filled in
    # by the build and moved by `codex.store.relink` when the resolver merges.
    (
        12,
        [
            """
            CREATE TABLE codex_summaries (
                entity_id     TEXT PRIMARY KEY,
                world_id      INTEGER NOT NULL,
                name          TEXT NOT NULL,
                kind          TEXT NOT NULL,
                summary       TEXT NOT NULL,
                prompt_hash   TEXT NOT NULL,
                evidence_hash TEXT NOT NULL,
                created_at    TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """,
            "CREATE INDEX idx_codex_summaries_world ON codex_summaries(world_id)",
            """
            CREATE TABLE codex_entries (
                id        TEXT PRIMARY KEY,
                entity_id TEXT NOT NULL,
                world_id  INTEGER NOT NULL,
                aspect    TEXT NOT NULL,
                position  INTEGER NOT NULL,
                statement TEXT NOT NULL,
                quote     TEXT NOT NULL,
                chunk_id  TEXT NOT NULL,
                UNIQUE (entity_id, position)
            )
            """,
            "CREATE INDEX idx_codex_entries_entity ON codex_entries(entity_id)",
            "CREATE INDEX idx_codex_entries_world ON codex_entries(world_id)",
        ],
    ),
    # Reading position (2026-11-04): where a reader is in a world, so every
    # read stays within what they have read. `chapter` is the last chapter
    # finished in `book_id`; `read_books` (JSON list of book ids) are the
    # books of unknown order the reader says they have read. Off by default.
    (
        13,
        [
            """
            CREATE TABLE reading_positions (
                world_id   INTEGER PRIMARY KEY REFERENCES worlds(id) ON DELETE CASCADE,
                book_id    TEXT REFERENCES books(id) ON DELETE SET NULL,
                chapter    INTEGER NOT NULL DEFAULT 0,
                read_books TEXT NOT NULL DEFAULT '[]',
                enabled    INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """,
        ],
    ),
    # Story matter (2026-11-04): each raw section of a book (`chapter_seq`)
    # classified at ingest (lore/ingest/matter.py) as front matter, story or
    # back matter, with the heading's short name. Extraction and beats read
    # only story sections; the reading position numbers only those. A book
    # with no rows here (ingested before this) is all story until
    # `lore repair matter` classifies it.
    (
        14,
        [
            """
            CREATE TABLE sections (
                book_id     TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
                chapter_seq INTEGER NOT NULL,
                matter      TEXT NOT NULL,             -- front, story, back
                reason      TEXT NOT NULL DEFAULT '',  -- why it is not story
                heading     TEXT,
                PRIMARY KEY (book_id, chapter_seq)
            )
            """,
        ],
    ),
    # Entity intros (2026-11-04): the short, spoiler-safe introduction a
    # profile shows under a reading position (lore/codex/intro.py), cached per
    # (entity, world, hash of what the model was shown, prompt hash).
    (
        15,
        [
            """
            CREATE TABLE entity_intros (
                entity_id   TEXT NOT NULL,
                world_id    INTEGER NOT NULL,
                scope_hash  TEXT NOT NULL,
                prompt_hash TEXT NOT NULL,
                intro       TEXT NOT NULL,
                model       TEXT,
                created_at  TEXT NOT NULL DEFAULT (datetime('now')),
                PRIMARY KEY (entity_id, world_id, scope_hash, prompt_hash)
            )
            """,
        ],
    ),
    # Which provider a book's processing runs on (2026-11-07): the Library
    # row says it ("Reading passages · Claude"); set at each run's start.
    (16, ["ALTER TABLE book_jobs ADD COLUMN provider TEXT"]),
    # The step list's time estimates (2026-11-07, lore/orchestrator/plan.py):
    # when the current stage started reporting and from which count, and the
    # seconds per chunk each completed stage took, per provider and model.
    (
        17,
        [
            "ALTER TABLE book_jobs ADD COLUMN stage_started_at TEXT",
            "ALTER TABLE book_jobs ADD COLUMN stage_base INTEGER",
            """
            CREATE TABLE stage_timings (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                stage       TEXT NOT NULL,
                provider    TEXT,
                model       TEXT,
                seconds     REAL NOT NULL,
                chunks      REAL NOT NULL,
                recorded_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """,
            "CREATE INDEX idx_stage_timings_stage ON stage_timings(stage, provider, model)",
        ],
    ),
    # Reading progress (2026-11-09): a world's position becomes a progress
    # list, each book finished (the default), in progress up to a chapter, or
    # not started; `progress` is JSON {"reading": {book: chapter_seq},
    # "unread": [book]} (lore/reading_position.py). Each existing position is
    # converted to the list that shows exactly what it showed; one that was
    # off showed everything, so its books are all finished.
    (
        18,
        [
            "ALTER TABLE reading_positions ADD COLUMN progress TEXT",
            lambda conn: _migrate_reading_progress(conn),
        ],
    ),
    # Processing reliability (2026-11-16): how many short pauses in a row
    # (Gemini unreachable, or its per-minute limit) a book has had with no
    # progress between them. Each waits longer before LORE resumes it on its
    # own; after too many the book waits for Continue (pipeline.py).
    (19, ["ALTER TABLE book_jobs ADD COLUMN retries INTEGER NOT NULL DEFAULT 0"]),
    # KOReader progress sync (2026-11-27, lore/kosync): where each chapter
    # starts in the source file (`kind` 'spine': the 1-based spine item of an
    # EPUB; 'page': the 1-based page of a PDF), recorded at ingest so a
    # synced position maps to a chapter (a book ingested before this falls
    # back to the synced percentage). `book_kosync`: each book's KOReader
    # document ids, worked out from the original upload (`partial_md5`;
    # `filename_md5` from the uploaded file's name), whether the reader's
    # sync server has it (`status`), and the last server position applied.
    (
        20,
        [
            """
            CREATE TABLE chapter_anchors (
                book_id     TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
                chapter_seq INTEGER NOT NULL,
                kind        TEXT NOT NULL,       -- spine, page
                start       INTEGER NOT NULL,
                PRIMARY KEY (book_id, chapter_seq)
            )
            """,
            """
            CREATE TABLE book_kosync (
                book_id        TEXT PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
                partial_md5    TEXT,
                filename       TEXT,              -- the uploaded file's name, when known
                filename_md5   TEXT,
                hashed_at      TEXT,
                status         TEXT NOT NULL DEFAULT 'unchecked',
                checked_at     TEXT,
                server_ts      INTEGER,           -- the last server timestamp applied
                percentage     REAL,
                progress       TEXT,
                device         TEXT,
                applied_at     TEXT,              -- when a sync last moved the position
                manual_at      TEXT,              -- when the reader last set it in LORE
                error          TEXT
            )
            """,
        ],
    ),
    # The calibrated relevance floor (2026-12-20, lore/query/floor.py), kept per
    # embedding model; `signature` changes when a book is added or removed.
    (
        21,
        [
            """
            CREATE TABLE relevance_floor (
                embed_model   TEXT PRIMARY KEY,
                signature     TEXT NOT NULL,
                floor         REAL NOT NULL,
                probes        TEXT NOT NULL,
                calibrated_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """,
        ],
    ),
    # Titles and authors that came from a file name (lore/ingest/metadata.py), in books already in the library.
    # Only the catalogue row changes: nothing is keyed by a title.
    (22, [lambda conn: _migrate_titles(conn)]),
]


def _migrate_titles(conn: sqlite3.Connection) -> None:
    from lore.ingest.metadata import tidy_metadata

    rows = conn.execute("SELECT id, title, author, series, series_index FROM books").fetchall()
    for book_id, *had in rows:
        now = tidy_metadata(*had)
        if now != tuple(had):
            conn.execute("UPDATE books SET title = ?, author = ?, series = ?, series_index = ?"
                         " WHERE id = ?", (*now, book_id))


def _migrate_reading_progress(conn: sqlite3.Connection) -> None:
    from lore.reading_position import migrate_to_progress

    migrate_to_progress(conn)


def _use_wal(conn: sqlite3.Connection) -> None:
    """Switching a new file to WAL does not wait for another connection doing
    the same (SQLite answers "database is locked" at once), so wait here."""
    for attempt in range(100):
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            return
        except sqlite3.OperationalError:
            if attempt == 99:
                raise
            time.sleep(0.05)


def open_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    _use_wal(conn)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " version INTEGER PRIMARY KEY,"
        " applied_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    current = schema_version(conn)
    try:
        for version, statements in MIGRATIONS:
            if version > current:
                try:
                    # The write lock, then look again: a new library's first
                    # requests arrive together, and only one may create it.
                    conn.execute("BEGIN IMMEDIATE")
                    if version <= schema_version(conn):
                        conn.commit()
                        continue
                    for stmt in statements:
                        # A step is SQL, or a function of the connection for
                        # a data migration that needs Python (migration 18).
                        if callable(stmt):
                            stmt(conn)
                        else:
                            conn.execute(stmt)
                    conn.execute(
                        "INSERT INTO schema_migrations (version) VALUES (?)", (version,)
                    )
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
    except Exception:
        conn.close()
        raise
    return conn


def schema_version(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
    return row[0] or 0

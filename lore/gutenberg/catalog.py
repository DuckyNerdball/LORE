"""Our own copy of Project Gutenberg's catalogue, searched locally.

The source is `pg_catalog.csv`, the catalogue file Gutenberg regenerates
every week and grants to the public domain (columns, as published:
Text#, Type, Issued, Title, Language, Authors, Subjects, LoCC, Bookshelves;
there is no download count, so results are listed by book number, which
puts the long-standing classics first). It is fetched at most once a week,
with If-Modified-Since, from the configured catalogue address (by default
the mirror's copy: lore.gutenberg.net), and turned into a small SQLite
index at `<data root>/gutenberg/catalog.sqlite`, shared by every reader: it
is public metadata.

Only what the search and the new book need is kept: the number, title,
authors, languages and subjects of each Text entry (audio books and the
rest are left out). A refresh builds the new index beside the old one and
renames it into place; a failed fetch, a file that does not parse, or one
with fewer than half the books of the current index leaves the current
index as it is, and the next attempt waits `RETRY_AFTER`. One refresh at a
time, across processes (an flock).
"""
from __future__ import annotations

import csv
import fcntl
import io
import json
import logging
import os
import re
import sqlite3
import threading
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from lore import fs
from lore.gutenberg.net import FetchError, Fetcher

log = logging.getLogger(__name__)

DIRNAME = "gutenberg"
CATALOG_FILE = "pg_catalog.csv"
REFRESH_EVERY = timedelta(days=7)
RETRY_AFTER = timedelta(hours=6)
MAX_CATALOG_BYTES = 256 * 1024 * 1024
MAX_RESULTS = 50
_MAX_TITLE = 300
_MAX_SUBJECTS = 8
_REQUIRED = {"Text#", "Title"}
_LANG = re.compile(r"^[a-z]{2,3}$")


class CatalogError(RuntimeError):
    """The catalogue file is not what we expect."""


@dataclass(frozen=True)
class Entry:
    id: int
    title: str
    authors: tuple[str, ...]
    languages: tuple[str, ...]
    subjects: tuple[str, ...] = ()
    downloads: int | None = None


def catalog_dir(root: Path) -> Path:
    return Path(root) / DIRNAME


def index_path(root: Path) -> Path:
    return catalog_dir(root) / "catalog.sqlite"


def _state_path(root: Path) -> Path:
    return catalog_dir(root) / "state.json"


# --- parsing -------------------------------------------------------------------

def _clean(text: str) -> str:
    return " ".join((text or "").split())


def clean_title(raw: str) -> str:
    """One line: a title's later lines (its subtitle) follow a colon."""
    lines = [_clean(line) for line in (raw or "").splitlines()]
    return ": ".join(line for line in lines if line)[:_MAX_TITLE]


def author_name(raw: str) -> str:
    """"Shelley, Mary Wollstonecraft, 1797-1851" -> "Mary Wollstonecraft Shelley":
    the dates and any (expansion) go, the first name comes first."""
    name = re.sub(r"\[[^\]]*\]", "", raw or "")
    name = re.sub(r"\([^)]*\)", "", name)
    parts = [_clean(p) for p in name.split(",")]
    parts = [p for p in parts if p and not any(ch.isdigit() for ch in p)
             and p.upper() not in ("BCE", "CE", "BC", "AD")]
    if len(parts) >= 2:
        parts = [parts[1], parts[0], *parts[2:]]
    return " ".join(parts)


def _authors(raw: str) -> tuple[str, ...]:
    """The Authors column: "Name, dates [Role]; Name, dates". The people with
    no role (the authors) when there are any, else everyone listed."""
    people = [p.strip() for p in (raw or "").split(";") if p.strip()]
    plain = [p for p in people if "[" not in p]
    chosen = plain or people
    names = []
    for person in chosen:
        name = author_name(person)
        if name and name not in names:
            names.append(name)
    return tuple(names)


def parse_csv(stream: Iterable[str]) -> Iterator[Entry]:
    """The Text entries of pg_catalog.csv. CatalogError when its header lacks
    the columns we need (Text#, Title)."""
    reader = csv.DictReader(stream)
    columns = set(reader.fieldnames or ())
    if not _REQUIRED <= columns:
        raise CatalogError(f"the catalogue's columns are {sorted(columns)}")
    has_downloads = "Downloads" in columns
    for row in reader:
        if (row.get("Type") or "Text").strip() != "Text":
            continue
        raw_id = (row.get("Text#") or "").strip()
        if not raw_id.isascii() or not raw_id.isdigit():
            continue
        title = clean_title(row.get("Title") or "")
        if not title:
            continue
        languages = tuple(code for code in (
            c.strip().lower() for c in (row.get("Language") or "").replace(",", ";").split(";"))
            if _LANG.match(code))
        subjects = tuple(s.strip() for s in (row.get("Subjects") or "").split(";")
                         if s.strip())[:_MAX_SUBJECTS]
        downloads = None
        if has_downloads and (row.get("Downloads") or "").strip().isdigit():
            downloads = int(row["Downloads"].strip())
        yield Entry(int(raw_id), title, _authors(row.get("Authors") or ""),
                    languages, subjects, downloads)


# --- the index -----------------------------------------------------------------

_SCHEMA = (
    "CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT NOT NULL, authors TEXT NOT NULL,"
    " languages TEXT NOT NULL, subjects TEXT NOT NULL, downloads INTEGER)",
    "CREATE VIRTUAL TABLE books_fts USING fts5(title, authors, content='books',"
    " content_rowid='id', tokenize='unicode61 remove_diacritics 2')",
)


def build_index(entries: Iterable[Entry], dest: Path) -> int:
    """Write the entries to a new index at `dest` (replacing it at once, never
    half-written). Returns the number of books."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = dest.with_name(f".{dest.name}.{os.getpid()}.{threading.get_ident()}.build")
    temp.unlink(missing_ok=True)
    try:
        conn = sqlite3.connect(temp)
        try:
            for statement in _SCHEMA:
                conn.execute(statement)
            seen: set[int] = set()
            rows = []
            for e in entries:
                if e.id in seen:
                    continue
                seen.add(e.id)
                rows.append((e.id, e.title, "; ".join(e.authors),
                             "," + ",".join(e.languages) + ",", "; ".join(e.subjects),
                             e.downloads))
            conn.executemany("INSERT INTO books VALUES (?, ?, ?, ?, ?, ?)", rows)
            conn.execute("INSERT INTO books_fts (rowid, title, authors)"
                         " SELECT id, title, authors FROM books")
            conn.commit()
        finally:
            conn.close()
        os.chmod(temp, 0o644)
        os.replace(temp, dest)
        fs.fsync_dir(dest.parent)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return len(rows)


def _open(root: Path) -> sqlite3.Connection | None:
    path = index_path(root)
    if not path.is_file():
        return None
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def _row(r) -> dict:
    authors = [a for a in r[2].split("; ") if a]
    return {"id": r[0], "title": r[1], "authors": authors,
            "languages": [c for c in r[3].strip(",").split(",") if c],
            "subjects": [s for s in r[4].split("; ") if s], "downloads": r[5]}


def _match(query: str) -> str | None:
    words = re.findall(r"\w+", query.lower())[:8]
    if not any(len(w) >= 2 for w in words):
        return None
    return " ".join(f'"{w}"*' for w in words)


def search(root: Path, query: str, language: str | None = None,
           limit: int = 20) -> list[dict] | None:
    """Books whose title or authors hold every word of `query` (each word a
    prefix), in `language` when given, by book number. None: no index yet."""
    conn = _open(root)
    if conn is None:
        return None
    try:
        match = _match(query or "")
        if match is None:
            return []
        sql = ("SELECT b.id, b.title, b.authors, b.languages, b.subjects, b.downloads"
               " FROM books_fts f JOIN books b ON b.id = f.rowid WHERE books_fts MATCH ?")
        args: list = [match]
        if language and _LANG.match(language):
            sql += " AND b.languages LIKE ?"
            args.append(f"%,{language},%")
        sql += " ORDER BY b.id LIMIT ?"
        args.append(max(1, min(int(limit), MAX_RESULTS)))
        return [_row(r) for r in conn.execute(sql, args)]
    finally:
        conn.close()


def get(root: Path, book: int) -> dict | None:
    conn = _open(root)
    if conn is None:
        return None
    try:
        r = conn.execute("SELECT id, title, authors, languages, subjects, downloads"
                         " FROM books WHERE id = ?", (int(book),)).fetchone()
        return _row(r) if r else None
    finally:
        conn.close()


def languages(root: Path, top: int = 30) -> list[dict]:
    """The catalogue's languages, most books first: [{code, count}]."""
    conn = _open(root)
    if conn is None:
        return []
    try:
        counts: dict[str, int] = {}
        for (codes,) in conn.execute("SELECT languages FROM books"):
            for code in codes.strip(",").split(","):
                if code:
                    counts[code] = counts.get(code, 0) + 1
    finally:
        conn.close()
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:top]
    return [{"code": code, "count": n} for code, n in ranked]


def _count(root: Path) -> int:
    conn = _open(root)
    if conn is None:
        return 0
    try:
        return conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
    finally:
        conn.close()


# --- refreshing ----------------------------------------------------------------

def read_state(root: Path) -> dict:
    try:
        state = json.loads(_state_path(root).read_text())
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def _when(state: dict, key: str) -> datetime | None:
    try:
        return datetime.fromisoformat(state[key]) if state.get(key) else None
    except (TypeError, ValueError):
        return None


def is_due(root: Path, now: datetime) -> bool:
    """A refresh is due: no index, or the last check is a week old, and no
    failure in the last RETRY_AFTER."""
    state = read_state(root)
    failed, checked = _when(state, "failed_at"), _when(state, "checked_at")
    if failed is not None and (checked is None or failed > checked) and now - failed < RETRY_AFTER:
        return False
    if not index_path(root).is_file():
        return True
    return checked is None or now - checked >= REFRESH_EVERY


def status(root: Path, now: datetime) -> dict:
    """{"state": "ready"|"preparing"|"unavailable", "books", "checked_at"}."""
    state = read_state(root)
    ready = index_path(root).is_file()
    if ready:
        label = "ready"
    elif _when(state, "failed_at") is not None and not is_due(root, now):
        label = "unavailable"
    else:
        label = "preparing"
    return {"state": label, "books": state.get("rows") if ready else 0,
            "checked_at": state.get("checked_at")}


def _write_state(root: Path, state: dict) -> None:
    fs.atomic_write_json(_state_path(root), state, indent=1)


def refresh(root: Path, fetcher: Fetcher, *, now: datetime, force: bool = False) -> str:
    """Fetch and rebuild the catalogue if due (or `force`). Returns "fresh"
    (not due), "busy" (another process is at it), "unchanged" (304),
    "updated" or "failed" (the current index is kept)."""
    directory = catalog_dir(root)
    directory.mkdir(parents=True, exist_ok=True)
    fd = os.open(directory / ".refresh.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "busy"
        if not force and not is_due(root, now):
            return "fresh"
        # What a killed refresh left (we hold the lock: none is running).
        for stale in directory.glob(".*.part"):
            stale.unlink(missing_ok=True)
        return _refresh_locked(root, fetcher, now)
    finally:
        os.close(fd)


def _refresh_locked(root: Path, fetcher: Fetcher, now: datetime) -> str:
    state = read_state(root)
    have = index_path(root).is_file()
    download = catalog_dir(root) / f"{CATALOG_FILE}.download"
    try:
        got = fetcher.download(fetcher.catalog_url(CATALOG_FILE), download,
                               max_bytes=MAX_CATALOG_BYTES,
                               if_modified_since=state.get("last_modified") if have else None)
        if got.status == 304:
            state.update(checked_at=now.isoformat(), failed_at=None, error=None)
            _write_state(root, state)
            return "unchanged"
        before = _count(root)
        with download.open(encoding="utf-8-sig", newline="") as handle:
            # Built under a temp name: a bad file never replaces a good index.
            staged = index_path(root).with_name(".catalog.sqlite.staged")
            rows = build_index(parse_csv(handle), staged)
        if rows == 0 or rows < before // 2:
            staged.unlink(missing_ok=True)
            raise CatalogError(f"the new catalogue has {rows} books (the current one {before})")
        os.replace(staged, index_path(root))
        fs.fsync_dir(catalog_dir(root))
        state.update(checked_at=now.isoformat(), built_at=now.isoformat(),
                     last_modified=got.last_modified, rows=rows, failed_at=None, error=None)
        _write_state(root, state)
        log.info("free classics: the catalogue now lists %d books", rows)
        return "updated"
    except (FetchError, CatalogError, csv.Error, UnicodeDecodeError, sqlite3.Error,
            OSError) as exc:
        log.warning("free classics: the catalogue refresh failed: %s", exc)
        state.update(failed_at=now.isoformat(), error=str(exc)[:300])
        try:
            _write_state(root, state)
        except OSError:
            pass
        return "failed"
    finally:
        download.unlink(missing_ok=True)


_running: set[Path] = set()
_running_guard = threading.Lock()


def refresh_soon(root: Path, make_fetcher: Callable[[], Fetcher],
                 now: Callable[[], datetime]) -> threading.Thread | None:
    """Start a refresh in a background thread when one is due and none is
    running in this process. Returns the thread (None: nothing started)."""
    root = Path(root)
    if not is_due(root, now()):
        return None
    with _running_guard:
        if root in _running:
            return None
        _running.add(root)

    def run() -> None:
        fetcher = None
        try:
            fetcher = make_fetcher()
            refresh(root, fetcher, now=now())
        except Exception:  # noqa: BLE001 -- a background refresh never takes the app down
            log.exception("free classics: the catalogue refresh crashed")
        finally:
            if fetcher is not None:
                fetcher.close()
            with _running_guard:
                _running.discard(root)

    thread = threading.Thread(target=run, name="lore-gutenberg-catalog", daemon=True)
    thread.start()
    return thread


def parse_csv_text(text: str) -> list[Entry]:
    """parse_csv over a string (tests, and small files)."""
    return list(parse_csv(io.StringIO(text, newline="")))

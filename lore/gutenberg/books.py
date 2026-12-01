"""A free classic's EPUB, fetched from the mirror once and cached by number.

Gutenberg's generated files live at `cache/epub/<n>/` on the mirrors that
carry them (checked against gutenberg.pglaf.org for book 84, Frankenstein:
pg84.epub, pg84-images-3.epub and pg84-images.epub all answer 200). We take
the first that exists, in that order: the text-only EPUB first (LORE reads
only the text, and it is often several times smaller than the editions
with images, which matters on a slow mirror), then EPUB 3 with images,
then the older EPUB with images. The file is kept as the mirror served it,
Gutenberg's header and licence included, at `<data root>/gutenberg/epub/
<n>.epub`, shared by every reader (a reader's library gets its own copy,
as with any upload). At most `MAX_CACHED` books are kept, the least
recently used going first.

A far-away mirror can take minutes, so the web app fetches in the
background (`start_fetch`) and the page polls `fetch_status`. The state
lives in files beside the cache, so every web process sees the same:
`.<n>.lock` (an flock, held while a fetch runs), `.<n>.fetch.json` (the
expected size), the download's own `.<n>.epub.<pid>.part` (its size is the
bytes so far) and `.<n>.failed.json` (why the last fetch failed, for
FAILED_FOR).
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import logging
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

from lore.gutenberg.catalog import catalog_dir
from lore.gutenberg.net import FetchError, Fetcher, TooBig

log = logging.getLogger(__name__)

PATHS = ("cache/epub/{n}/pg{n}.epub",
         "cache/epub/{n}/pg{n}-images-3.epub",
         "cache/epub/{n}/pg{n}-images.epub")
MAX_CACHED = 300
FAILED_FOR = 10 * 60          # seconds a failure is reported before it is forgotten
_ZIP = b"PK\x03\x04"
_locks: dict[int, threading.Lock] = {}
_locks_guard = threading.Lock()


class NotOnMirror(RuntimeError):
    """The mirror has no EPUB of this book."""


class MirrorUnavailable(RuntimeError):
    """The mirror did not answer, or answered with something that is not an EPUB."""


class BookTooBig(RuntimeError):
    pass


# The refusal codes the web app reports for a failed fetch.
FAILURE_CODES = {NotOnMirror: "not_on_mirror", MirrorUnavailable: "mirror_unavailable",
                 BookTooBig: "too_large"}


def cache_dir(root: Path) -> Path:
    return catalog_dir(root) / "epub"


def cached_path(root: Path, book: int) -> Path | None:
    """The cached EPUB, or None."""
    path = cache_dir(root) / f"{int(book)}.epub"
    return path if path.is_file() and not path.is_symlink() else None


def _lock(book: int) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(book, threading.Lock())


def fetch_epub(root: Path, fetcher: Fetcher, book: int, *, max_bytes: int,
               on_start: Callable[[int | None], None] | None = None) -> Path:
    """The book's EPUB in the cache, fetched first when it is not there.
    NotOnMirror, MirrorUnavailable or BookTooBig otherwise. `on_start(total)`
    when a file's download begins (its Content-Length, or None)."""
    book = int(book)
    if book <= 0:
        raise NotOnMirror(str(book))
    directory = cache_dir(root)
    cached = directory / f"{book}.epub"
    with _lock(book):
        if cached.is_file() and not cached.is_symlink():
            os.utime(cached)  # recently used
            return cached
        for pattern in PATHS:
            url = fetcher.mirror_url(pattern.format(n=book))
            try:
                fetcher.download(url, cached, max_bytes=max_bytes, on_start=on_start)
            except TooBig:
                raise BookTooBig(str(book)) from None
            except FetchError as exc:
                if exc.status in (404, 410):
                    continue
                raise MirrorUnavailable(str(exc)) from None
            with cached.open("rb") as handle:
                if handle.read(4) != _ZIP:
                    cached.unlink(missing_ok=True)
                    raise MirrorUnavailable("the mirror sent something that is not an EPUB")
            _prune(directory, keep=cached)
            return cached
        raise NotOnMirror(str(book))


def _prune(directory: Path, keep: Path) -> None:
    try:
        files = [p for p in directory.glob("*.epub") if p.is_file() and p != keep]
        if len(files) < MAX_CACHED:
            return
        files.sort(key=lambda p: p.stat().st_mtime)
        for old in files[:len(files) - MAX_CACHED + 1]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


# --- fetching in the background, with progress -------------------------------------

def _side(root: Path, book: int, what: str) -> Path:
    return cache_dir(root) / f".{int(book)}.{what}"


@contextlib.contextmanager
def _flock(root: Path, book: int, wait: float = 0.0):
    """The book's fetch lock, across processes: yields True when this caller
    holds it, False when another fetch does. `wait`: seconds to keep trying
    (a status read holds it for a moment too)."""
    cache_dir(root).mkdir(parents=True, exist_ok=True)
    fd = os.open(_side(root, book, "lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    yield False
                    return
                time.sleep(0.05)
        yield True
    finally:
        os.close(fd)


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _received(root: Path, book: int) -> int:
    total = 0
    for part in cache_dir(root).glob(f".{int(book)}.epub.*.part"):
        with contextlib.suppress(OSError):
            total += part.stat().st_size
    return total


def fetch_status(root: Path, book: int, *, now: float | None = None) -> dict:
    """{"state": "ready"} (cached), {"state": "fetching", "received",
    "total"} (total None when the mirror did not say), {"state": "failed",
    "code"} (for FAILED_FOR after a failure) or {"state": "idle"}."""
    book = int(book)
    if cached_path(root, book) is not None:
        return {"state": "ready"}
    if not cache_dir(root).is_dir():
        return {"state": "idle"}
    with _flock(root, book) as free:
        if not free:
            total = _read_json(_side(root, book, "fetch.json")).get("total")
            return {"state": "fetching", "received": _received(root, book),
                    "total": total if isinstance(total, int) else None}
    failed = _read_json(_side(root, book, "failed.json"))
    at = failed.get("at")
    now = time.time() if now is None else now
    if isinstance(at, (int, float)) and now - at < FAILED_FOR and failed.get("code"):
        return {"state": "failed", "code": failed["code"]}
    return {"state": "idle"}


def run_fetch(root: Path, fetcher: Fetcher, book: int, *, max_bytes: int) -> dict:
    """Fetch the book now under its cross-process lock, recording progress and
    any failure; returns the fetch_status afterwards. Another process's fetch
    of the same book in progress: its status, and nothing done here."""
    book = int(book)
    with _flock(root, book, wait=2.0) as mine:
        if not mine:
            return fetch_status(root, book)
        _side(root, book, "failed.json").unlink(missing_ok=True)
        for stale in cache_dir(root).glob(f".{book}.epub.*.part"):
            stale.unlink(missing_ok=True)   # a killed fetch's (we hold the lock)
        progress = _side(root, book, "fetch.json")

        def started(total: int | None) -> None:
            with contextlib.suppress(OSError):
                progress.write_text(json.dumps({"total": total}))
        try:
            fetch_epub(root, fetcher, book, max_bytes=max_bytes, on_start=started)
        except tuple(FAILURE_CODES) as exc:
            code = FAILURE_CODES[type(exc)]
            log.warning("free classics: fetching book %d failed (%s): %s", book, code, exc)
            with contextlib.suppress(OSError):
                _side(root, book, "failed.json").write_text(
                    json.dumps({"code": code, "at": time.time()}))
        finally:
            progress.unlink(missing_ok=True)
    return fetch_status(root, book)


def start_fetch(root: Path, make_fetcher: Callable[[], Fetcher], book: int, *,
                max_bytes: int) -> threading.Thread:
    """run_fetch in a background thread (with its own client)."""
    def run() -> None:
        fetcher = make_fetcher()
        try:
            run_fetch(root, fetcher, book, max_bytes=max_bytes)
        except Exception:  # noqa: BLE001 -- a background fetch never takes the app down
            log.exception("free classics: fetching book %d crashed", book)
        finally:
            fetcher.close()

    thread = threading.Thread(target=run, name=f"lore-gutenberg-fetch-{int(book)}", daemon=True)
    thread.start()
    return thread

"""A free classic's EPUB, fetched from the mirror once and cached by number.

Gutenberg's generated files live at `cache/epub/<n>/` on the mirrors that
carry them (checked against gutenberg.pglaf.org for book 84, Frankenstein:
pg84-images-3.epub, pg84-images.epub and pg84.epub all answer 200). We take
the first that exists, in that order: EPUB 3 with images, the older EPUB
with images, the plain EPUB. The file is kept as the mirror served it,
Gutenberg's header and licence included, at `<data root>/gutenberg/epub/
<n>.epub`, shared by every reader (a reader's library gets its own copy,
as with any upload). At most `MAX_CACHED` books are kept, the least
recently used going first.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

from lore.gutenberg.catalog import catalog_dir
from lore.gutenberg.net import FetchError, Fetcher, TooBig

PATHS = ("cache/epub/{n}/pg{n}-images-3.epub",
         "cache/epub/{n}/pg{n}-images.epub",
         "cache/epub/{n}/pg{n}.epub")
MAX_CACHED = 300
_ZIP = b"PK\x03\x04"
_locks: dict[int, threading.Lock] = {}
_locks_guard = threading.Lock()


class NotOnMirror(RuntimeError):
    """The mirror has no EPUB of this book."""


class MirrorUnavailable(RuntimeError):
    """The mirror did not answer, or answered with something that is not an EPUB."""


class BookTooBig(RuntimeError):
    pass


def cache_dir(root: Path) -> Path:
    return catalog_dir(root) / "epub"


def _lock(book: int) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(book, threading.Lock())


def fetch_epub(root: Path, fetcher: Fetcher, book: int, *, max_bytes: int) -> Path:
    """The book's EPUB in the cache, fetched first when it is not there.
    NotOnMirror, MirrorUnavailable or BookTooBig otherwise."""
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
                fetcher.download(url, cached, max_bytes=max_bytes)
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

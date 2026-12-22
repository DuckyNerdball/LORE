"""A book's cover image, read from its uploaded EPUB (never extracted to disk by name, never fetched) and cached
under the library's data dir, keyed by the book id and the file's mtime."""
from __future__ import annotations

import logging
import os
import posixpath
import tempfile
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree

log = logging.getLogger(__name__)

MAX_COVER_BYTES = 8 * 1024 * 1024
_MAX_MARKUP_BYTES = 4 * 1024 * 1024

# Raster types only, recognised by their first bytes: what the file calls itself is not trusted, and an SVG (which
# can carry script) is never served.
TYPES = {"jpg": "image/jpeg", "png": "image/png", "gif": "image/gif", "webp": "image/webp"}
_NONE = "none"  # the cache's mark for a book with no cover


def _kind(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _read(z: zipfile.ZipFile, name: str, cap: int) -> bytes | None:
    """The member's bytes, or None when it is missing or larger than `cap` (whatever its header claims)."""
    try:
        if z.getinfo(name).file_size > cap:
            return None
        with z.open(name) as f:
            data = f.read(cap + 1)
    except KeyError:
        return None
    return data if len(data) <= cap else None


def _join(base: str, href: str) -> str:
    """The zip name of `href` as written in the document `base`."""
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), unquote(href.split("#")[0])))


class _FirstImage(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.src: str | None = None

    def handle_starttag(self, tag: str, attrs) -> None:
        if self.src is None and tag in ("img", "image"):
            found = dict(attrs)
            self.src = found.get("src") or found.get("xlink:href") or found.get("href")


def _page_image(z: zipfile.ZipFile, page: str) -> str | None:
    markup = _read(z, page, _MAX_MARKUP_BYTES)
    if markup is None:
        return None
    parser = _FirstImage()
    parser.feed(markup.decode("utf-8", errors="replace"))
    return _join(page, parser.src) if parser.src else None


def _candidates(z: zipfile.ZipFile):
    """Zip names that may be the cover, best first: the manifest's cover-image item, the `cover` meta, the guide's
    cover reference, then the first image of the first page."""
    def xml(name: str):
        # A book added outside the upload check (CLI, folder) can hold entity declarations: refuse them, as
        # upload_check does, rather than let the parser expand them.
        data = _read(z, name, _MAX_MARKUP_BYTES)
        return None if data is None or b"<!ENTITY" in data else ElementTree.fromstring(data)

    container = xml("META-INF/container.xml")
    rootfile = None if container is None else container.find(".//{*}rootfile")
    if rootfile is None:
        return
    opf_path = rootfile.get("full-path", "")
    opf = xml(opf_path)
    if opf is None:
        return
    items = {i.get("id"): i for i in opf.iterfind(".//{*}manifest/{*}item")}
    name_of = {key: _join(opf_path, i.get("href", "")) for key, i in items.items()}
    for key, item in items.items():
        if "cover-image" in item.get("properties", "").split():
            yield name_of[key]
    for meta in opf.iterfind(".//{*}metadata/{*}meta"):
        if meta.get("name") == "cover" and meta.get("content") in name_of:
            yield name_of[meta.get("content")]
    for ref in opf.iterfind(".//{*}guide/{*}reference"):
        if ref.get("type", "").lower() == "cover":
            target = _join(opf_path, ref.get("href", ""))
            yield target
            yield _page_image(z, target)
    first = opf.find(".//{*}spine/{*}itemref")
    if first is not None and first.get("idref") in name_of:
        yield _page_image(z, name_of[first.get("idref")])


def epub_cover(path: Path) -> tuple[bytes, str] | None:
    """(image bytes, extension) of the EPUB's cover, or None."""
    try:
        with zipfile.ZipFile(path) as z:
            for name in _candidates(z):
                data = _read(z, name, MAX_COVER_BYTES) if name else None
                kind = _kind(data) if data else None
                if kind:
                    return data, kind
    except Exception:  # noqa: BLE001 - a book whose cover cannot be read has none
        log.warning("cover: could not read %s", path.name, exc_info=True)
    return None


def cache_dir(data_dir: Path) -> Path:
    return data_dir / "covers"


def forget(data_dir: Path, book_id: str) -> None:
    for old in cache_dir(data_dir).glob(f"{book_id}-*"):
        old.unlink(missing_ok=True)


def cover_file(data_dir: Path, book_id: str, source: Path) -> tuple[Path, str] | None:
    """(the cached cover file, its version tag) of a book stored at `source`; None for no cover. `book_id` must be
    a book of the library (it names the cache file)."""
    if source.suffix.lower() != ".epub":
        return None
    version = f"{book_id}-{source.stat().st_mtime_ns}"
    cached = next((p for p in (cache_dir(data_dir) / f"{version}.{ext}" for ext in (*TYPES, _NONE)) if p.is_file()), None)
    if cached is None:
        data, ext = epub_cover(source) or (b"", _NONE)
        forget(data_dir, book_id)
        cache_dir(data_dir).mkdir(parents=True, exist_ok=True)
        handle, temp = tempfile.mkstemp(dir=cache_dir(data_dir), prefix=".new-")
        with os.fdopen(handle, "wb") as f:
            f.write(data)
        cached = cache_dir(data_dir) / f"{version}.{ext}"
        os.replace(temp, cached)
    return None if cached.suffix == f".{_NONE}" else (cached, version)

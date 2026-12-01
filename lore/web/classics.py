"""Free classics in the web app: search Project Gutenberg's catalogue and add
a book (lore.gutenberg).

* GET /api/classics: is it on, is the catalogue ready, its languages.
* GET /api/classics/search?q=&lang=: up to 20 books from our own index.
* POST /api/classics/add {"id": <book number>, "world": <id or name>}: when
  the book's EPUB is not cached yet, its fetch from the mirror starts in the
  background and the answer is 202 {"fetching": {id, received, total}} at
  once; GET /api/classics/fetch/<n> then reports the bytes so far, and the
  page asks to add again when it is ready (a far-away mirror can take
  minutes; no proxy waits that long). With the file cached: exactly what an
  upload does
  (lore.web.upload): the same gate (key, one add at a time, the library
  lock, the hourly rate, the daily quota, the library size; it counts as an
  upload), the same checks in the sandbox, the same processing start. The
  title and author are the catalogue's; the book's source is
  "gutenberg:<n>".

The only input that reaches a fetch is the book number, a whole number that
must be in the catalogue; the address is the configured mirror's
(lore.gutenberg.net refuses any other host). Either read of the catalogue
starts its weekly refresh in the background when one is due.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path as FsPath

from fastapi import APIRouter, Path, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from lore.gutenberg import books, catalog
from lore.gutenberg.net import ClassicsSettings, Fetcher, landing_page
from lore.ingest.upload_check import sniff
from lore.web.upload import UploadDeps, UploadGate, _error, add_received, new_part

SOURCE_PREFIX = "gutenberg:"
_FETCH_FAILED = {
    "not_on_mirror": "this book has no EPUB edition to add",
    "too_large": "this book is larger than the upload limit",
    "mirror_unavailable": "Project Gutenberg's mirror did not answer; try again later",
}
_MAX_QUERY = 200


def gutenberg_id(source: str | None) -> int | None:
    """The book number of a books row's source, None for any other book."""
    if source and source.startswith(SOURCE_PREFIX):
        rest = source[len(SOURCE_PREFIX):]
        if rest.isascii() and rest.isdigit():
            return int(rest)
    return None


def gutenberg_ref(source: str | None) -> dict | None:
    """{"id", "url"} for a free classic (the Library's "Source" link)."""
    n = gutenberg_id(source)
    return None if n is None else {"id": n, "url": landing_page(n)}


@dataclass
class ClassicsService:
    settings: ClassicsSettings
    root: FsPath                     # the data root: the shared catalogue and cache
    transport: object | None = None  # an httpx transport: a seam for tests
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)

    def new_fetcher(self) -> Fetcher:
        return Fetcher(self.settings, self.transport)

    def refresh_soon(self):
        return catalog.refresh_soon(self.root, self.new_fetcher, self.now)

    def start_fetch(self, book: int, max_bytes: int):
        return books.start_fetch(self.root, self.new_fetcher, book, max_bytes=max_bytes)


class AddClassic(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int = Field(ge=1, le=10_000_000)
    world: str | None = Field(default=None, max_length=200)


def _book_out(entry: dict) -> dict:
    return {"id": entry["id"], "title": entry["title"], "authors": entry["authors"],
            "languages": entry["languages"], "url": landing_page(entry["id"])}


def _copy_hashing(source: FsPath, dest: FsPath, max_bytes: int) -> tuple[str, bytes, int]:
    """Copy the cached EPUB into the library's inbox (mode 0600), byte for byte."""
    digest = hashlib.sha256()
    head, size = b"", 0
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as out, source.open("rb") as src:
        while block := src.read(1 << 20):
            size += len(block)
            if size > max_bytes:
                raise books.BookTooBig(source.name)
            if len(head) < 8:
                head = (head + block)[:8]
            digest.update(block)
            out.write(block)
        out.flush()
        os.fsync(out.fileno())
    return digest.hexdigest()[:16], head, size


def build_classics_router(deps: UploadDeps, gate: UploadGate,
                          service: ClassicsService) -> APIRouter:
    router = APIRouter()
    root = service.root

    def off() -> JSONResponse | None:
        if not service.settings.enabled:
            return _error(404, "not_found", "free classics are switched off on this server")
        return None

    @router.get("/api/classics")
    def classics_status(request: Request):
        deps.current_user(request)
        if (refused := off()) is not None:
            return refused
        service.refresh_soon()
        out = catalog.status(root, service.now())
        return {"enabled": True, "state": out["state"], "books": out["books"],
                "languages": catalog.languages(root)}

    @router.get("/api/classics/search")
    def classics_search(request: Request, q: str = "", lang: str = ""):
        deps.current_user(request)
        if (refused := off()) is not None:
            return refused
        service.refresh_soon()
        found = catalog.search(root, q[:_MAX_QUERY], lang.strip().lower() or None)
        if found is None:
            return {"state": catalog.status(root, service.now())["state"], "results": []}
        return {"state": "ready", "results": [_book_out(b) for b in found]}

    @router.get("/api/classics/fetch/{book}")
    def classics_fetch(request: Request, book: int = Path(ge=1, le=10_000_000)):
        """A book's fetch from the mirror: fetching (bytes so far, of the
        total), ready, failed (with the refusal's code) or idle."""
        deps.current_user(request)
        if (refused := off()) is not None:
            return refused
        out = {"id": book, **books.fetch_status(root, book)}
        if out["state"] == "failed":
            code = out.pop("code")
            out["error"] = {"code": code, "message": _FETCH_FAILED.get(code, code)}
        return JSONResponse(out, headers={"Cache-Control": "no-store"})

    @router.post("/api/classics/add")
    async def classics_add(request: Request, body: AddClassic):
        user = deps.current_user(request)
        cfg = deps.library_of(user)
        if (refused := off()) is not None:
            return refused
        return await gate.run(user, cfg, lambda: _add(user, cfg, body))

    async def _add(user, cfg, body: AddClassic):
        entry = await asyncio.to_thread(catalog.get, root, body.id)
        if entry is None:
            if not catalog.index_path(root).is_file():
                service.refresh_soon()
                return _error(503, "catalogue_preparing",
                              "the free classics catalogue is still being prepared")
            return _error(404, "not_in_catalogue", f"no free classic numbered {body.id}")
        max_bytes = deps.settings.max_file_bytes
        cached = books.cached_path(root, body.id)
        if cached is None:
            # Not here yet: fetch it in the background and say so at once (a
            # far-away mirror can take minutes, longer than a proxy waits for
            # an answer). The page polls GET /api/classics/fetch/<n> and asks
            # again when it is ready.
            now = await asyncio.to_thread(books.fetch_status, root, body.id)
            if now["state"] != "fetching":
                service.start_fetch(body.id, max_bytes)
                now = {"state": "fetching", "received": 0, "total": None}
            return JSONResponse({"fetching": {"id": body.id, "received": now["received"],
                                              "total": now["total"]}},
                                status_code=202, headers={"Cache-Control": "no-store"})
        os.utime(cached)  # recently used
        part = new_part(cfg)
        if isinstance(part, JSONResponse):
            return part
        try:
            try:
                book_id, head, size = await asyncio.to_thread(
                    _copy_hashing, cached, part, max_bytes)
            except books.BookTooBig:
                return _error(413, "too_large",
                              f"a book can be at most {max_bytes // (1024 * 1024)} MB")
            if size == 0 or sniff(head) != "epub":
                return _error(400, "not_a_book", "only EPUB and PDF books can be added")
            authors = entry["authors"]
            out = await add_received(
                deps, user, cfg, part, f"pg{body.id}.epub", "epub", book_id, body.world,
                title=entry["title"], author=", ".join(authors) or None,
                source=f"{SOURCE_PREFIX}{body.id}",
                extra={"gutenberg": {"id": body.id, "url": landing_page(body.id)}})
            if out.status_code == 400 and json.loads(out.body).get("error", {}).get(
                    "code") not in ("unknown_world", "invalid_world"):
                # The mirror's file was refused: fetch it afresh next time.
                cached.unlink(missing_ok=True)
            return out
        finally:
            part.unlink(missing_ok=True)

    return router

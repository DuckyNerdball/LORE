"""Where free classics come from, and the one HTTP client that may fetch them.

Settings: `[lore.classics]` in lore.toml, overridden by the environment:

* `mirror` / LORE_GUTENBERG_MIRROR: a Gutenberg mirror that serves the
  generated files (cache/epub/<n>/...). Default: Project Gutenberg's own
  high-speed mirror at gutenberg.pglaf.org (gutenberg.org/MIRRORS.ALL:
  "Includes cache/generated files (epub, mobi, etc.)").
* `index_url` / LORE_GUTENBERG_INDEX_URL: the prebuilt search catalogue,
  catalog.jsonl.gz, that LORE's own GitHub workflow makes every week from
  pg_catalog.csv (.github/workflows/gutenberg-catalog.yml) and publishes on
  the `gutenberg-catalog` branch. About 2 MB instead of 21: Gutenberg's
  mirrors can be very slow from far away. Empty: never used.
* `catalog` / LORE_GUTENBERG_CATALOG: the directory holding pg_catalog.csv,
  the fallback when the prebuilt one cannot be had. Default: the mirror's
  cache/epub/feeds/ (the same file gutenberg.org publishes at
  /cache/epub/feeds/).
* `enabled` / LORE_FREE_CLASSICS=0: the feature off.

The client (`Fetcher`) refuses any URL whose origin is not the mirror's or
the catalogue's, redirects included; the prebuilt catalogue's host is
allowed for that one exact address only. It and names LORE with a contact address in its
User-Agent, as mirrors ask of automated clients.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

from lore import __version__

USER_AGENT = f"LORE/{__version__} (+https://github.com/Jatin-Roopchandani/LORE)"
DEFAULT_MIRROR = "https://gutenberg.pglaf.org/"
DEFAULT_INDEX_URL = ("https://raw.githubusercontent.com/Jatin-Roopchandani/LORE/"
                     "gutenberg-catalog/catalog.jsonl.gz")
FEEDS_PATH = "cache/epub/feeds/"
ENV_MIRROR = "LORE_GUTENBERG_MIRROR"
ENV_CATALOG = "LORE_GUTENBERG_CATALOG"
ENV_INDEX = "LORE_GUTENBERG_INDEX_URL"
ENV_ENABLED = "LORE_FREE_CLASSICS"
_MAX_REDIRECTS = 3
_CHUNK = 64 * 1024


def landing_page(book: int) -> str:
    """The book's page on gutenberg.org: a link for the reader, never fetched."""
    return f"https://www.gutenberg.org/ebooks/{int(book)}"


def _base_url(raw: str, what: str) -> str:
    url = (raw or "").strip()
    parts = urlsplit(url)
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise ValueError(f"{what} must be an http(s) address, not {raw!r}")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError(f"{what} must be a plain address (no login, query or #)")
    return url if url.endswith("/") else url + "/"


def _origin(url: str) -> tuple[str, str, int]:
    parts = urlsplit(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return parts.scheme, (parts.hostname or "").lower(), port


def _file_url(raw: str, what: str) -> str:
    url = (raw or "").strip()
    parts = urlsplit(url)
    if parts.scheme not in ("https", "http") or not parts.hostname or url.endswith("/"):
        raise ValueError(f"{what} must be an http(s) address of a file, not {raw!r}")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError(f"{what} must be a plain address (no login, query or #)")
    return url


@dataclass(frozen=True)
class ClassicsSettings:
    enabled: bool = True
    mirror: str = DEFAULT_MIRROR
    catalog: str = DEFAULT_MIRROR + FEEDS_PATH
    index_url: str = DEFAULT_INDEX_URL   # "": build from the CSV only

    @classmethod
    def from_config(cls, cfg, env=None) -> "ClassicsSettings":
        """lore.toml's `[lore.classics]`, then the environment over it."""
        env = os.environ if env is None else env
        section = cfg.classics
        enabled = section.enabled
        if (flag := (env.get(ENV_ENABLED) or "").strip().lower()):
            enabled = flag not in ("0", "false", "no", "off")
        mirror = _base_url((env.get(ENV_MIRROR) or "").strip() or section.mirror, "the mirror")
        catalog_raw = (env.get(ENV_CATALOG) or "").strip() or section.catalog
        catalog = (_base_url(catalog_raw, "the catalogue address") if catalog_raw
                   else mirror + FEEDS_PATH)
        index_raw = env.get(ENV_INDEX)
        index_raw = (section.index_url if index_raw is None else index_raw).strip()
        index_url = _file_url(index_raw, "the catalogue index address") if index_raw else ""
        return cls(enabled=enabled, mirror=mirror, catalog=catalog, index_url=index_url)


def _pause(seconds: float) -> None:
    time.sleep(seconds)


class FetchError(RuntimeError):
    """A fetch failed: `status` is the HTTP status (None: no answer at all)."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class TooBig(FetchError):
    pass


@dataclass(frozen=True)
class Fetched:
    status: int              # 200, or 304 for a conditional request
    last_modified: str | None
    etag: str | None = None


class Fetcher:
    """GETs from the mirror and the catalogue hosts only, into a file.

    `transport` is a seam for tests (an httpx.MockTransport); `sleep` too
    (the pause between retries). `timeout` is the longest wait for the next
    bytes: generous, since a far-away mirror can send a few KB a second."""

    def __init__(self, settings: ClassicsSettings, transport: httpx.BaseTransport | None = None,
                 *, timeout: float = 180.0, attempts: int = 3, sleep=None) -> None:
        self.settings = settings
        self.allowed = {_origin(settings.mirror), _origin(settings.catalog)}
        # The prebuilt index's host is allowed for that one address only.
        self.exact = {settings.index_url} if settings.index_url else set()
        self.attempts, self.sleep = attempts, sleep or _pause
        self._client = httpx.Client(
            transport=transport, follow_redirects=False,
            timeout=httpx.Timeout(timeout, connect=20.0),
            headers={"User-Agent": USER_AGENT})

    def mirror_url(self, path: str) -> str:
        return urljoin(self.settings.mirror, path)

    def catalog_url(self, name: str) -> str:
        return urljoin(self.settings.catalog, name)

    def _check(self, url: str) -> None:
        if url not in self.exact and _origin(url) not in self.allowed:
            raise FetchError(f"refusing to fetch from {urlsplit(url).hostname!r}")

    def download(self, url: str, dest: Path, *, max_bytes: int,
                 if_modified_since: str | None = None, if_none_match: str | None = None,
                 on_start=None) -> Fetched:
        """GET `url` into `dest` (created, or replaced, mode 0600). 304 with
        `if_modified_since` or `if_none_match` writes nothing. `on_start(total)`
        is called once the answer is 200, with its Content-Length (or None);
        the bytes arrive in `<dest's folder>/.<dest's name>.<pid>.part`. A failed connection or a 5xx is
        retried (`attempts` in all); any other status is a FetchError at
        once. A body over `max_bytes` is TooBig. `dest` never holds half a
        body after an error."""
        self._check(url)
        last: FetchError | None = None
        for attempt in range(self.attempts):
            if attempt:
                self.sleep(2 ** attempt)
            try:
                return self._once(url, dest, max_bytes, if_modified_since, if_none_match, on_start)
            except TooBig:
                raise
            except FetchError as exc:
                if exc.status is not None and exc.status < 500:
                    raise
                last = exc
        raise last  # type: ignore[misc]

    def _once(self, url: str, dest: Path, max_bytes: int, since: str | None,
              etag: str | None, on_start) -> Fetched:
        headers = {}
        if since:
            headers["If-Modified-Since"] = since
        if etag:
            headers["If-None-Match"] = etag
        try:
            for _ in range(_MAX_REDIRECTS + 1):
                with self._client.stream("GET", url, headers=headers) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        target = urljoin(url, resp.headers.get("location", ""))
                        self._check(target)  # never off the allowed hosts
                        url = target
                        continue
                    if resp.status_code == 304 and (since or etag):
                        return Fetched(304, resp.headers.get("last-modified") or since,
                                       resp.headers.get("etag") or etag)
                    if resp.status_code != 200:
                        raise FetchError(f"HTTP {resp.status_code}", resp.status_code)
                    declared = resp.headers.get("content-length", "")
                    if declared.isdigit() and int(declared) > max_bytes:
                        raise TooBig("the file is too large", 200)
                    if on_start is not None:
                        on_start(int(declared) if declared.isdigit() else None)
                    self._save(resp, dest, max_bytes)
                    return Fetched(200, resp.headers.get("last-modified"), resp.headers.get("etag"))
            raise FetchError("too many redirects")
        except httpx.HTTPError as exc:
            raise FetchError(f"no answer: {type(exc).__name__}") from None

    @staticmethod
    def _save(resp: httpx.Response, dest: Path, max_bytes: int) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        partial = dest.with_name(f".{dest.name}.{os.getpid()}.part")
        size = 0
        try:
            fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as out:
                for chunk in resp.iter_bytes(_CHUNK):
                    size += len(chunk)
                    if size > max_bytes:
                        raise TooBig("the file is too large", 200)
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            os.replace(partial, dest)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise

    def close(self) -> None:
        self._client.close()

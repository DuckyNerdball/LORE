"""A small pg_catalog.csv (the real file's columns and quirks) and a fake
mirror, for the free-classics tests. No network: the mirror is an
httpx.MockTransport."""
from __future__ import annotations

from pathlib import Path

import httpx

from lore.gutenberg.net import ClassicsSettings, Fetcher

HEADER = "Text#,Type,Issued,Title,Language,Authors,Subjects,LoCC,Bookshelves\n"
ROWS = (
    '84,Text,1993-10-01,"Frankenstein; Or, The Modern Prometheus",en,'
    '"Shelley, Mary Wollstonecraft, 1797-1851","Science fiction; Horror tales; Frankenstein\'s monster '
    '(Fictitious character) -- Fiction",PR,"Gothic Fiction; Category: Novels"\n'
    '1342,Text,1998-06-01,Pride and Prejudice,en,"Austen, Jane, 1775-1817",'
    '"Courtship -- Fiction; England -- Fiction",PR,Best Books Ever Listings\n'
    '2,Text,1972-12-01,"The United States Bill of Rights\n'
    'The Ten Original Amendments to the Constitution of the United States",en,United States,'
    '"Civil rights -- United States -- Sources",JK; KF,Politics\n'
    '1661,Text,1999-03-01,The Adventures of Sherlock Holmes,en,'
    '"Doyle, Arthur Conan, 1859-1930; Paget, Sidney, 1860-1908 [Illustrator]",'
    '"Detective and mystery stories, English; Holmes, Sherlock (Fictitious character) -- Fiction",PR,\n'
    '17489,Text,2006-01-07,Les misérables Tome I: Fantine,fr,"Hugo, Victor, 1802-1885",'
    '"Historical fiction",PQ,FR Littérature\n'
    '19513,Sound,2006-10-10,Frankenstein (audio),en,"Shelley, Mary Wollstonecraft, 1797-1851",,,\n'
    '42324,Text,2013-03-14,"Frankenstein; or, the Modern Prometheus. Volume 1 (of 3)",en,'
    '"Shelley, Mary Wollstonecraft, 1797-1851; Shelley, Percy Bysshe, 1792-1822 [Editor]",'
    '"Science fiction",PR,\n'
    '6130,Text,2004-07-01,The Iliad,"en; grc","Homer, 751? BCE-651? BCE; Butler, Samuel, 1835-1902 [Translator]",'
    '"Epic poetry, Greek",PA,\n'
    'x9,Text,2004-07-01,Bad id,en,Someone,,,\n'
)
CSV = HEADER + ROWS


INDEX_URL = "https://raw.example/LORE/gutenberg-catalog/catalog.jsonl.gz"


def settings(mirror: str = "https://mirror.test/gutenberg/", catalog: str = "",
             index_url: str = "") -> ClassicsSettings:
    """No prebuilt catalogue unless asked for (INDEX_URL, served by FakeMirror)."""
    return ClassicsSettings(enabled=True, mirror=mirror,
                            catalog=catalog or mirror + "cache/epub/feeds/", index_url=index_url)


class FakeMirror:
    """The mirror's files by path; records every request."""

    def __init__(self, files: dict[str, bytes] | None = None, *, last_modified="Sun, 08 Nov 2026 22:43:51 GMT"):
        self.files = dict(files or {})
        self.requests: list[httpx.Request] = []
        self.last_modified = last_modified
        self.fail: dict[str, list[int]] = {}   # path -> statuses to answer first

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        queued = self.fail.get(path)
        if queued:
            status = queued.pop(0)
            if status == 0:
                raise httpx.ConnectError("down")
            return httpx.Response(status)
        if path not in self.files:
            return httpx.Response(404)
        since = request.headers.get("if-modified-since")
        etag = f'"{hash(self.files[path]) & 0xffffffff:x}"'
        if (since and since == self.last_modified) or request.headers.get("if-none-match") == etag:
            return httpx.Response(304)
        return httpx.Response(200, content=self.files[path],
                              headers={"Last-Modified": self.last_modified, "ETag": etag})

    def fetcher(self, s: ClassicsSettings | None = None) -> Fetcher:
        return Fetcher(s or settings(), httpx.MockTransport(self.handler), sleep=lambda _: None)

    @property
    def paths(self) -> list[str]:
        return [r.url.path for r in self.requests]


def catalog_path(prefix: str = "/gutenberg/") -> str:
    return prefix + "cache/epub/feeds/pg_catalog.csv"


def epub_path(n: int, kind: str = "", prefix: str = "/gutenberg/") -> str:
    """kind "": the text-only pg<n>.epub LORE asks for first; "-images-3", "-images"."""
    return f"{prefix}cache/epub/{n}/pg{n}{kind}.epub"


def gutenberg_epub(tmp: Path, title: str = "Frankenstein") -> bytes:
    """A small EPUB with a Gutenberg-style header, as the mirror would serve it."""
    from tests.fixtures import make_epub
    body = ("<p>The Project Gutenberg eBook of " + title + ". This ebook is for the use of"
            " anyone anywhere in the United States and most other parts of the world.</p>"
            + "<p>" + " ".join(f"{title} sentence {i} with words in it." for i in range(60)) + "</p>")
    path = make_epub(tmp / f"{title}-pg.epub", title + " (file title)", "Shelley, Mary",
                     [("Letter 1", body), ("Chapter 1", body.replace("sentence", "line"))])
    return path.read_bytes()


INDEX_PATH = "/LORE/gutenberg-catalog/catalog.jsonl.gz"


def prebuilt_bytes(tmp: Path, csv_text: str = CSV) -> bytes:
    """The prebuilt catalogue the workflow would publish for `csv_text`."""
    from lore.gutenberg import catalog
    out = tmp / "prebuilt" / "catalog.jsonl.gz"
    catalog.export_jsonl_gz(catalog.parse_csv_text(csv_text), out)
    return out.read_bytes()

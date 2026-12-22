"""A book's cover: each place it is found, books with none, the cache, and whose books a reader can see."""
import io
import os
import zipfile

import pytest
from fastapi.testclient import TestClient

from lore.db.sqlite import open_db
from lore.ingest import cover
from lore.tenancy import config_for
from lore.web.app import create_app
from tests.auth_fixtures import ACT_AS as HEADER, ActAsClient, make_app
from tests.central_fixtures import central_sessions
from tests.mcp_fixtures import build_store_triple

PNG = b"\x89PNG\r\n\x1a\n" + b"cover"
JPG = b"\xff\xd8\xff" + b"other"


def make_epub(path, manifest="", meta="", guide="", spine="p1", files=None):
    opf = (f'<package xmlns="http://www.idpf.org/2007/opf"><metadata>{meta}</metadata><manifest>'
           f'<item id="p1" href="text/one.xhtml" media-type="application/xhtml+xml"/>{manifest}</manifest>'
           f'<spine><itemref idref="{spine}"/></spine><guide>{guide}</guide></package>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("META-INF/container.xml",
                   '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                   '<rootfile full-path="OPS/book.opf"/></rootfiles></container>')
        z.writestr("OPS/book.opf", opf)
        for name, data in {"text/one.xhtml": "<html><body><p>Text.</p></body></html>", **(files or {})}.items():
            z.writestr(f"OPS/{name}", data)
    return path


ITEM = '<item id="c" href="img/c%20x.png" media-type="image/png" {}/>'
IMAGES = {"img/c x.png": PNG}


@pytest.mark.parametrize("parts", [
    dict(manifest=ITEM.format('properties="cover-image"'), files=IMAGES),
    dict(manifest=ITEM.format(""), meta='<meta name="cover" content="c"/>', files=IMAGES),
    dict(guide='<reference type="cover" href="img/c%20x.png"/>', files=IMAGES),
    dict(guide='<reference type="cover" href="text/cover.xhtml#top"/>',
         files={**IMAGES, "text/cover.xhtml": '<img src="../img/c%20x.png">'}),
    dict(files={**IMAGES, "text/one.xhtml": '<svg><image xlink:href="../img/c%20x.png"/></svg>'}),
], ids=["cover-image", "meta", "guide-image", "guide-page", "first-page"])
def test_each_way_a_cover_is_named(tmp_path, parts):
    assert cover.epub_cover(make_epub(tmp_path / "b.epub", **parts)) == (PNG, "png")


def test_the_manifest_cover_wins_over_the_first_page(tmp_path):
    path = make_epub(tmp_path / "b.epub", manifest=ITEM.format('properties="cover-image"'),
                     files={**IMAGES, "img/first.jpg": JPG, "text/one.xhtml": '<img src="../img/first.jpg">'})
    assert cover.epub_cover(path) == (PNG, "png")


def test_markup_with_entity_declarations_is_not_parsed(tmp_path):
    bomb = make_epub(tmp_path / "b.epub", manifest=ITEM.format('properties="cover-image"'), files=IMAGES)
    with zipfile.ZipFile(bomb, "a") as z:  # a later copy of the OPF, with an entity, is the one read
        z.writestr("OPS/book.opf", '<!DOCTYPE p [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]><package/>')
    assert cover.epub_cover(bomb) is None


def test_no_cover(tmp_path, monkeypatch):
    assert cover.epub_cover(make_epub(tmp_path / "a.epub")) is None
    # Not an image whatever it is called, a path out of the zip, not a zip at all.
    svg = make_epub(tmp_path / "b.epub", manifest=ITEM.format('properties="cover-image"'),
                    files={"img/c x.png": b"<svg/>", "text/one.xhtml": '<img src="../../../etc/passwd">'})
    assert cover.epub_cover(svg) is None
    (tmp_path / "c.epub").write_bytes(b"not a zip")
    assert cover.epub_cover(tmp_path / "c.epub") is None
    # Larger than the cap.
    big = make_epub(tmp_path / "d.epub", manifest=ITEM.format('properties="cover-image"'), files=IMAGES)
    monkeypatch.setattr(cover, "MAX_COVER_BYTES", len(PNG) - 1)
    assert cover.epub_cover(big) is None


def _shelve(config, book_id, path):
    config.inbox_dir.mkdir(parents=True, exist_ok=True)
    conn = open_db(config.sqlite_path)
    with conn:
        conn.execute("UPDATE books SET file_path = ? WHERE id = ?", (str(path), book_id))
    conn.close()


@pytest.fixture
def config(tmp_path):
    cfg = build_store_triple(tmp_path, books=[("b1", "One"), ("b2", "Two")])
    cfg.inbox_dir.mkdir(parents=True, exist_ok=True)
    _shelve(cfg, "b1", make_epub(cfg.inbox_dir / "one.epub", manifest=ITEM.format('properties="cover-image"'),
                                 files=IMAGES))
    (cfg.inbox_dir / "two.pdf").write_bytes(b"%PDF-1.7")
    _shelve(cfg, "b2", cfg.inbox_dir / "two.pdf")
    return cfg


def _client(config):
    return TestClient(create_app(config), base_url="http://127.0.0.1:8766")


def test_served_cached_and_revalidated(config, monkeypatch):
    client = _client(config)
    r = client.get("/api/books/b1/cover")
    assert r.status_code == 200 and r.content == PNG and r.headers["content-type"] == "image/png"
    assert "max-age=2592000" in r.headers["cache-control"]
    again = client.get("/api/books/b1/cover", headers={"If-None-Match": r.headers["etag"]})
    assert again.status_code == 304

    real, reads = cover.epub_cover, []
    monkeypatch.setattr(cover, "epub_cover", lambda path: reads.append(path) or real(path))
    assert client.get("/api/books/b1/cover").content == PNG and reads == []
    # A changed file is read again, and only its own version stays cached.
    os.utime(config.inbox_dir / "one.epub", ns=(1, 1))
    assert client.get("/api/books/b1/cover").headers["etag"] == '"b1-1"' and len(reads) == 1
    assert [p.name for p in cover.cache_dir(config.data_dir).iterdir()] == ["b1-1.png"]


@pytest.mark.parametrize("book", ["b2", "nope"])
def test_404_for_a_pdf_and_an_unknown_book(config, book):
    assert _client(config).get(f"/api/books/{book}/cover").status_code == 404


def test_a_reader_gets_only_their_own_covers(tmp_path):
    sessions, _ = central_sessions(tmp_path, users=("alice", "bob"))
    root = build_store_triple(tmp_path / "root", books=[])
    alice = config_for(root, "alice")
    build_store_triple(tmp_path, books=[("b1", "One")], data_dir=alice.data_dir)
    alice.inbox_dir.mkdir(parents=True, exist_ok=True)
    _shelve(alice, "b1", make_epub(alice.inbox_dir / "one.epub", manifest=ITEM.format('properties="cover-image"'),
                                   files=IMAGES))
    app = make_app(root, sessions)
    client = ActAsClient(app, sessions)
    assert client.get("/api/books/b1/cover", headers={HEADER: "alice"}).content == PNG
    assert client.get("/api/books/b1/cover", headers={HEADER: "bob"}).status_code == 404
    assert TestClient(app, base_url="http://127.0.0.1:8766").get("/api/books/b1/cover").status_code == 401


def test_a_project_gutenberg_epub(tmp_path):
    # As gutenberg.org builds them: the cover meta, and a first page that wraps the image in SVG.
    path = make_epub(tmp_path / "pg.epub", meta='<meta name="cover" content="item1"/>', spine="coverpage-wrapper",
                     manifest='<item href="1184/cover.jpg" id="item1" media-type="image/jpeg"/>'
                              '<item href="wrap0000.xhtml" id="coverpage-wrapper" media-type="application/xhtml+xml"/>',
                     files={"1184/cover.jpg": JPG, "wrap0000.xhtml":
                            '<html xmlns="http://www.w3.org/1999/xhtml"><body><svg><image xlink:href="1184/cover.jpg"/>'
                            '</svg></body></html>'})
    assert cover.epub_cover(path) == (JPG, "jpg")

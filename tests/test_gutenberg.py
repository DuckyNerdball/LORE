"""Free classics, below the web: the catalogue index, its refresh, the
guarded fetcher and the EPUB cache. No network (tests.gutenberg_fixtures)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from lore.config import LoreConfig
from lore.gutenberg import books, catalog
from lore.gutenberg.net import (USER_AGENT, ClassicsSettings, FetchError, Fetcher,
                                landing_page)
from tests.gutenberg_fixtures import (CSV, INDEX_PATH, INDEX_URL, FakeMirror, catalog_path,
                                      epub_path, gutenberg_epub, prebuilt_bytes, settings)

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)


# --- parsing ---------------------------------------------------------------------

def test_the_csv_gives_text_entries_with_clean_titles_and_authors():
    entries = {e.id: e for e in catalog.parse_csv_text(CSV)}
    assert sorted(entries) == [2, 84, 1342, 1661, 6130, 17489, 42324]  # no Sound, no bad id
    assert entries[84].title == "Frankenstein; Or, The Modern Prometheus"
    assert entries[84].authors == ("Mary Wollstonecraft Shelley",)
    assert entries[84].languages == ("en",)
    assert entries[84].subjects[0] == "Science fiction"
    assert entries[84].downloads is None                       # the CSV has no counts
    assert entries[2].title.startswith("The United States Bill of Rights: The Ten")
    assert entries[2].authors == ("United States",)
    assert entries[1661].authors == ("Arthur Conan Doyle",)    # not the illustrator
    assert entries[6130].authors == ("Homer",) and entries[6130].languages == ("en", "grc")
    assert entries[42324].authors == ("Mary Wollstonecraft Shelley",)


def test_a_file_without_the_columns_is_refused():
    with pytest.raises(catalog.CatalogError):
        catalog.parse_csv_text("id,name\n1,x\n")


def test_author_names():
    assert catalog.author_name("Kennedy, John F. (John Fitzgerald), 1917-1963") == "John F. Kennedy"
    assert catalog.author_name("King, Martin Luther, Jr., 1929-1968") == "Martin Luther King Jr."
    assert catalog.author_name("Anonymous") == "Anonymous"


# --- the index -------------------------------------------------------------------

@pytest.fixture
def root(tmp_path):
    r = tmp_path / "root"
    catalog.build_index(catalog.parse_csv_text(CSV), catalog.index_path(r))
    return r


def test_search_matches_title_and_author_words_as_prefixes(root):
    assert [b["id"] for b in catalog.search(root, "frankenstein")] == [84, 42324]
    assert [b["id"] for b in catalog.search(root, "Frank prometh")] == [84, 42324]
    assert [b["id"] for b in catalog.search(root, "austen")] == [1342]
    assert [b["id"] for b in catalog.search(root, "doyle holmes")] == [1661]
    hit = catalog.search(root, "pride")[0]
    assert hit == {"id": 1342, "title": "Pride and Prejudice", "authors": ["Jane Austen"],
                   "languages": ["en"], "subjects": ["Courtship -- Fiction", "England -- Fiction"],
                   "downloads": None}


def test_search_by_language_and_diacritics(root):
    assert [b["id"] for b in catalog.search(root, "miserables")] == [17489]
    assert catalog.search(root, "hugo", language="en") == []
    assert [b["id"] for b in catalog.search(root, "hugo", language="fr")] == [17489]
    assert [b["id"] for b in catalog.search(root, "iliad", language="grc")] == [6130]


def test_search_takes_no_query_syntax(root):
    for odd in ('"', "AND", "title:x", "NEAR(a b)", "*", "-", "a", ""):
        assert isinstance(catalog.search(root, odd), list)
    assert catalog.search(root, "frank", language="en' OR 1=1 --") is not None
    assert len(catalog.search(root, "the", limit=10_000)) <= catalog.MAX_RESULTS


def test_get_and_languages(root):
    assert catalog.get(root, 84)["title"].startswith("Frankenstein")
    assert catalog.get(root, 999) is None
    assert catalog.languages(root)[0] == {"code": "en", "count": 6}


def test_no_index_yet(tmp_path):
    assert catalog.search(tmp_path, "x") is None and catalog.get(tmp_path, 1) is None
    assert catalog.status(tmp_path, NOW)["state"] == "preparing"


# --- the refresh -----------------------------------------------------------------

def test_a_refresh_builds_the_index_from_the_mirror(tmp_path):
    mirror = FakeMirror({catalog_path(): CSV.encode()})
    assert catalog.refresh(tmp_path, mirror.fetcher(), now=NOW) == "updated"
    assert [b["id"] for b in catalog.search(tmp_path, "frankenstein")] == [84, 42324]
    assert mirror.paths == [catalog_path()]
    assert mirror.requests[0].headers["user-agent"] == USER_AGENT
    assert "github.com/Jatin-Roopchandani/LORE" in USER_AGENT
    s = catalog.status(tmp_path, NOW)
    assert s["state"] == "ready" and s["books"] == 7
    assert not list(catalog.catalog_dir(tmp_path).glob("*download*"))   # no download left


def test_a_killed_refresh_leaves_nothing_behind_the_next_one(tmp_path):
    left = catalog.catalog_dir(tmp_path) / ".pg_catalog.csv.download.999.part"
    left.parent.mkdir(parents=True)
    left.write_bytes(b"half")
    mirror = FakeMirror({catalog_path(): CSV.encode()})
    assert catalog.refresh(tmp_path, mirror.fetcher(), now=NOW) == "updated"
    assert not left.exists()


def test_refresh_is_weekly_and_conditional(tmp_path):
    mirror = FakeMirror({catalog_path(): CSV.encode()})
    catalog.refresh(tmp_path, mirror.fetcher(), now=NOW)
    assert catalog.refresh(tmp_path, mirror.fetcher(), now=NOW + timedelta(days=6)) == "fresh"
    assert len(mirror.requests) == 1
    later = NOW + timedelta(days=8)
    assert catalog.is_due(tmp_path, later)
    assert catalog.refresh(tmp_path, mirror.fetcher(), now=later) == "unchanged"
    assert mirror.requests[-1].headers["if-modified-since"] == mirror.last_modified
    assert not catalog.is_due(tmp_path, later + timedelta(days=1))


def test_a_failed_refresh_keeps_the_old_index_and_waits(tmp_path):
    mirror = FakeMirror({catalog_path(): CSV.encode()})
    catalog.refresh(tmp_path, mirror.fetcher(), now=NOW)
    later = NOW + timedelta(days=8)
    mirror.fail[catalog_path()] = [503, 503, 503]
    assert catalog.refresh(tmp_path, mirror.fetcher(), now=later) == "failed"
    assert len(mirror.requests) == 4                            # three tries
    assert [b["id"] for b in catalog.search(tmp_path, "austen")] == [1342]
    state = catalog.read_state(tmp_path)
    assert state["error"] and state["rows"] == 7
    assert not catalog.is_due(tmp_path, later + timedelta(hours=1))
    assert catalog.is_due(tmp_path, later + catalog.RETRY_AFTER)


def test_a_retry_after_a_dropped_connection_succeeds(tmp_path):
    mirror = FakeMirror({catalog_path(): CSV.encode()})
    mirror.fail[catalog_path()] = [0, 502]
    assert catalog.refresh(tmp_path, mirror.fetcher(), now=NOW) == "updated"


@pytest.mark.parametrize("bad", [b"<html>maintenance</html>", b"Text#,Title\n", b"\xff\xfe\x00junk"])
def test_a_bad_or_shrunken_file_never_replaces_a_good_index(tmp_path, bad):
    mirror = FakeMirror({catalog_path(): CSV.encode()})
    catalog.refresh(tmp_path, mirror.fetcher(), now=NOW)
    mirror.files[catalog_path()] = bad
    mirror.last_modified = "Sun, 15 Nov 2026 00:00:00 GMT"
    assert catalog.refresh(tmp_path, mirror.fetcher(), now=NOW, force=True) == "failed"
    assert [b["id"] for b in catalog.search(tmp_path, "austen")] == [1342]


def test_no_catalogue_and_a_failure_is_unavailable_for_a_while(tmp_path):
    mirror = FakeMirror({})
    assert catalog.refresh(tmp_path, mirror.fetcher(), now=NOW) == "failed"
    assert catalog.status(tmp_path, NOW + timedelta(hours=1))["state"] == "unavailable"
    assert catalog.status(tmp_path, NOW + catalog.RETRY_AFTER)["state"] == "preparing"


def test_refresh_soon_starts_once_in_the_background(tmp_path):
    mirror = FakeMirror({catalog_path(): CSV.encode()})
    thread = catalog.refresh_soon(tmp_path, mirror.fetcher, lambda: NOW)
    thread.join(10)
    assert catalog.status(tmp_path, NOW)["state"] == "ready"
    assert catalog.refresh_soon(tmp_path, mirror.fetcher, lambda: NOW) is None


def test_the_catalogue_can_come_from_another_allowed_host(tmp_path):
    s = settings(catalog="https://feeds.test/pg/")
    mirror = FakeMirror({"/pg/pg_catalog.csv": CSV.encode()})
    assert catalog.refresh(tmp_path, mirror.fetcher(s), now=NOW) == "updated"
    assert str(mirror.requests[0].url) == "https://feeds.test/pg/pg_catalog.csv"


# --- the fetcher: only the configured hosts ---------------------------------------

def test_the_fetcher_refuses_other_hosts_and_redirects_off_them(tmp_path):
    seen = []

    def handler(request):
        seen.append(str(request.url))
        if request.url.path.endswith("hop"):
            return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest"})
        if request.url.path.endswith("same"):
            return httpx.Response(301, headers={"Location": "/gutenberg/ok"})
        return httpx.Response(200, content=b"PK\x03\x04ok")
    f = Fetcher(settings(), httpx.MockTransport(handler), sleep=lambda _: None)
    with pytest.raises(FetchError):
        f.download("https://evil.test/x", tmp_path / "x", max_bytes=100)
    with pytest.raises(FetchError):
        f.download("http://mirror.test/gutenberg/x", tmp_path / "x", max_bytes=100)  # other scheme
    with pytest.raises(FetchError):
        f.download("https://mirror.test/gutenberg/hop", tmp_path / "x", max_bytes=100)
    assert not any("169.254" in u for u in seen)
    assert f.download("https://mirror.test/gutenberg/same", tmp_path / "y", max_bytes=100).status == 200
    assert (tmp_path / "y").read_bytes() == b"PK\x03\x04ok"


def test_the_fetcher_caps_the_size(tmp_path):
    f = Fetcher(settings(), httpx.MockTransport(lambda r: httpx.Response(200, content=b"x" * 500)),
                sleep=lambda _: None)
    with pytest.raises(FetchError):
        f.download("https://mirror.test/gutenberg/big", tmp_path / "big", max_bytes=100)
    assert not list(tmp_path.iterdir())


def test_settings_from_config_and_env():
    cfg = LoreConfig()
    d = ClassicsSettings.from_config(cfg, {})
    assert d.mirror == "https://gutenberg.pglaf.org/" and d.enabled
    assert d.catalog == "https://gutenberg.pglaf.org/cache/epub/feeds/"
    cfg = LoreConfig.model_validate({"classics": {"mirror": "https://m.example/pg", "enabled": False}})
    s = ClassicsSettings.from_config(cfg, {})
    assert s.mirror == "https://m.example/pg/" and not s.enabled
    s = ClassicsSettings.from_config(cfg, {"LORE_GUTENBERG_MIRROR": "http://lan.box/gutenberg/",
                                           "LORE_GUTENBERG_CATALOG": "https://gutenberg.org/cache/epub/feeds",
                                           "LORE_FREE_CLASSICS": "1"})
    assert s.mirror == "http://lan.box/gutenberg/" and s.enabled
    assert s.catalog == "https://gutenberg.org/cache/epub/feeds/"
    for bad in ("ftp://x/", "https://user:pw@x/", "https://x/?a=1", "x"):
        with pytest.raises(ValueError):
            ClassicsSettings.from_config(cfg, {"LORE_GUTENBERG_MIRROR": bad})
    with pytest.raises(Exception):
        LoreConfig.model_validate({"classics": {"api_key": "x"}})


def test_the_landing_page_is_built_from_a_number():
    assert landing_page(84) == "https://www.gutenberg.org/ebooks/84"


# --- the EPUB cache --------------------------------------------------------------

def test_an_epub_is_fetched_once_and_kept_unmodified(tmp_path):
    data = gutenberg_epub(tmp_path)
    mirror = FakeMirror({epub_path(84): data})
    root = tmp_path / "root"
    path = books.fetch_epub(root, mirror.fetcher(), 84, max_bytes=10**7)
    assert path.read_bytes() == data and path == books.cache_dir(root) / "84.epub"
    again = books.fetch_epub(root, mirror.fetcher(), 84, max_bytes=10**7)
    assert again == path and mirror.paths == [epub_path(84)]


def test_the_text_only_epub_comes_first_then_the_editions_with_images(tmp_path):
    data = gutenberg_epub(tmp_path)
    mirror = FakeMirror({epub_path(84, "-images"): data, epub_path(84, "-images-3"): b"PK\x03\x04big"})
    path = books.fetch_epub(tmp_path, mirror.fetcher(), 84, max_bytes=10**7)
    assert path.read_bytes() == b"PK\x03\x04big"            # EPUB 3 with images before the old one
    assert mirror.paths == [epub_path(84), epub_path(84, "-images-3")]
    mirror = FakeMirror({epub_path(85, "-images"): data, epub_path(85): b"PK\x03\x04small"})
    assert books.fetch_epub(tmp_path, mirror.fetcher(), 85, max_bytes=10**7).read_bytes() == b"PK\x03\x04small"
    assert mirror.paths == [epub_path(85)]                      # the text-only one, first
    mirror = FakeMirror({epub_path(86, "-images"): data})
    assert books.fetch_epub(tmp_path, mirror.fetcher(), 86, max_bytes=10**7).read_bytes() == data
    assert mirror.paths == [epub_path(86), epub_path(86, "-images-3"), epub_path(86, "-images")]


def test_no_epub_down_mirror_not_an_epub_and_too_big(tmp_path):
    mirror = FakeMirror({})
    with pytest.raises(books.NotOnMirror):
        books.fetch_epub(tmp_path, mirror.fetcher(), 84, max_bytes=10**7)
    mirror.fail[epub_path(84)] = [503, 503, 503]
    with pytest.raises(books.MirrorUnavailable):
        books.fetch_epub(tmp_path, mirror.fetcher(), 84, max_bytes=10**7)
    mirror.files[epub_path(85)] = b"<html>not a book</html>"
    with pytest.raises(books.MirrorUnavailable):
        books.fetch_epub(tmp_path, mirror.fetcher(), 85, max_bytes=10**7)
    mirror.files[epub_path(86)] = b"PK\x03\x04" + b"x" * 1000
    with pytest.raises(books.BookTooBig):
        books.fetch_epub(tmp_path, mirror.fetcher(), 86, max_bytes=100)
    assert not list(books.cache_dir(tmp_path).glob("*.epub"))
    with pytest.raises(books.NotOnMirror):
        books.fetch_epub(tmp_path, mirror.fetcher(), 0, max_bytes=100)


def test_the_cache_keeps_the_most_recent(tmp_path, monkeypatch):
    monkeypatch.setattr(books, "MAX_CACHED", 2)
    mirror = FakeMirror({epub_path(n): b"PK\x03\x04" + bytes([n]) for n in (1, 2, 3)})
    import os
    for n in (1, 2, 3):
        got = books.fetch_epub(tmp_path, mirror.fetcher(), n, max_bytes=100)
        # Three fetches can land in one filesystem clock tick (ext4: ~4 ms),
        # which made "least recently used" a coin toss; real fetches are
        # seconds apart. Give each its own moment.
        os.utime(got, (1_000_000 + n, 1_000_000 + n))
    assert sorted(p.name for p in books.cache_dir(tmp_path).glob("*.epub")) == ["2.epub", "3.epub"]


def test_state_file_is_json(tmp_path):
    mirror = FakeMirror({catalog_path(): CSV.encode()})
    catalog.refresh(tmp_path, mirror.fetcher(), now=NOW)
    assert json.loads((catalog.catalog_dir(tmp_path) / "state.json").read_text())["rows"] == 7


def test_the_cli_refreshes_the_catalogue(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from lore.cli import app
    from lore.gutenberg import net
    mirror = FakeMirror({"/cache/epub/feeds/pg_catalog.csv": CSV.encode()})
    real = net.Fetcher.__init__

    def fake(self, settings, transport=None, **kw):
        real(self, settings, httpx.MockTransport(mirror.handler), sleep=lambda _: None)
    monkeypatch.setattr(net.Fetcher, "__init__", fake)
    monkeypatch.setenv("LORE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LORE_GUTENBERG_INDEX_URL", "")       # the CSV only
    monkeypatch.setenv("LORE_CONFIG", str(tmp_path / "none.toml"))
    r = CliRunner().invoke(app, ["classics", "refresh"])
    assert r.exit_code == 0, r.output
    assert "7 books" in r.output
    assert str(mirror.requests[0].url) == "https://gutenberg.pglaf.org/cache/epub/feeds/pg_catalog.csv"
    r = CliRunner().invoke(app, ["classics", "refresh"])
    assert "up to date" in r.output



# --- the prebuilt catalogue -------------------------------------------------------

@pytest.fixture
def few_rows(monkeypatch):
    monkeypatch.setattr(catalog, "MIN_PREBUILT_ROWS", 3)


def test_the_prebuilt_catalogue_round_trips(tmp_path):
    out = tmp_path / "c.jsonl.gz"
    assert catalog.export_jsonl_gz(catalog.parse_csv_text(CSV), out) == 7
    again = catalog.read_jsonl_gz(out, min_rows=7)
    assert again == catalog.parse_csv_text(CSV)
    first = out.read_bytes()
    catalog.export_jsonl_gz(catalog.parse_csv_text(CSV), out)
    assert out.read_bytes() == first                          # deterministic
    with pytest.raises(catalog.CatalogError):
        catalog.export_jsonl_gz(catalog.parse_csv_text(CSV), out, min_rows=8)


def _gz(lines: list[str]) -> bytes:
    import gzip
    return gzip.compress("".join(line + "\n" for line in lines).encode())


@pytest.mark.parametrize("body", [
    b"not gzip",
    _gz(['{"format": 2, "rows": 1}', '[1, "A", [], ["en"], [], null]']),
    _gz(['{"format": 1, "rows": 2}', '[1, "A", [], ["en"], [], null]']),          # one short
    _gz(['{"format": 1, "rows": 1}', '["1", "A", [], ["en"], [], null]']),        # id as text
    _gz(['{"format": 1, "rows": 1}', '[1, "", [], ["en"], [], null]']),           # no title
    _gz(['{"format": 1, "rows": 1}', '[1, "A", "x", ["en"], [], null]']),         # authors not a list
    _gz(['{"format": 1, "rows": 1}', '[1, "A", [], ["en"], [], null]', '[2, "B", [], [], [], null]']),
    _gz(['{"format": 1, "rows": 99999999}']),
])
def test_a_malformed_prebuilt_catalogue_is_refused(tmp_path, body):
    path = tmp_path / "c.gz"
    path.write_bytes(body)
    with pytest.raises(catalog.CatalogError):
        catalog.read_jsonl_gz(path, min_rows=1)


def test_a_short_prebuilt_catalogue_is_refused(tmp_path):
    path = tmp_path / "c.gz"
    path.write_bytes(prebuilt_bytes(tmp_path))
    with pytest.raises(catalog.CatalogError, match="at least"):
        catalog.read_jsonl_gz(path)                           # the real minimum: 40,000


def test_the_prebuilt_catalogue_comes_first_and_is_conditional(tmp_path, few_rows):
    mirror = FakeMirror({INDEX_PATH: prebuilt_bytes(tmp_path), catalog_path(): CSV.encode()})
    root = tmp_path / "root"
    f = mirror.fetcher(settings(index_url=INDEX_URL))
    assert catalog.refresh(root, f, now=NOW) == "updated"
    assert [str(r.url) for r in mirror.requests] == [INDEX_URL]     # never the CSV
    assert [b["id"] for b in catalog.search(root, "frankenstein")] == [84, 42324]
    assert catalog.read_state(root)["source"] == "prebuilt"
    later = NOW + timedelta(days=8)
    assert catalog.refresh(root, f, now=later) == "unchanged"
    assert mirror.requests[-1].headers["if-none-match"]


@pytest.mark.parametrize("trouble", ["missing", "down", "malformed", "short"])
def test_without_a_good_prebuilt_catalogue_the_csv_is_used(tmp_path, few_rows, trouble):
    mirror = FakeMirror({catalog_path(): CSV.encode()})
    if trouble == "down":
        mirror.files[INDEX_PATH] = prebuilt_bytes(tmp_path)
        mirror.fail[INDEX_PATH] = [503, 503, 503]
    elif trouble == "malformed":
        mirror.files[INDEX_PATH] = b"<html>rate limited</html>"
    elif trouble == "short":
        mirror.files[INDEX_PATH] = prebuilt_bytes(tmp_path, CSV.split("1342,")[0])  # one book
    root = tmp_path / "root"
    assert catalog.refresh(root, mirror.fetcher(settings(index_url=INDEX_URL)), now=NOW) == "updated"
    assert mirror.paths[-1] == catalog_path()
    assert catalog.read_state(root)["source"] == "csv"
    assert catalog.status(root, NOW)["books"] == 7


def test_a_failed_prebuilt_catalogue_keeps_the_old_index(tmp_path, few_rows):
    mirror = FakeMirror({INDEX_PATH: prebuilt_bytes(tmp_path)})
    root = tmp_path / "root"
    f = mirror.fetcher(settings(index_url=INDEX_URL))
    catalog.refresh(root, f, now=NOW)
    mirror.files[INDEX_PATH] = b"junk"
    assert catalog.refresh(root, f, now=NOW, force=True) == "failed"   # and no CSV either
    assert "prebuilt" in catalog.read_state(root)["error"]
    assert [b["id"] for b in catalog.search(root, "austen")] == [1342]


def test_the_prebuilt_catalogues_host_is_allowed_for_that_address_only(tmp_path):
    f = Fetcher(settings(index_url=INDEX_URL),
                httpx.MockTransport(lambda r: httpx.Response(200, content=b"x")), sleep=lambda _: None)
    assert f.download(INDEX_URL, tmp_path / "a", max_bytes=10).status == 200
    for other in ("https://raw.example/LORE/main/evil", "https://raw.example/other.gz",
                  INDEX_URL + "x", INDEX_URL.replace("https:", "http:")):
        with pytest.raises(FetchError):
            f.download(other, tmp_path / "b", max_bytes=10)


def test_the_index_setting():
    cfg = LoreConfig()
    assert ClassicsSettings.from_config(cfg, {}).index_url == (
        "https://raw.githubusercontent.com/Jatin-Roopchandani/LORE/gutenberg-catalog/catalog.jsonl.gz")
    assert ClassicsSettings.from_config(cfg, {"LORE_GUTENBERG_INDEX_URL": ""}).index_url == ""
    own = LoreConfig.model_validate({"classics": {"index_url": "https://my.box/c.jsonl.gz"}})
    assert ClassicsSettings.from_config(own, {}).index_url == "https://my.box/c.jsonl.gz"
    for bad in ("https://my.box/", "ftp://x/c.gz", "https://x/c.gz?a=1"):
        with pytest.raises(ValueError):
            ClassicsSettings.from_config(cfg, {"LORE_GUTENBERG_INDEX_URL": bad})


def test_the_cli_exports_the_prebuilt_catalogue(tmp_path):
    from typer.testing import CliRunner

    from lore.cli import app
    src = tmp_path / "pg_catalog.csv"
    src.write_text(CSV)
    out = tmp_path / "out" / "catalog.jsonl.gz"
    r = CliRunner().invoke(app, ["classics", "export", "--csv", str(src), "--out", str(out),
                                 "--min-rows", "5"])
    assert r.exit_code == 0, r.output
    assert "7 books" in r.output and len(catalog.read_jsonl_gz(out, min_rows=7)) == 7
    r = CliRunner().invoke(app, ["classics", "export", "--csv", str(src), "--out", str(out)])
    assert r.exit_code == 1 and "not exported" in r.output   # under the real minimum


# --- fetching in the background, with progress ---------------------------------------

def test_progress_is_visible_while_a_book_downloads(tmp_path):
    root = tmp_path / "root"
    seen = []
    body = b"PK\x03\x04" + b"x" * 300_000

    def handler(request):
        if not request.url.path.endswith("/pg84.epub"):
            return httpx.Response(404)

        def stream():
            yield body[:100_000]
            seen.append(books.fetch_status(root, 84))     # from "another request", mid-download
            yield body[100_000:]
        return httpx.Response(200, content=stream(), headers={"Content-Length": str(len(body))})
    f = Fetcher(settings(), httpx.MockTransport(handler), sleep=lambda _: None)
    assert books.fetch_status(root, 84) == {"state": "idle"}
    assert books.run_fetch(root, f, 84, max_bytes=10**7) == {"state": "ready"}
    (mid,) = seen
    assert mid["state"] == "fetching" and mid["total"] == len(body)
    assert 0 < mid["received"] <= len(body)
    assert not list(books.cache_dir(root).glob(".84.*.part"))
    assert not (books.cache_dir(root) / ".84.fetch.json").exists()


def test_a_failed_fetch_is_reported_for_a_while_then_retried(tmp_path):
    root = tmp_path / "root"
    mirror = FakeMirror({})
    assert books.run_fetch(root, mirror.fetcher(), 84, max_bytes=100) == {
        "state": "failed", "code": "not_on_mirror"}
    import time as _time
    assert books.fetch_status(root, 84, now=_time.time() + books.FAILED_FOR + 1) == {"state": "idle"}
    mirror.files[epub_path(84)] = b"PK\x03\x04ok"
    assert books.run_fetch(root, mirror.fetcher(), 84, max_bytes=100) == {"state": "ready"}
    mirror.fail[epub_path(85)] = [503, 503, 503]
    assert books.run_fetch(root, mirror.fetcher(), 85, max_bytes=100)["code"] == "mirror_unavailable"
    mirror.files[epub_path(86)] = b"PK\x03\x04" + b"x" * 500
    assert books.run_fetch(root, mirror.fetcher(), 86, max_bytes=100)["code"] == "too_large"


def test_one_fetch_per_book_across_processes(tmp_path):
    import fcntl
    import os as _os
    root = tmp_path / "root"
    books.cache_dir(root).mkdir(parents=True)
    fd = _os.open(books.cache_dir(root) / ".84.lock", _os.O_RDWR | _os.O_CREAT)
    fcntl.flock(fd, fcntl.LOCK_EX)                 # another process is fetching it
    try:
        mirror = FakeMirror({epub_path(84): b"PK\x03\x04ok"})
        out = books.run_fetch(root, mirror.fetcher(), 84, max_bytes=100)
        assert out["state"] == "fetching" and mirror.requests == []
    finally:
        _os.close(fd)

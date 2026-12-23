"""Free classics in the web app (lore.web.classics): search the catalogue,
add a book from the mirror as an upload would. Fake mirror, fake stages,
no network."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from lore.central import prefs
from lore.config import LoreConfig
from lore.db.sqlite import open_db
from lore.gutenberg import books, catalog
from lore.gutenberg.net import ClassicsSettings
from lore.ingest.upload_check import Limits
from lore.orchestrator import jobs
from lore.tenancy import config_for
from lore.web.app import create_app
from lore.web.upload import UploadSettings
from tests.auth_fixtures import BASE_URL, give_key, make_app, sign_in
from tests.central_fixtures import central_sessions
from tests.test_web_upload import auto_process
from tests.gutenberg_fixtures import (CSV, FakeMirror, catalog_path, epub_path,
                                      gutenberg_epub, settings)

NOW = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)
ADD = "/api/classics/add"


class FakeStage:
    def __init__(self, ran: list) -> None:
        self.name, self._ran = "chunk", ran

    def total(self, ctx):
        return 1

    def run(self, ctx, job_ctl):
        job_ctl.advance(1)
        self._ran.append(ctx.book_id)


def books_of(cfg: LoreConfig) -> list[dict]:
    conn = open_db(cfg.sqlite_path)
    try:
        return [dict(zip(("id", "title", "author", "source", "file_path"), r)) for r in conn.execute(
            "SELECT id, title, author, source, file_path FROM books ORDER BY created_at")]
    finally:
        conn.close()


def add(client, payload: dict):
    """POST add as the page does: while the book is fetched in the background,
    poll its progress; when it is ready, ask again. The last response."""
    r = client.post(ADD, json=payload)
    for _ in range(3):
        if r.status_code != 202 or "fetching" not in r.json():
            return r
        for _ in range(500):
            r = client.get(f"/api/classics/fetch/{payload['id']}")
            if r.json()["state"] not in ("fetching", "idle"):
                break
            time.sleep(0.01)
        if r.json()["state"] != "ready":
            return r
        r = client.post(ADD, json=payload)
    raise AssertionError("never added")


def wait_done(cfg: LoreConfig, book: str):
    for _ in range(300):
        conn = open_db(cfg.sqlite_path)
        try:
            job = jobs.get_job(conn, book)
        finally:
            conn.close()
        if job is not None and job.state in (jobs.DONE, jobs.FAILED):
            return job
        time.sleep(0.02)
    raise AssertionError("never finished")


@pytest.fixture
def mirror(tmp_path):
    return FakeMirror({catalog_path(): CSV.encode(),
                       epub_path(84): gutenberg_epub(tmp_path, "Frankenstein"),
                       epub_path(1342, "-images"): gutenberg_epub(tmp_path, "Pride")})


def ready(root: Path, mirror: FakeMirror) -> None:
    assert catalog.refresh(root, mirror.fetcher(), now=NOW) == "updated"
    mirror.requests.clear()


@pytest.fixture
def local(tmp_path, mirror):
    cfg = LoreConfig(data_dir=tmp_path / "lib")
    ran: list = []
    ready(cfg.data_dir, mirror)
    app = create_app(cfg, stages_factory=lambda c: [FakeStage(ran)], clock=lambda: NOW,
                     upload_settings=UploadSettings(checks=Limits(max_pages=50)),
                     classics_settings=settings(),
                     classics_transport=httpx.MockTransport(mirror.handler))
    client = TestClient(app, base_url="http://127.0.0.1:8766")
    auto_process(client)
    return client, cfg, ran


def test_search_lists_title_authors_language_and_the_landing_page(local):
    client, _, _ = local
    r = client.get("/api/classics/search", params={"q": "frankenstein"})
    assert r.status_code == 200
    body = r.json()
    assert body["state"] == "ready"
    assert body["results"][0] == {
        "id": 84, "title": "Frankenstein; Or, The Modern Prometheus",
        "authors": ["Mary Wollstonecraft Shelley"], "languages": ["en"],
        "url": "https://www.gutenberg.org/ebooks/84"}
    assert [b["id"] for b in client.get("/api/classics/search",
                                        params={"q": "hugo", "lang": "fr"}).json()["results"]] == [17489]
    status = client.get("/api/classics").json()
    assert status["state"] == "ready" and status["languages"][0]["code"] == "en"


def test_adding_a_classic_registers_it_like_an_upload_with_the_catalogue_metadata(local, mirror):
    client, cfg, ran = local
    r = add(client, {"id": 84, "world": "Gothic"})
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["title"] == "Frankenstein; Or, The Modern Prometheus"
    assert body["world"]["name"] == "Gothic"
    assert body["processing"] == {"state": "processing"}
    assert body["gutenberg"] == {"id": 84, "url": "https://www.gutenberg.org/ebooks/84"}
    (book,) = books_of(cfg)
    assert book["author"] == "Mary Wollstonecraft Shelley" and book["source"] == "gutenberg:84"
    stored = Path(book["file_path"])
    assert stored.parent == cfg.inbox_dir and len(stored.stem) == 32
    # unmodified: the library's copy is the mirror's file, byte for byte
    assert stored.read_bytes() == mirror.files[epub_path(84)]
    assert sorted(p.name for p in cfg.inbox_dir.iterdir()) == [stored.name]
    assert wait_done(cfg, body["book_id"]).state == jobs.DONE and ran == [body["book_id"]]
    listed = client.get("/api/books").json()["books"]
    assert listed[0]["gutenberg"] == {"id": 84, "url": "https://www.gutenberg.org/ebooks/84"}
    assert mirror.paths == [epub_path(84)]   # one request, to the mirror


def test_a_second_add_is_already_added_and_uses_the_cache(local, mirror):
    client, cfg, _ = local
    first = add(client, {"id": 84}).json()
    wait_done(cfg, first["book_id"])
    r = add(client, {"id": 84})
    assert r.status_code == 409 and r.json()["error"]["code"] == "already_added"
    assert r.json()["book_id"] == first["book_id"]
    assert mirror.paths == [epub_path(84)]
    assert len(books_of(cfg)) == 1


def test_the_older_epub_name_is_used_when_needed(local, mirror):
    client, cfg, _ = local
    r = add(client, {"id": 1342})
    assert r.status_code == 202, r.text
    assert books_of(cfg)[0]["author"] == "Jane Austen"


@pytest.mark.parametrize("payload", [{"id": "84; rm"}, {"id": -1}, {"id": 0}, {"id": 10**9},
                                     {"id": 84, "url": "http://169.254.169.254/"},
                                     {"id": "https://evil.test/x.epub"}, {}])
def test_only_a_book_number_is_taken(local, mirror, payload):
    client, cfg, _ = local
    r = client.post(ADD, json=payload)
    assert r.status_code == 422
    assert mirror.requests == []
    assert not cfg.inbox_dir.exists() or not any(cfg.inbox_dir.iterdir())


def test_a_number_not_in_the_catalogue_is_never_fetched(local, mirror):
    client, cfg, _ = local
    r = client.post(ADD, json={"id": 999})
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_in_catalogue"
    assert mirror.requests == []


def test_no_epub_and_a_down_mirror(local, mirror, monkeypatch):
    monkeypatch.setattr("lore.gutenberg.net._pause", lambda s: None)
    client, cfg, _ = local
    r = add(client, {"id": 1661})   # catalogued, no file on the mirror
    assert r.json()["state"] == "failed" and r.json()["error"]["code"] == "not_on_mirror"
    mirror.fail[epub_path(2)] = [503, 503, 503]
    r = add(client, {"id": 2})
    assert r.json()["state"] == "failed" and r.json()["error"]["code"] == "mirror_unavailable"
    assert books_of(cfg) == []
    assert not cfg.inbox_dir.exists() or not any(cfg.inbox_dir.iterdir())
    # a new Add tries again
    mirror.files[epub_path(2)] = mirror.files[epub_path(84)]
    assert add(client, {"id": 2}).status_code == 202


def test_add_answers_at_once_and_the_fetch_reports_its_progress(local, mirror):
    client, cfg, _ = local
    r = client.post(ADD, json={"id": 84})
    assert r.status_code == 202
    assert r.json() == {"fetching": {"id": 84, "received": 0, "total": None}}
    for _ in range(500):
        status = client.get("/api/classics/fetch/84").json()
        if status["state"] == "ready":
            break
        assert status["state"] in ("fetching", "idle")
        time.sleep(0.01)
    assert status == {"id": 84, "state": "ready"}
    assert books_of(cfg) == []                       # added only when asked again
    assert client.post(ADD, json={"id": 84}).status_code == 202
    assert len(books_of(cfg)) == 1
    assert client.get("/api/classics/fetch/0").status_code == 422
    assert client.get("/api/classics/fetch/abc").status_code == 422


def test_a_mirror_file_that_is_not_a_book_is_refused_and_nothing_kept(local, mirror, tmp_path):
    client, cfg, _ = local
    mirror.files[epub_path(6130)] = b"PK\x03\x04 not really a zip"
    r = add(client, {"id": 6130})
    assert r.status_code == 400, r.text
    assert books_of(cfg) == []
    assert not (books.cache_dir(cfg.data_dir) / "6130.epub").exists()   # fetched afresh next time
    assert not any(cfg.inbox_dir.iterdir())


def test_before_the_catalogue_is_ready(tmp_path, mirror, monkeypatch):
    monkeypatch.setattr("lore.gutenberg.net._pause", lambda s: None)
    cfg = LoreConfig(data_dir=tmp_path / "fresh")
    mirror.fail[catalog_path()] = [503, 503, 503]
    app = create_app(cfg, clock=lambda: NOW, classics_settings=settings(),
                     classics_transport=httpx.MockTransport(mirror.handler))
    client = TestClient(app, base_url="http://127.0.0.1:8766")
    r = client.post(ADD, json={"id": 84})
    assert r.status_code == 503 and r.json()["error"]["code"] == "catalogue_preparing"
    for _ in range(200):     # the refresh it started fails and is kept off for a while
        if catalog.read_state(cfg.data_dir).get("failed_at"):
            break
        time.sleep(0.02)
    body = client.get("/api/classics/search", params={"q": "x"}).json()
    assert body == {"state": "unavailable", "results": []}


def test_switched_off(tmp_path, mirror):
    cfg = LoreConfig(data_dir=tmp_path / "off")
    app = create_app(cfg, clock=lambda: NOW,
                     classics_settings=ClassicsSettings(enabled=False),
                     classics_transport=httpx.MockTransport(mirror.handler))
    client = TestClient(app, base_url="http://127.0.0.1:8766")
    for r in (client.get("/api/classics"), client.get("/api/classics/search?q=x"),
              client.post(ADD, json={"id": 84})):
        assert r.status_code == 404
    assert mirror.requests == []


def test_an_upload_in_progress_makes_a_classic_wait_and_the_other_way(tmp_path, mirror, monkeypatch):
    from lore.web import upload as upload_mod
    gates = []
    real_init = upload_mod.UploadGate.__init__

    def spy(self, deps):
        real_init(self, deps)
        gates.append(self)
    monkeypatch.setattr(upload_mod.UploadGate, "__init__", spy)
    cfg = LoreConfig(data_dir=tmp_path / "lib")
    ready(cfg.data_dir, mirror)
    client = TestClient(create_app(cfg, clock=lambda: NOW, classics_settings=settings(),
                                   classics_transport=httpx.MockTransport(mirror.handler)),
                        base_url="http://127.0.0.1:8766")
    (gate,) = gates                      # one gate for both routes
    lock = gate._locks.setdefault("local", __import__("threading").Lock())
    lock.acquire()                       # an add is running
    try:
        r = client.post(ADD, json={"id": 84})
        assert r.status_code == 409 and r.json()["error"]["code"] == "busy"
        r = client.post("/api/books/upload",
                        files={"file": ("b.epub", b"PK\x03\x04", "application/epub+zip")})
        assert r.status_code == 409 and r.json()["error"]["code"] == "busy"
    finally:
        lock.release()
    assert mirror.requests == []


def test_a_book_being_deleted_makes_a_classic_wait(local):
    from lore import library_lock
    client, cfg, _ = local
    with library_lock.hold(cfg.data_dir, exclusive=True):
        r = client.post(ADD, json={"id": 84})
    assert r.status_code == 409 and r.json()["error"]["code"] == "busy"


# --- multi mode ---------------------------------------------------------------

@pytest.fixture
def multi(tmp_path, mirror):
    base = LoreConfig(data_dir=tmp_path / "root")
    sessions, _ = central_sessions(tmp_path, users=("alice", "bob", "carol"))
    for user in ("alice", "bob"):
        give_key(sessions, user)
        with sessions() as db:
            prefs.set_auto_process(db, user, True)
            db.commit()
    ready(base.data_dir, mirror)

    def build(**upload):
        return make_app(base, sessions, stages_factory=lambda c: [], clock=lambda: NOW,
                        upload_settings=UploadSettings(**upload),
                        classics_settings=settings(),
                        classics_transport=httpx.MockTransport(mirror.handler))
    return base, sessions, build


def test_multi_mode_adds_to_the_readers_own_library_and_shares_the_cache(multi, mirror):
    base, sessions, build = multi
    app = build()
    alice, bob = sign_in(app, sessions, "alice"), sign_in(app, sessions, "bob")
    r = add(alice, {"id": 84})
    assert r.status_code == 202, r.text
    assert r.json()["processing"]["state"] == "queued"
    assert [b["source"] for b in books_of(config_for(base, "alice"))] == ["gutenberg:84"]
    assert bob.get("/api/books").json()["books"] == []
    assert add(bob, {"id": 84}).status_code == 202
    assert mirror.paths == [epub_path(84)]                # fetched once for both
    assert (books.cache_dir(base.data_dir) / "84.epub").is_file()
    assert not (config_for(base, "alice").data_dir / "gutenberg").exists()


def test_multi_mode_signed_out_csrf_and_key(multi, mirror):
    base, sessions, build = multi
    app = build()
    anon = TestClient(app, base_url=BASE_URL)
    assert anon.get("/api/classics/search?q=frank").status_code == 401
    assert anon.post(ADD, json={"id": 84}).status_code in (401, 403)
    alice = sign_in(app, sessions, "alice")
    del alice.headers["X-CSRF-Token"]
    assert alice.post(ADD, json={"id": 84}).status_code == 403


def test_a_classic_is_added_without_a_key_and_not_processed(multi, mirror):
    base, sessions, build = multi
    carol = sign_in(build(), sessions, "carol")
    r = add(carol, {"id": 84})
    assert r.status_code == 202, r.text
    assert r.json()["processing"] is False and r.json()["reason"] == "no_key"


def test_multi_mode_classics_count_as_uploads(multi, tmp_path):
    base, sessions, build = multi
    alice = sign_in(build(per_day=2), sessions, "alice")
    assert add(alice, {"id": 84}).status_code == 202
    from tests.test_web_upload import epub_bytes, send
    assert send(alice, epub_bytes(tmp_path, "Mine")).status_code == 202
    r = add(alice, {"id": 1342})
    assert r.status_code == 429 and r.json()["error"]["code"] == "daily_limit"
    bob = sign_in(build(max_books=1), sessions, "bob")
    assert add(bob, {"id": 84}).status_code == 202
    r = bob.post(ADD, json={"id": 1342})
    assert r.status_code == 409 and r.json()["error"]["code"] == "too_many_books"


def test_multi_mode_add_attempts_are_rate_limited(multi):
    base, sessions, build = multi
    alice = sign_in(build(per_hour=2), sessions, "alice")
    alice.post(ADD, json={"id": 999})
    alice.post(ADD, json={"id": 999})
    r = alice.post(ADD, json={"id": 84})
    assert r.status_code == 429 and r.json()["error"]["code"] == "rate_limited"

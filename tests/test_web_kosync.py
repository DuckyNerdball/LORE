"""The KOReader sync routes: settings, Test connection, Sync now, the link
status in the Library and the progress list, the sync before a question, and
the hosted site's address rules. The sync server is a fake (no network)."""
import hashlib
import json
import os
import stat

import httpx
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from lore.central.models import KosyncAccount
from lore.config import LoreConfig
from lore.db.sqlite import open_db
from lore.ingest.chunker import chunk_book
from lore.ingest.epub import parse_epub
from lore.ingest.matter import classify_book
from lore.ingest.registry import chapter_anchors_of, ingest_book
from lore.kosync import links
from lore.kosync.hashing import partial_md5
from lore.tenancy import config_for
from lore.web.app import create_app
from tests.auth_fixtures import BASE_URL, make_app, sign_in
from tests.central_fixtures import central_sessions
from tests.fixtures import make_epub

CHAPTERS = [(f"Chapter {n}", f"<p>{'Words of chapter %d. ' % n * 40}</p>") for n in range(1, 5)]


class Fake:
    """A KOSync server: document -> record; refuses anything but ann/pw."""

    def __init__(self):
        self.records, self.calls = {}, []

    def transport(self):
        def handle(request):
            self.calls.append(request)
            good = (request.headers.get("x-auth-user") == "ann"
                    and request.headers.get("x-auth-key") == hashlib.md5(b"pw").hexdigest())
            basic = request.headers.get("authorization") == "Basic YW5uOnB3"  # ann:pw
            if not (good or basic):
                return httpx.Response(401, json={"message": "Unauthorized"})
            if request.url.path.endswith("/users/auth"):
                return httpx.Response(200, json={"authorized": "OK"})
            if request.method == "PUT":
                body = json.loads(request.content)
                self.records[body["document"]] = {**body, "timestamp": 2_100_000_000}
                return httpx.Response(200, json={"document": body["document"], "timestamp": 2_100_000_000})
            doc = request.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, content=json.dumps(self.records.get(doc, {})).encode())
        return httpx.MockTransport(handle)


def add_book(cfg: LoreConfig, tmp, name="Hound"):
    path = make_epub(tmp / f"{name}.epub", title=name, author="A", chapters=CHAPTERS)
    parsed = parse_epub(path)
    conn = open_db(cfg.sqlite_path)
    try:
        ingest_book(conn, book_id=name.lower(), title=name, author="A", source="upload",
                    file_path=str(path), chunks=chunk_book(parsed, name.lower()),
                    sections=classify_book(parsed), anchors=chapter_anchors_of(parsed.chapters))
    finally:
        conn.close()
    return name.lower(), path


GOOD = {"base_url": "http://192.168.1.20:7200/", "username": "ann", "password": "pw",
        "mode": "standard", "hash_method": "binary"}


@pytest.fixture
def local(tmp_path):
    fake = Fake()
    cfg = LoreConfig(data_dir=tmp_path / "lib")
    cfg.ensure_dirs()
    app = create_app(cfg, kosync_transport=fake.transport())
    return TestClient(app, base_url=BASE_URL), cfg, fake


def test_settings_round_trip_without_ever_showing_the_password(local, tmp_path):
    client, cfg, _ = local
    assert client.get("/api/kosync").json()["configured"] is False
    r = client.put("/api/kosync", json=GOOD)
    assert r.status_code == 200
    body = r.json()
    assert body["configured"] and body["settings"] == {
        "base_url": "http://192.168.1.20:7200", "username": "ann", "mode": "standard",
        "hash_method": "binary", "has_password": True}
    assert "pw" not in r.text and hashlib.md5(b"pw").hexdigest() not in r.text
    saved = cfg.data_dir / "kosync.json"
    assert stat.S_IMODE(os.stat(saved).st_mode) == 0o600
    text = saved.read_text()
    assert '"pw"' not in text and hashlib.md5(b"pw").hexdigest() in text  # only the MD5
    # Saving again without a password keeps it.
    assert client.put("/api/kosync", json={**GOOD, "password": None}).status_code == 200
    # ... but a new mode needs one.
    r = client.put("/api/kosync", json={**GOOD, "password": None, "mode": "cwa"})
    assert r.status_code == 400
    assert client.delete("/api/kosync").json()["configured"] is False
    assert not saved.exists()


def test_test_connection_says_plainly_what_went_wrong(local):
    client, _, _ = local
    assert client.post("/api/kosync/test", json=GOOD).json() == {"ok": True}
    bad = client.post("/api/kosync/test", json={**GOOD, "password": "nope"}).json()
    assert bad["ok"] is False and "refused" in bad["message"]
    client.put("/api/kosync", json=GOOD)
    assert client.post("/api/kosync/test", json={}).json() == {"ok": True}  # the saved one


def test_sync_now_links_books_and_moves_the_position(local, tmp_path):
    client, cfg, fake = local
    book, path = add_book(cfg, tmp_path)
    other, _ = add_book(cfg, tmp_path, "Other")
    assert client.post("/api/kosync/sync").status_code == 409  # not set up
    client.put("/api/kosync", json=GOOD)
    fake.records[partial_md5(path)] = {"percentage": 0.5, "progress": "/body/DocFragment[3].0",
                                       "device": "Kobo", "timestamp": 2_000_000_000}
    r = client.post("/api/kosync/sync").json()
    assert r["sync_error"] is None and r["last_sync_at"]
    assert r["moved"] == [{"id": book, "title": "Hound", "state": "reading", "chapter": 2}]
    status = {b["id"]: b["status"] for b in r["books"]}
    assert status == {book: "linked", other: "not_found"}
    assert all(c.method == "GET" for c in fake.calls)  # pull only, never a PUT
    # The Library and the progress list show it.
    books = {b["id"]: b for b in client.get("/api/books").json()["books"]}
    assert books[book]["sync"]["status"] == "linked" and books[other]["sync"]["status"] == "not_found"
    world = books[book]["world"]
    pos = client.get("/api/reading-position", params={"world": world}).json()
    row = next(b for b in pos["books"] if b["id"] == book)
    assert row["state"] == "reading" and row["progress_chapter"] == 2
    assert row["sync"]["percentage"] == 0.5


def test_the_reader_pulls_its_place_and_pushes_it(local, tmp_path):
    client, cfg, fake = local
    book, path = add_book(cfg, tmp_path)
    assert client.get(f"/api/books/{book}/kosync").json() == {"linked": False}  # no sync set up: no error
    assert client.put(f"/api/books/{book}/kosync", json={"seq": 2, "frac": 0.5}).json() == {"linked": False}
    client.put("/api/kosync", json=GOOD)
    fake.records[partial_md5(path)] = {"percentage": 0.5, "progress": "/body/DocFragment[3].0",
                                       "device": "Kobo", "timestamp": 2_000_000_000}
    pulled = client.get(f"/api/books/{book}/kosync").json()
    assert pulled["linked"] and pulled["device"] == "Kobo" and pulled["timestamp"] == 2_000_000_000
    assert pulled["seq"] == 3 and pulled["frac"] < 0.05 and abs(pulled["percentage"] - 0.5) < 1e-6
    # The reader moves on: the server gets the book's percentage and the chapter's spine item.
    r = client.put(f"/api/books/{book}/kosync", json={"seq": 4, "frac": 0.0})
    assert r.json()["pushed"] is True and r.json()["timestamp"] == fake.records[partial_md5(path)]["timestamp"]
    sent = fake.records[partial_md5(path)]
    assert sent["device"] == "LORE" and abs(sent["percentage"] - 0.75) < 0.06 and sent["progress"].startswith("/body/DocFragment[")
    # What was pushed is not news to the next pull.
    again = client.get(f"/api/books/{book}/kosync").json()
    assert again["device"] == "LORE" and again["seq"] == 4
    assert client.put(f"/api/books/{book}/kosync", json={"seq": 3}).status_code == 400
    assert client.put(f"/api/books/{book}/kosync", json={"seq": 99, "frac": 0.2}).status_code == 400


def test_a_change_in_lore_marks_the_book_so_an_older_device_position_waits(local, tmp_path):
    client, cfg, fake = local
    book, path = add_book(cfg, tmp_path)
    client.put("/api/kosync", json=GOOD)
    world = client.get("/api/books").json()["books"][0]["world"]
    client.put("/api/reading-position", params={"world": world},
               json={"change": {"book_id": book, "state": "finished"}})
    conn = open_db(cfg.sqlite_path)
    try:
        assert links.links(conn)[book].manual_at
    finally:
        conn.close()
    fake.records[partial_md5(path)] = {"percentage": 0.2, "progress": "/body/DocFragment[2].0",
                                       "timestamp": 1_000_000_000}  # long ago
    assert client.post("/api/kosync/sync").json()["moved"] == []


def test_a_question_syncs_first(local, tmp_path, monkeypatch):
    client, cfg, fake = local
    book, path = add_book(cfg, tmp_path)
    client.put("/api/kosync", json=GOOD)
    fake.records[partial_md5(path)] = {"percentage": 0.5, "progress": "/body/DocFragment[3].0",
                                       "timestamp": 2_000_000_000}
    seen = {}

    async def search(config, query, models=None, on_event=None, **kw):
        conn = open_db(config.sqlite_path)
        try:
            seen["progress"] = conn.execute("SELECT progress FROM reading_positions").fetchall()
        finally:
            conn.close()
        return {"answer": "x", "mode": "graph", "claims": [], "passages": [], "edges": [],
                "seeds": [], "sub_questions": []}

    monkeypatch.setattr("lore.web.app.tools.lore_search", search)
    with client.stream("POST", "/api/ask", json={"question": "who?"}) as r:
        b"".join(r.iter_bytes())
    assert any("/syncs/progress/" in c.url.path for c in fake.calls)
    assert '"%s": 2' % book in seen["progress"][0][0]
    # With spoilers shown, no sync.
    fake.calls.clear()
    with client.stream("POST", "/api/ask?spoilers=true", json={"question": "who?"}) as r:
        b"".join(r.iter_bytes())
    assert fake.calls == []


def test_a_question_is_answered_when_the_sync_server_is_down(local, tmp_path, monkeypatch):
    from lore.kosync.client import SyncError

    client, cfg, _ = local
    add_book(cfg, tmp_path)
    client.put("/api/kosync", json=GOOD)

    async def search(config, query, models=None, on_event=None, **kw):
        return {"answer": "fine", "mode": "graph", "claims": [], "passages": [], "edges": [],
                "seeds": [], "sub_questions": []}

    def down(self, document):
        raise SyncError("unreachable", "Couldn't reach the sync server.")

    monkeypatch.setattr("lore.web.app.tools.lore_search", search)
    monkeypatch.setattr("lore.kosync.client.KosyncClient.progress", down)
    with client.stream("POST", "/api/ask", json={"question": "who?"}) as r:
        text = b"".join(r.iter_bytes()).decode()
    assert "fine" in text
    assert "reach" in client.get("/api/kosync").json()["last_error"]


# --- multi mode: the central database, sealing, and the hosted site's rules ----------

def resolver(table):
    return lambda host, port: table[host]


@pytest.fixture
def hosted(tmp_path):
    sessions, _ = central_sessions(tmp_path, users=("alice", "bob"))
    fake = Fake()
    root = LoreConfig(data_dir=tmp_path / "root")
    app = make_app(root, sessions, kosync_transport=fake.transport(),
                   kosync_resolver=resolver({"sync.example.com": ["93.184.216.34"],
                                             "inner.example.com": ["10.0.0.7"]}))
    return app, sessions, fake, root


def test_hosted_needs_https_on_the_public_internet(hosted):
    app, sessions, _, _ = hosted
    alice = sign_in(app, sessions, "alice")
    for url in ("http://sync.example.com", "https://inner.example.com",
                "https://127.0.0.1:7200", "https://169.254.169.254"):
        r = alice.put("/api/kosync", json={**GOOD, "base_url": url})
        assert r.status_code == 400 and r.json()["error"]["code"] == "address_refused", url
        assert alice.post("/api/kosync/test", json={**GOOD, "base_url": url}).json()["ok"] is False
    r = alice.put("/api/kosync", json={**GOOD, "base_url": "https://sync.example.com/kosync"})
    assert r.status_code == 200 and r.json()["hosted"] is True
    assert alice.post("/api/kosync/test", json={}).json() == {"ok": True}


def test_hosted_seals_the_secret_and_users_do_not_mix(hosted):
    app, sessions, _, _ = hosted
    alice, bob = sign_in(app, sessions, "alice"), sign_in(app, sessions, "bob")
    alice.put("/api/kosync", json={**GOOD, "base_url": "https://sync.example.com",
                                   "mode": "cwa"})
    with sessions() as db:
        row = db.get(KosyncAccount, "alice")
        assert row.auth_mode == "cwa"
        assert b"pw" not in row.ciphertext and row.key_version
    assert bob.get("/api/kosync").json()["configured"] is False
    assert alice.get("/api/kosync").json()["settings"]["has_password"] is True
    assert alice.post("/api/kosync/test", json={}).json() == {"ok": True}  # Basic ann:pw


def test_the_routes_need_a_session(hosted):
    app, _, _, _ = hosted
    assert TestClient(app, base_url=BASE_URL).get("/api/kosync").status_code == 401


def test_self_host_allows_a_server_on_the_lan(tmp_path, monkeypatch):
    from lore.central.models import User
    from tests.auth_fixtures import make_settings

    monkeypatch.setenv("LORE_SELFHOST", "1")
    sessions, _ = central_sessions(tmp_path, users=("root", "alice"))
    with sessions() as db:
        db.get(User, "root").role = "admin"
        db.commit()
    fake = Fake()
    app = make_app(LoreConfig(data_dir=tmp_path / "root"), sessions, selfhost=True,
                   auth=make_settings(selfhost=True), providers={},
                   kosync_transport=fake.transport())
    alice = sign_in(app, sessions, "alice")
    r = alice.put("/api/kosync", json=GOOD)  # http:// on the LAN
    assert r.status_code == 200, r.text
    assert r.json()["hosted"] is False
    assert alice.post("/api/kosync/test", json={}).json() == {"ok": True}


def test_the_worker_syncs_every_reader(hosted, tmp_path):
    from lore.kosync.accounts import CentralAccounts
    from lore.kosync.service import KosyncService
    from lore.kosync.guard import PublicOnly
    from lore.worker import Worker
    from tests.auth_fixtures import master_keys

    app, sessions, fake, root = hosted
    alice = sign_in(app, sessions, "alice")
    alice.get("/api/books")  # the library exists
    cfg = config_for(root, "alice")
    book, path = add_book(cfg, tmp_path)
    alice.put("/api/kosync", json={**GOOD, "base_url": "https://sync.example.com"})
    fake.records[partial_md5(path)] = {"percentage": 0.995, "progress": "/body/DocFragment[5].0",
                                       "timestamp": 2_000_000_000}
    service = KosyncService(CentralAccounts(sessions, master_keys()),
                            PublicOnly(resolver({"sync.example.com": ["93.184.216.34"]})),
                            transport=fake.transport())
    worker = Worker(root, sessions, kosync=service)
    assert worker.sync_reading_progress() == 1
    conn = open_db(cfg.sqlite_path)
    try:
        assert links.links(conn)[book].status == "linked"
    finally:
        conn.close()
    with sessions() as db:
        assert db.scalar(sa.select(KosyncAccount.last_sync_at)) is not None


def test_a_push_does_not_block_the_event_loop(local, tmp_path, monkeypatch):
    """The push is blocking (sqlite, an HTTP call to the sync server): it runs in the threadpool, not on the loop."""
    import threading
    from lore.web import kosync as web_kosync
    client, cfg, fake = local
    book, _path = add_book(cfg, tmp_path)
    client.put("/api/kosync", json=GOOD)
    ran_on = []
    real = web_kosync.chapter_sizes

    def spy(conn, book_id):
        ran_on.append(threading.current_thread())
        return real(conn, book_id)

    monkeypatch.setattr(web_kosync, "chapter_sizes", spy)
    assert client.put(f"/api/books/{book}/kosync", json={"seq": 2, "frac": 0.1}).json()["pushed"] is True
    assert ran_on and all(t is not threading.main_thread() for t in ran_on)

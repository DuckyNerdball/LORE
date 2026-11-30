"""A sync pass over a real library against a fake KOSync server: linking,
mapping, the never-backwards rule, and spoiler protection seeing the result."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from lore.db.sqlite import open_db
from lore.ingest.chunker import chunk_book
from lore.ingest.epub import parse_epub
from lore.ingest.matter import classify_book
from lore.ingest.registry import chapter_anchors_of, ingest_book
from lore.kosync import links
from lore.kosync.client import STANDARD, Account, KosyncClient
from lore.kosync.hashing import partial_md5
from lore.kosync.sync import sync_library
from lore.reading_position import get_position
from lore.query import visible
from lore.ingest.registry import book_rows
from lore.worlds import books_in, world_of
from tests.fixtures import make_epub

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)
CHAPTERS = [(f"Chapter {n}", f"<p>{'Words of chapter %d. ' % n * 40}</p>") for n in range(1, 6)]


def add_book(conn, tmp: Path, name: str, *, series=None, anchors=True, world_id=None) -> tuple[str, Path]:
    path = make_epub(tmp / f"{name}.epub", title=name, author="A", chapters=CHAPTERS, series=series)
    parsed = parse_epub(path)
    book_id = name.lower().replace(" ", "")
    ingest_book(conn, book_id=book_id, title=name, author="A", source="upload",
                file_path=str(path), chunks=chunk_book(parsed, book_id),
                series=parsed.series, series_index=parsed.series_index, world_id=world_id,
                sections=classify_book(parsed),
                anchors=chapter_anchors_of(parsed.chapters) if anchors else None)
    return book_id, path


class Server:
    """A fake KOSync server: document id -> record."""

    def __init__(self):
        self.records: dict[str, dict] = {}
        self.calls: list[httpx.Request] = []
        self.down = False

    def transport(self):
        def handle(request):
            self.calls.append(request)
            if self.down:
                raise httpx.ConnectError("down")
            if request.headers.get("x-auth-key") != "k":
                return httpx.Response(401, json={"message": "Unauthorized"})
            doc = request.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, content=json.dumps(self.records.get(doc, {})).encode())
        return httpx.MockTransport(handle)


ACCOUNT = Account("http://sync.lan", "ann", STANDARD, secret="k")


@pytest.fixture
def lib(tmp_path):
    db = tmp_path / "lore.db"
    conn = open_db(db)
    yield db, conn
    conn.close()


def run(db, server, account=ACCOUNT, now=NOW, **kw):
    with KosyncClient(account, transport=server.transport()) as client:
        return sync_library(db, account, client, now=lambda: now, **kw)


def state_of(conn, book_id):
    world = world_of(conn, book_id)
    pos = get_position(conn, world.id)
    progress = pos.progress if pos else visible.Progress()
    return visible.book_states(books_in(conn, world.id), progress, book_rows(conn))[book_id]


def test_a_linked_book_moves_to_the_device_chapter_and_spoilers_stop_there(lib, tmp_path):
    db, conn = lib
    book, path = add_book(conn, tmp_path, "Hound")
    server = Server()
    # make_epub: the nav document is spine item 1, so DocFragment[4] is chapter 3.
    server.records[partial_md5(path)] = {"document": partial_md5(path), "percentage": 0.5,
                                         "progress": "/body/DocFragment[4]/body/p[1]/text().0",
                                         "device": "Kobo", "timestamp": int(NOW.timestamp()) - 60}
    report = run(db, server)
    assert report.error is None and report.linked == 1
    assert [(m.book_id, m.state, m.chapter) for m in report.moved] == [(book, "reading", 3)]
    s = state_of(conn, book)
    assert (s.state, s.chapter) == ("reading", 3)
    # Spoiler protection is just the position: chapter 3 visible, 4 not.
    world = world_of(conn, book)
    books, _ = visible.visible_books(frozenset(books_in(conn, world.id)),
                                     get_position(conn, world.id), book_rows(conn))
    assert books.sees(book, 3) and not books.sees(book, 4)
    link = links.links(conn)[book]
    assert link.status == links.LINKED and link.device == "Kobo" and link.applied_at
    # Every request carried the protocol headers, and was a GET.
    assert all(r.method == "GET" for r in server.calls)
    assert server.calls[0].headers["accept"] == "application/vnd.koreader.v1+json"


def test_a_book_not_on_the_server_and_one_without_its_file(lib, tmp_path):
    db, conn = lib
    book, _ = add_book(conn, tmp_path, "Hound")
    gone, gone_path = add_book(conn, tmp_path, "Lost")
    gone_path.unlink()
    conn.execute("DELETE FROM book_kosync")  # as for books added before sync existed
    conn.commit()
    report = run(db, Server())
    rows = links.links(conn)
    assert rows[book].status == links.NOT_FOUND
    assert rows[gone].status == links.UNHASHABLE and rows[gone].partial_md5 is None
    assert report.moved == [] and report.checked == 1
    assert state_of(conn, book).state == "finished"  # nothing changed


def test_never_backwards_without_a_newer_timestamp(lib, tmp_path):
    db, conn = lib
    book, path = add_book(conn, tmp_path, "Hound")
    doc = partial_md5(path)
    server = Server()
    t0 = int(NOW.timestamp())
    server.records[doc] = {"percentage": 0.7, "progress": "/body/DocFragment[5].0",
                           "timestamp": t0 - 100}
    run(db, server)
    assert state_of(conn, book).chapter == 4
    # The same record again: nothing.
    assert run(db, server, now=NOW + timedelta(minutes=10)).moved == []
    # An OLDER record (another device that synced late): ignored.
    server.records[doc] = {"percentage": 0.2, "progress": "/body/DocFragment[2].0",
                           "timestamp": t0 - 500}
    assert run(db, server, now=NOW + timedelta(minutes=20)).moved == []
    assert state_of(conn, book).chapter == 4
    # A NEWER record further back (the reader went back): applied.
    server.records[doc] = {"percentage": 0.2, "progress": "/body/DocFragment[2].0",
                           "timestamp": t0 + 3600}
    report = run(db, server, now=NOW + timedelta(hours=2))
    assert [(m.state, m.chapter) for m in report.moved] == [("reading", 1)]


def test_a_change_made_in_lore_wins_over_an_older_device_position(lib, tmp_path):
    db, conn = lib
    book, path = add_book(conn, tmp_path, "Hound")
    doc = partial_md5(path)
    server = Server()
    t0 = int(NOW.timestamp())
    server.records[doc] = {"percentage": 0.4, "progress": "/body/DocFragment[3].0",
                           "timestamp": t0 - 7200}
    links.mark_manual(conn, [book], NOW - timedelta(hours=1))  # set by hand after that
    assert run(db, server).moved == []
    assert state_of(conn, book).state == "finished"
    server.records[doc]["timestamp"] = t0 - 60  # read again on the device since
    assert [m.chapter for m in run(db, server).moved] == [2]


def test_finished_at_99_percent_and_the_series_fills_in(lib, tmp_path):
    db, conn = lib
    one, p1 = add_book(conn, tmp_path, "Saga One", series=("Saga", 1))
    world = world_of(conn, one).id
    two, p2 = add_book(conn, tmp_path, "Saga Two", series=("Saga", 2), world_id=world)
    server = Server()
    t0 = int(NOW.timestamp())
    server.records[partial_md5(p2)] = {"percentage": 0.3, "progress": "/body/DocFragment[3].0",
                                       "timestamp": t0 - 50}
    run(db, server)
    assert state_of(conn, two).state == "reading" and state_of(conn, one).state == "finished"
    server.records[partial_md5(p2)] = {"percentage": 0.995, "progress": "/body/DocFragment[6].0",
                                       "timestamp": t0 + 10}
    run(db, server, now=NOW + timedelta(minutes=1))
    assert state_of(conn, two).state == "finished"


def test_an_old_book_without_chapter_starts_uses_the_percentage(lib, tmp_path):
    db, conn = lib
    book, path = add_book(conn, tmp_path, "Hound", anchors=False)
    server = Server()
    server.records[partial_md5(path)] = {"percentage": 0.5, "progress": "/body/DocFragment[4].0",
                                         "timestamp": int(NOW.timestamp())}
    run(db, server)
    s = state_of(conn, book)
    assert s.state == "reading" and s.chapter == 3  # half of five equal chapters


def test_a_server_failure_stops_the_pass_and_changes_nothing(lib, tmp_path):
    db, conn = lib
    book, path = add_book(conn, tmp_path, "Hound")
    server = Server()
    server.down = True
    report = run(db, server)
    assert report.error and report.error_code == "unreachable"
    assert state_of(conn, book).state == "finished"
    bad = Account("http://sync.lan", "ann", STANDARD, secret="wrong")
    report = run(db, Server(), account=bad)
    assert report.error_code == "unauthorized"


def test_scope_freshness_and_the_filename_id(lib, tmp_path):
    db, conn = lib
    book, path = add_book(conn, tmp_path, "Hound")
    other, _ = add_book(conn, tmp_path, "Other")
    links.hash_new_upload(conn, book, path, "My Hound.epub")
    server = Server()
    report = run(db, server, book_ids=[book])
    assert report.checked == 1
    assert run(db, server, book_ids=[book], fresh_for=30).checked == 0  # just asked
    import hashlib
    name_id = hashlib.md5(b"My Hound.epub").hexdigest()
    server.records[name_id] = {"percentage": 0.1, "progress": "/body/DocFragment[2].0",
                               "timestamp": int(NOW.timestamp())}
    by_name = Account("http://sync.lan", "ann", STANDARD, hash_method="filename", secret="k")
    report = run(db, server, account=by_name, now=NOW + timedelta(minutes=5))
    assert [m.book_id for m in report.moved] == [book]
    assert links.links(conn)[other].status == links.UNHASHABLE  # no file name known

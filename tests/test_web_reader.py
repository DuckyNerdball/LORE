"""The reader API (chapters, one chapter's text) and the ask context. No model."""
import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from lore.config import LoreConfig
from lore.db.sqlite import open_db
from lore.tenancy import config_for
from lore.web.app import AskContext, create_app, with_context
from lore.web.reader import _trim_overlap
from tests.auth_fixtures import ACT_AS as HEADER, ActAsClient, give_key, make_app
from tests.central_fixtures import central_sessions
from tests.mcp_fixtures import build_store_triple


def put_chunks(config, rows):
    conn = open_db(config.sqlite_path)
    conn.execute("DELETE FROM chunks")
    for cid, book, chapter, scene, seq, text in rows:
        conn.execute("INSERT INTO chunks (id, book_id, chapter_seq, scene_seq, seq, text)"
                     " VALUES (?, ?, ?, ?, ?, ?)", (cid, book, chapter, scene, seq, text))
    conn.commit()
    conn.close()


ROWS = [
    ("b1:2:1", "b1", 2, 0, 1, "Two begins here. It goes on."),
    ("b1:1:1", "b1", 1, 0, 1, "One. Two sentences. Three here."),
    ("b1:1:0", "b1", 1, 0, 0, "Opening line. One. Two sentences."),
    ("b1:1:2", "b1", 1, 1, 0, "After the break."),
]


@pytest.fixture
def config(tmp_path):
    cfg = build_store_triple(tmp_path, books=[("b1", "A Study in Scarlet")])
    put_chunks(cfg, ROWS)
    return cfg


def test_trim_overlap():
    assert _trim_overlap("A one. B two.", "A one. B two. C three.") == "C three."
    assert _trim_overlap("Alpha beta.", "Something else.") == "Something else."


def test_chapters_listed_in_order(config):
    client = TestClient(create_app(config), base_url="http://127.0.0.1:8766")
    body = client.get("/api/books/b1/chapters").json()
    assert body["book_title"] == "A Study in Scarlet"
    assert [c["seq"] for c in body["chapters"]] == [1, 2]
    assert [c["number"] for c in body["chapters"]] == [1, 2]
    assert client.get("/api/books/nope/chapters").status_code == 404


def test_chapter_text_in_reading_order_without_overlap(config):
    client = TestClient(create_app(config), base_url="http://127.0.0.1:8766")
    body = client.get("/api/books/b1/chapters/1").json()
    assert [b["chunk_id"] for b in body["blocks"]] == ["b1:1:0", "b1:1:1", "b1:1:2"]
    assert [b["text"] for b in body["blocks"]] == [
        "Opening line. One. Two sentences.", "Three here.", "After the break."]
    assert [b["scene_break"] for b in body["blocks"]] == [False, False, True]
    assert (body["prev"], body["next"], body["number"]) == (None, 2, 1)
    two = client.get("/api/books/b1/chapters/2").json()
    assert (two["prev"], two["next"]) == (1, None)
    assert client.get("/api/books/b1/chapters/9").status_code == 404
    assert client.get("/api/books/zz/chapters/1").status_code == 404


def test_context_leads_the_question():
    ctx = AskContext(quote="  the  game\nis afoot ", book_id="b1", chapter=12)
    assert with_context("Who says it?", ctx, "Scarlet") == (
        'About this passage (Ch 12 of Scarlet): "the game is afoot" \u2014 Who says it?')
    assert with_context("Who?", None) == "Who?"
    assert with_context("Who?", AskContext(quote="  ")) == "Who?"


def test_ask_sends_context_to_the_search_and_keeps_question(config, monkeypatch):
    seen = {}

    async def search(cfg, query, models=None, on_event=None, world=None, depth=None):
        seen["q"] = query
        return {"answer": "ok", "mode": "graph", "claims": [], "passages": [], "edges": [],
                "seeds": [], "sub_questions": [query]}

    monkeypatch.setattr("lore.web.app.tools.lore_search", search)
    client = TestClient(create_app(config), base_url="http://127.0.0.1:8766")
    with client.stream("POST", "/api/ask", json={
            "question": "Who?", "context": {"quote": "Hello there", "book_id": "b1", "chapter": 3}}) as r:
        b"".join(r.iter_bytes())
    assert seen["q"] == 'About this passage (Ch 3 of A Study in Scarlet): "Hello there" \u2014 Who?'
    bad = client.post("/api/ask", json={"question": "Who?", "context": {"quote": "x", "evil": 1}})
    assert bad.status_code == 400


# Multi-user: each user reads only their own book.
@pytest.fixture
def multi_client(tmp_path):
    root = LoreConfig(data_dir=tmp_path / "root")
    for user, book in (("alice", "ab"), ("bob", "bb")):
        cfg = build_store_triple(root.data_dir, books=[(book, f"Book of {user}")],
                                 data_dir=config_for(root, user).data_dir)
        put_chunks(cfg, [(f"{book}:1:0", book, 1, 0, 0, f"Secret of {user}.")])
    sessions, _ = central_sessions(tmp_path, users=("alice", "bob", "carol"))
    for user in ("alice", "bob", "carol"):
        give_key(sessions, user)
    return ActAsClient(make_app(root, sessions), sessions)


def test_reader_is_scoped_to_the_user(multi_client):
    c = multi_client
    own = c.get("/api/books/ab/chapters/1", headers={HEADER: "alice"})
    assert own.status_code == 200 and "Secret of alice" in own.text
    for path in ("/api/books/ab/chapters", "/api/books/ab/chapters/1"):
        assert c.get(path, headers={HEADER: "bob"}).status_code == 404
        assert c.get(path, headers={HEADER: "carol"}).status_code == 404
    assert "alice" not in c.get("/api/books/bb/chapters/1", headers={HEADER: "bob"}).text


# The book's own paragraphs, from the uploaded EPUB, with each chunk anchored in them.
def _make_epub(path):
    from ebooklib import epub
    book = epub.EpubBook()
    book.set_identifier("x"); book.set_title("Tiny"); book.set_language("en")
    chapters = []
    for n in (1, 2):
        c = epub.EpubHtml(title=f"Ch {n}", file_name=f"c{n}.xhtml")
        paras = "".join(f"<p>Paragraph {n}-{i} has <i>some</i> words. And a second sentence, number {i}.</p>" for i in range(8))
        c.content = f"<h1>Chapter {n}</h1>{paras}<hr/><p>After the break in {n}. <script>alert(1)</script></p>"
        book.add_item(c); chapters.append(c)
    book.toc = chapters
    book.add_item(epub.EpubNcx()); book.add_item(epub.EpubNav())
    book.spine = ["nav", *chapters]
    epub.write_epub(str(path), book)


@pytest.fixture
def epub_config(tmp_path):
    from lore.ingest.chunker import chunk_book
    from lore.ingest.epub import parse_epub
    cfg = build_store_triple(tmp_path, books=[("b1", "Tiny")])
    cfg.inbox_dir.mkdir(parents=True, exist_ok=True)
    file = cfg.inbox_dir / "tiny.epub"
    _make_epub(file)
    chunks = chunk_book(parse_epub(file), "b1", budget_chars=200)
    put_chunks(cfg, [(c.id, "b1", c.chapter_seq, c.scene_seq, c.seq, c.text) for c in chunks])
    conn = open_db(cfg.sqlite_path)
    conn.execute("UPDATE books SET file_path = ?", ("/somewhere/else/on/another/server/tiny.epub",))
    conn.commit(); conn.close()
    return cfg


def test_chapter_has_the_books_own_paragraphs_and_anchors(epub_config):
    client = TestClient(create_app(epub_config), base_url="http://127.0.0.1:8766")
    body = client.get("/api/books/b1/chapters/1").json()
    paras = body["paragraphs"]
    assert paras[0]["text"].startswith("Paragraph 1-0 has some words.")
    assert len([p for p in paras if p["scene_break"]]) == 1 and paras[-1]["scene_break"]
    assert "alert" not in client.get("/api/books/b1/chapters/1").text and "<" not in "".join(p["text"] for p in paras)
    ids = [a["chunk_id"] for a in body["anchors"]]
    assert ids == [b["chunk_id"] for b in body["blocks"]]
    assert body["anchors"][0] == {"chunk_id": ids[0], "paragraph": 0, "offset": 0}
    para = [a["paragraph"] for a in body["anchors"]]
    assert para == sorted(para) and para[-1] > 0
    # a later chunk starts where its text starts inside the paragraph
    a = body["anchors"][-1]
    chunk_text = next(b["text"] for b in body["blocks"] if b["chunk_id"] == a["chunk_id"])
    assert paras[a["paragraph"]]["text"][a["offset"]:].startswith(chunk_text[:20])


def test_falls_back_to_chunk_blocks(epub_config):
    client = TestClient(create_app(epub_config), base_url="http://127.0.0.1:8766")
    # the file is gone
    (epub_config.inbox_dir / "tiny.epub").unlink()
    body = client.get("/api/books/b1/chapters/1").json()
    assert body["paragraphs"] is None and body["anchors"] == [] and body["blocks"]
    # a PDF, or a chapter the file does not have
    from lore.web.reader import paragraphs_for
    assert paragraphs_for(epub_config.inbox_dir / "x.pdf", 1, []) is None
    _make_epub(epub_config.inbox_dir / "tiny.epub")
    assert paragraphs_for(epub_config.inbox_dir / "tiny.epub", 99, [("c", 0, "x")]) is None
    # chunks that do not match the file's text
    assert paragraphs_for(epub_config.inbox_dir / "tiny.epub", 1, [("c", 0, "Nothing like it at all, no.")]) is None


def test_story_start_skips_a_copyright_page_inside_the_first_chapter():
    from lore.web.reader import story_start
    prose = "He walked on and on through the long grey morning, thinking of nothing. " * 6
    front = ["NOTE: if you bought this without a cover", "All rights reserved, including the right to reproduce this book.",
             "A Tor Book", "ISBN: 0-812-31181-6", "by Someone", "PROLOGUE", "Dragonmount"]
    paras = [(t, False) for t in [*front, prose, prose]]
    assert story_start(paras) == 5
    assert story_start([(prose, False), (prose, False)]) == 0               # no notice: nothing is skipped
    assert story_start([("Hi.", False), ("Bye.", False), (prose, False)]) == 0  # short opening, no notice


def test_chapter_list_has_matter_apart(config):
    conn = open_db(config.sqlite_path)
    conn.execute("INSERT INTO sections (book_id, chapter_seq, matter, reason, heading) VALUES ('b1', 1, 'front', 'licence', 'Licence')")
    conn.execute("INSERT INTO sections (book_id, chapter_seq, matter, reason, heading) VALUES ('b1', 2, 'story', '', 'One')")
    conn.commit(); conn.close()
    client = TestClient(create_app(config), base_url="http://127.0.0.1:8766")
    body = client.get("/api/books/b1/chapters").json()
    assert [c["seq"] for c in body["chapters"]] == [2]
    assert [(m["seq"], m["heading"], m["matter"]) for m in body["matter"]] == [(1, "Licence", "front")]
    assert all(isinstance(c["chars"], int) for c in body["chapters"] + body["matter"])


def test_a_section_with_no_text_is_not_listed(config):
    conn = open_db(config.sqlite_path)
    conn.execute("INSERT INTO sections (book_id, chapter_seq, matter, reason, heading) VALUES ('b1', 3, 'front', 'title', 'By Someone')")
    conn.commit(); conn.close()
    client = TestClient(create_app(config), base_url="http://127.0.0.1:8766")
    body = client.get("/api/books/b1/chapters").json()
    listed = [c["seq"] for c in body["chapters"] + body["matter"]]
    assert 3 not in listed
    assert all(client.get(f"/api/books/b1/chapters/{seq}").status_code == 200 for seq in listed)


def test_matter_only_and_a_copyright_chapter_is_front_matter(tmp_path):
    from lore.web.reader import matter_only
    prose = "He walked on through the long grey morning, thinking of nothing at all. " * 12
    assert matter_only(["All rights reserved.", "ISBN 0-812-31181-6", "A Tor Book"])
    assert not matter_only(["Cover art by Someone", "A Tor Book"])          # no notice: not judged
    assert not matter_only(["All rights reserved.", prose])                  # real prose: a chapter
    # an EPUB whose first chapter is only a copyright page
    from ebooklib import epub
    from lore.ingest.chunker import chunk_book
    from lore.ingest.epub import parse_epub
    cfg = build_store_triple(tmp_path, books=[("b1", "Tiny")])
    cfg.inbox_dir.mkdir(parents=True, exist_ok=True)
    book = epub.EpubBook(); book.set_identifier("y"); book.set_title("Tiny"); book.set_language("en")
    docs = []
    for n, body in enumerate(["<p>Copyright © 1993 by Someone. All rights reserved.</p><p>ISBN: 0-812-31181-6</p><p>A Tor Book</p>",
                              f"<p>{prose}</p>", f"<p>{prose}</p>"], start=1):
        c = epub.EpubHtml(title=f"T{n}", file_name=f"c{n}.xhtml"); c.content = f"<h1>Part {n}</h1>{body}"
        book.add_item(c); docs.append(c)
    book.toc = docs; book.add_item(epub.EpubNcx()); book.add_item(epub.EpubNav()); book.spine = ["nav", *docs]
    file = cfg.inbox_dir / "tiny.epub"; epub.write_epub(str(file), book)
    chunks = chunk_book(parse_epub(file), "b1", budget_chars=400, drop_front_matter=False)
    put_chunks(cfg, [(c.id, "b1", c.chapter_seq, c.scene_seq, c.seq, c.text) for c in chunks])
    conn = open_db(cfg.sqlite_path)
    conn.execute("UPDATE books SET file_path = 'x/tiny.epub'"); conn.commit(); conn.close()
    body = TestClient(create_app(cfg), base_url="http://127.0.0.1:8766").get("/api/books/b1/chapters").json()
    assert [(c["seq"], c["number"]) for c in body["chapters"]] == [(2, 1), (3, 2)]
    assert [(m["seq"], m["matter"]) for m in body["matter"]] == [(1, "front")]


def test_the_built_pages_are_revalidated_and_the_hashed_files_are_not(tmp_path, monkeypatch):
    from lore.web import app as web_app

    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<html></html>")
    (static / "assets" / "app-abc123.js").write_text("1")
    monkeypatch.setattr(web_app, "STATIC", static)
    cfg = LoreConfig(data_dir=tmp_path / "lib")
    cfg.ensure_dirs()
    client = TestClient(create_app(cfg), base_url="http://127.0.0.1:8766")
    assert client.get("/index.html").headers["cache-control"] == "no-cache"
    assert "cache-control" not in client.get("/assets/app-abc123.js").headers


_TOC = ["VOLUME ONE", "Chapter 1. Marseilles—The Arrival", "Chapter 2. Father and Son", "Chapter 3. The Catalans",
        "Chapter 4. Conspiracy", "Chapter 5. The Marriage Feast"]


def test_a_table_of_contents_is_front_matter():
    from lore.web.reader import matter_only, toc_run
    assert toc_run(_TOC) == len(_TOC)
    assert matter_only(_TOC)                                              # a section of nothing but the list
    assert matter_only(["CONTENTS", "I. A Storm", "II. A Calm", "III. A Wreck", "IV. A Rescue"])
    assert not matter_only(["Chapter 1", "Chapter 2"])                    # two lines are a heading, not a list
    prose = "He walked on through the long grey morning, thinking of nothing at all. " * 12
    assert not matter_only([*_TOC, prose])                               # a list followed by real prose is a chapter
    # the book's own headings count even without "Chapter N"
    assert matter_only(["The Storm", "The Calm", "The Wreck", "The Rescue"], frozenset({"the storm", "the calm", "the wreck", "the rescue"}))
    assert not matter_only(["The Storm", "The Calm", "The Wreck", "The Rescue"])


def test_story_start_skips_a_table_of_contents_in_the_first_chapter():
    from lore.web.reader import story_start
    prose = "On the 24th of February, 1815, the look-out at Notre-Dame signalled the three-master. " * 5
    paras = [(t, False) for t in [*_TOC, "CHAPTER 1", "Marseilles—The Arrival", prose, prose]]
    assert story_start(paras) == len(_TOC)                                # the chapter label above the first prose
    assert story_start([(t, False) for t in [*_TOC[:3], "A heading", prose]]) == 0   # too short a list to be contents


def test_a_short_story_chapter_is_not_front_matter():
    from lore.web.reader import matter_only
    assert not matter_only(["It was a dark night."])                      # a one-line chapter
    assert not matter_only(["Prologue", "It was a dark night."])
    assert not matter_only(["Chapter 1", "Chapter 2", "Chapter 3"])       # too few lines to be a list
    assert matter_only(_TOC)                                              # a real contents list still is


def test_one_numbering_front_matter_is_stored_so_every_reader_of_it_agrees(tmp_path):
    from lore.ingest.matter import FRONT, STORY, Classified, reclassify, split_paragraphs
    from lore.ingest.registry import section_rows, story_chapters
    toc = "\n\n".join(_TOC[1:] + ["Chapter 6. The Deputy Procureur"])
    prose = "He walked on through the long grey morning, thinking of nothing at all. " * 12
    classified = [Classified(1, STORY, "", "Contents"), Classified(2, STORY, "", "Prologue"), Classified(3, STORY, "", "One")]
    texts = {1: [t for t, _ in split_paragraphs(toc)], 2: ["It was a dark night."], 3: [prose]}
    got = reclassify(classified, texts)
    assert [c.matter for c in got] == [FRONT, STORY, STORY]               # the short prologue stays story
    # chapter_list stores it, so story_chapters (ask context, position, sync) numbers the same
    cfg = build_store_triple(tmp_path, books=[("b1", "Tiny")])
    conn = open_db(cfg.sqlite_path)
    from lore.ingest.registry import save_sections
    save_sections(conn, "b1", got)
    assert [(c["seq"], c["number"]) for c in story_chapters(conn, "b1")] == [(2, 1), (3, 2)]
    assert [c.seq for c in section_rows(conn, "b1") if c.matter == FRONT] == [1]
    conn.close()


def test_classify_book_numbers_from_the_first_real_chapter():
    from types import SimpleNamespace as NS
    from lore.ingest.matter import classify_book, story_numbers
    prose = "He walked on through the long grey morning, thinking of nothing at all. " * 12
    chapter = lambda seq, title, text: NS(seq=seq, title=title, text=text)  # noqa: E731
    book = NS(chapters=[chapter(1, "Part 1", "Copyright © 1993 by Someone. All rights reserved.\n\nA Tor Book"),
                        chapter(2, "Chapter 1", "It was a dark night."), chapter(3, "Chapter 2", prose)])
    assert story_numbers(classify_book(book)) == {2: 1, 3: 2}

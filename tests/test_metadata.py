"""Titles and authors that came from a file name, at import and for books already in the library."""
import pytest

from lore.db.sqlite import MIGRATIONS, open_db
from lore.ingest.metadata import tidy_metadata

WOT = "Jordan, Robert - Wheel of Time 01"


@pytest.mark.parametrize("given, expected", [
    # The title filed as the author.
    ((WOT, "The Eye of the World"), ("The Eye of the World", "Robert Jordan", "Wheel of Time", 1.0)),
    # The author is right: only the name and number come out of the title.
    ((WOT, "Robert Jordan"), ("Wheel of Time 01", "Robert Jordan", "Wheel of Time", 1.0)),
    (("Austen, Jane - Emma", None), ("Emma", "Jane Austen", None, None)),
    (("Le Guin, Ursula K. - The Dispossessed", "Unknown"), ("The Dispossessed", "Ursula K. Le Guin", None, None)),
    # Real titles stay as they are.
    (("A Study in Scarlet", "Arthur Conan Doyle"), ("A Study in Scarlet", "Arthur Conan Doyle", None, None)),
    (("Washington, George - A Life", "Ron Chernow"), ("Washington, George - A Life", "Ron Chernow", None, None)),
    (("Twenty Thousand Leagues - Part 2", "Jules Verne"), ("Twenty Thousand Leagues - Part 2", "Jules Verne", None, None)),
])
def test_tidy_metadata(given, expected):
    assert tidy_metadata(*given) == expected


def test_a_series_the_book_states_is_kept():
    assert tidy_metadata(WOT, "The Eye of the World", "WoT", 2.0)[2:] == ("WoT", 2.0)


def test_books_already_in_the_library_are_put_right(tmp_path):
    path = tmp_path / "lore.db"
    conn = open_db(path)
    with conn:
        conn.execute("INSERT INTO books (id, title, author, file_path) VALUES ('w', ?, ?, 'w.epub')",
                     (WOT, "The Eye of the World"))
        conn.execute("DELETE FROM schema_migrations WHERE version = ?", (MIGRATIONS[-1][0],))
    conn.close()
    conn = open_db(path)
    assert tuple(conn.execute("SELECT title, author, series, series_index FROM books").fetchone()) == (
        "The Eye of the World", "Robert Jordan", "Wheel of Time", 1.0)
    conn.close()

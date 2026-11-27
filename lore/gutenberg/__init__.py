"""Free classics: public-domain books from Project Gutenberg.

Project Gutenberg's own website is for people, not programs (automated
access gets an address blocked), so LORE never fetches www.gutenberg.org:

* the search runs on our own copy of Gutenberg's offline catalogue
  (`pg_catalog.csv`, one of the catalogue files granted to the public
  domain), fetched at most once a week and kept as a small SQLite index under
  the data root, shared by every reader (lore.gutenberg.catalog);
* a book is fetched from a Gutenberg MIRROR, one EPUB per reader's click,
  unmodified, and cached by its number (lore.gutenberg.books);
* the server only ever talks to the configured mirror and catalogue hosts,
  never to an address a request names; a book is a whole number
  (lore.gutenberg.net).

The reader is shown a plain link to the book's page on gutenberg.org.
"""

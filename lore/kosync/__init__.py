"""KOReader progress sync (KOSync): pull a reader's position from their sync server.

A self-hoster who reads on KOReader syncs progress to a KOSync server
(koreader-sync-server, Booklore, Komga, Kavita, Calibre-Web Automated). LORE
reads that progress and moves the reading position (lore/reading_position.py)
to where the reader actually is. It only ever READS: LORE never writes
progress back, so the device's position is never overwritten.

KOReader and koreader-sync-server are AGPL-3.0; nothing here is copied from
them. This package implements the protocol from its description (a
clean-room implementation, as Komga, Kavita and Booklore did):

- `hashing`: the document id KOReader names a book by (a partial MD5 of the
  file, or the MD5 of its file name);
- `client`: the two GET requests LORE makes, and the URL guard the hosted
  site puts in front of them (lore.kosync.guard);
- `mapping`: a server position (an EPUB xpointer, a PDF page, a percentage)
  as LORE's position (a book finished, or in progress up to a chapter_seq);
- `links`: each book's hash and link status, in the library's lore.db;
- `accounts`: the reader's sync settings (central database, or a local file);
- `sync`: one pass over a library's linked books, never moving backwards.
"""

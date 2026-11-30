"""The document id KOReader gives a book, for the sync server.

Implemented from the protocol's description (lore.kosync): KOReader's
default "binary" id is a partial MD5 of the file's exact bytes: 1024 bytes
read at offset 0 and then at 1024 << 2i for i = 0..10 (1 KiB, 4 KiB, 16 KiB,
... 1 GiB), stopping at the first offset past the end of the file, all fed to
one MD5, as lowercase hex. The "filename" id is the MD5 of the file's base
name, extension included.

So a book links only when the file on the e-reader is byte-for-byte the
file uploaded to LORE: a copy converted, re-zipped or with its metadata
edited by a library manager has another id.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

BINARY = "binary"
FILENAME = "filename"
HASH_METHODS = (BINARY, FILENAME)

SAMPLE = 1024
# The sample offsets: 0, then 1024 << 2i for i in 0..10.
OFFSETS = (0, *(SAMPLE << (2 * i) for i in range(11)))

_DOCUMENT = re.compile(r"[A-Za-z0-9_]+")


def partial_md5(path: Path) -> str:
    """The binary document id of the file at `path` (OSError if unreadable)."""
    digest = hashlib.md5(usedforsecurity=False)
    with open(path, "rb") as f:
        for offset in OFFSETS:
            f.seek(offset)
            sample = f.read(SAMPLE)
            if not sample:
                break
            digest.update(sample)
    return digest.hexdigest()


def filename_md5(name: str) -> str:
    """The filename document id: the MD5 of the base name, extension included."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    return hashlib.md5(base.encode("utf-8"), usedforsecurity=False).hexdigest()


def valid_document(document: str) -> bool:
    """A document id the protocol accepts (letters, digits and underscores)."""
    return bool(_DOCUMENT.fullmatch(document or ""))


def same_document(a: str | None, b: str | None) -> bool:
    """Ids compared without case: Kavita answers in uppercase hex."""
    return bool(a) and bool(b) and a.lower() == b.lower()

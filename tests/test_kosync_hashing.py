"""Golden tests for KOReader's document ids, computed independently here."""
import hashlib
from pathlib import Path

from lore.kosync.hashing import filename_md5, partial_md5, same_document, valid_document

# Written out by hand, not derived from the module: offset 0, then 1 KiB, 4 KiB, ... 1 GiB.
OFFSETS = [0, 1024, 4096, 16384, 65536, 262144, 1048576, 4194304, 16777216, 67108864,
           268435456, 1073741824]


def expected(data: bytes) -> str:
    h = hashlib.md5()
    for off in OFFSETS:
        piece = data[off:off + 1024]
        if not piece:
            break
        h.update(piece)
    return h.hexdigest()


def pattern(n: int) -> bytes:
    return bytes((i * 7 + i // 251) % 256 for i in range(n))


def test_a_file_smaller_than_one_sample(tmp_path: Path):
    p = tmp_path / "small.epub"
    p.write_bytes(b"PK\x03\x04 tiny book")
    assert partial_md5(p) == hashlib.md5(b"PK\x03\x04 tiny book").hexdigest()


def test_a_file_ending_inside_the_third_sample(tmp_path: Path):
    data = pattern(5000)
    p = tmp_path / "b.epub"
    p.write_bytes(data)
    # 0..1023, 1024..2047, then 4096..4999 (short), then 16384 is past the end.
    assert partial_md5(p) == hashlib.md5(data[:2048] + data[4096:5000]).hexdigest()
    assert partial_md5(p) == expected(data)


def test_a_file_exactly_at_a_sample_boundary_stops_there(tmp_path: Path):
    data = pattern(4096)
    p = tmp_path / "b.epub"
    p.write_bytes(data)
    assert partial_md5(p) == hashlib.md5(data[:2048]).hexdigest()


def test_a_large_sparse_file_samples_every_offset(tmp_path: Path):
    p = tmp_path / "big.pdf"
    size = 20 * 1024 * 1024
    with open(p, "wb") as f:
        f.truncate(size)
        for off in OFFSETS:
            if off < size:
                f.seek(off)
                f.write(f"mark-{off}".encode() * 50)
    data = p.read_bytes()
    assert partial_md5(p) == expected(data)
    assert partial_md5(p) != hashlib.md5(data[:1024]).hexdigest()
    assert len(partial_md5(p)) == 32 and partial_md5(p) == partial_md5(p).lower()


def test_one_changed_sampled_byte_changes_the_id_and_an_unsampled_one_does_not(tmp_path: Path):
    data = bytearray(pattern(70000))
    p = tmp_path / "b.epub"
    p.write_bytes(bytes(data))
    before = partial_md5(p)
    data[3000] ^= 0xFF  # between the 1 KiB and 4 KiB samples: not read
    p.write_bytes(bytes(data))
    assert partial_md5(p) == before
    data[4100] ^= 0xFF  # inside the 4 KiB sample
    p.write_bytes(bytes(data))
    assert partial_md5(p) != before


def test_the_filename_id_is_the_md5_of_the_base_name_with_extension():
    assert filename_md5("The Hound.epub") == hashlib.md5(b"The Hound.epub").hexdigest()
    assert filename_md5("/mnt/onboard/Books/The Hound.epub") == filename_md5("The Hound.epub")
    assert filename_md5("Café.epub") == hashlib.md5("Café.epub".encode()).hexdigest()


def test_document_ids_and_case():
    assert valid_document("abc_123") and not valid_document("../x") and not valid_document("")
    assert same_document("ABCDEF", "abcdef")
    assert not same_document(None, "abc") and not same_document("abc", "abd")

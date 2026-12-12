"""Unit-length embeddings, and the one-time fix for stored ones that are not.

Every similarity in LORE assumes unit vectors. LanceDB returns a squared L2
`_distance`, and the query agent turns it into a cosine with `1 - d/2`
(lore/query/agent.py `_cosine`); lore/query/subgraph.py `relevance` takes the
plain dot product as the cosine. Both hold only when |v| = 1. Ollama's
/api/embed normalizes, but an OpenAI-compatible server (llama.cpp and
others) may send raw vectors: then every score lands far below
RELEVANCE_FLOOR and every question finds nothing (a self-hosted report,
2026-12). So `unit` is applied wherever vectors come back from a provider,
and `normalize_library` rewrites the vectors a library already stored.
"""
from __future__ import annotations

import logging
import math
import threading
from pathlib import Path

import numpy as np
import pyarrow as pa

log = logging.getLogger(__name__)

# A vector whose length is off 1 by more than this is not unit. A float32
# vector normalized here is within ~1e-6, so a second run rewrites nothing.
TOLERANCE = 1e-3

# The tables of model embeddings and each one's key column. `entities` is
# left out on purpose: its vectors are centroids of chunk vectors (see
# lore/graph/loader.py `_centroid`), shorter than 1 by construction, and no
# search reads them; normalizing them would only make every open rewrite
# the table again after the next load.
EMBEDDING_TABLES = {"chunks": "chunk_id", "beats": "id", "codex": "id"}

# Rows read per step of the rewrite: each step is one short commit, so a
# reader or writer of the same library never waits long.
BATCH = 512
# Rows read to decide whether a table needs the rewrite.
SAMPLE = 16


def unit(vector: list[float]) -> list[float]:
    """`vector` scaled to length 1. A zero (or non-finite) vector cannot be
    scaled and is returned as it is: its cosine to anything comes out 0.5
    through `1 - d/2`, below every floor, so it matches nothing rather than
    raising."""
    norm = math.sqrt(sum(float(x) * float(x) for x in vector))
    if norm == 0.0 or not math.isfinite(norm):
        log.warning("an embedding of length %s cannot be normalized; kept as is", norm)
        return [float(x) for x in vector]
    return [float(x) / norm for x in vector]


def unit_rows(rows: list[dict]) -> list[dict]:
    """Rows bound for an embedding table, each `vector` at unit length. The
    stores apply this on every write as well, so a vector that did not come
    through the provider (a work unit's embeddings.parquet written before
    LORE normalized) is stored unit too."""
    return [{**row, "vector": unit(row["vector"])} if "vector" in row else row for row in rows]


def _matrix(column: pa.ChunkedArray | pa.Array, width: int) -> np.ndarray:
    if isinstance(column, pa.ChunkedArray):
        column = column.combine_chunks()
    flat = column.flatten().to_numpy(zero_copy_only=False)
    return np.asarray(flat, dtype=np.float64).reshape(-1, width)


def _off_unit(norms: np.ndarray) -> np.ndarray:
    """Rows that need scaling: off 1 by more than TOLERANCE and scalable."""
    return (np.abs(norms - 1.0) > TOLERANCE) & (norms > 0.0) & np.isfinite(norms)


def _width(table) -> int:
    return table.schema.field("vector").type.list_size


def needs_normalizing(table) -> bool:
    """Whether a few rows, spread over the table (its first, last and evenly
    between), hold a vector that is not unit. The last rows are always read:
    vectors from a newly configured server land there."""
    total = table.count_rows()
    if total == 0:
        return False
    picks = {0, total - 1, *(round(i * (total - 1) / (SAMPLE - 1)) for i in range(SAMPLE))}
    picks |= set(range(max(0, total - 4), total))
    rows = table.take_offsets(sorted(picks)).select(["vector"]).to_arrow()
    norms = np.linalg.norm(_matrix(rows["vector"], _width(table)), axis=1)
    return bool(_off_unit(norms).any())


def _quoted(values) -> str:
    return ", ".join("'" + str(v).replace("'", "''") + "'" for v in sorted(set(values)))


def _scaled(rows: pa.Table, width: int) -> tuple[pa.Table, list[bool]]:
    """`rows` with every non-unit vector scaled to 1, and which rows were."""
    matrix = _matrix(rows["vector"], width)
    norms = np.linalg.norm(matrix, axis=1)
    fix = _off_unit(norms)
    matrix[fix] /= norms[fix][:, None]
    field = rows.schema.field("vector")
    vectors = pa.FixedSizeListArray.from_arrays(
        pa.array(matrix.astype(np.float32).reshape(-1)), width).cast(field.type)
    return (rows.set_column(rows.schema.get_field_index("vector"), field, vectors),
            [bool(f) for f in fix])


def normalize_table(db, name: str, key: str) -> int:
    """Rewrite every non-unit vector of table `name` at unit length; return
    how many rows changed. No model is called: a vector's direction is all
    a cosine reads, so scaling it is exact.

    The rows are read BATCH at a time from the version the run started on
    (a fixed snapshot, so the run's own commits never shift the offsets).
    Each batch re-reads its rows from the live table just before writing,
    so a row another writer replaced meanwhile is scaled as it is now, and
    one deleted meanwhile is not brought back. A batch is one atomic
    `merge_insert` on the key; a key held by more than one row (never
    written by LORE, but not ruled out by LanceDB) has its rows deleted and
    added back instead, as a merge would make them all one row's copy."""
    live = db.open_table(name)
    snapshot = db.open_table(name)
    snapshot.checkout(live.version)
    width, total, changed = _width(live), snapshot.count_rows(), 0
    columns = live.schema.names
    for start in range(0, total, BATCH):
        seen = snapshot.take_offsets(list(range(start, min(total, start + BATCH)))) \
            .select([key, "vector"]).to_arrow()
        norms = np.linalg.norm(_matrix(seen["vector"], width), axis=1)
        keys = [k for k, off in zip(seen[key].to_pylist(), _off_unit(norms)) if off]
        if not keys:
            continue
        current = (live.search().where(f"{key} IN ({_quoted(keys)})")
                   .select(columns).limit(None).to_arrow().select(columns))
        scaled, fix = _scaled(current, width)
        if not any(fix):
            continue
        held = current[key].to_pylist()
        shared = {k for k, f in zip(held, fix) if f and held.count(k) > 1}
        unique = scaled.filter(pa.array([f and k not in shared for k, f in zip(held, fix)]))
        if unique.num_rows:
            live.merge_insert(key).when_matched_update_all().execute(unique)
        if shared:
            live.delete(f"{key} IN ({_quoted(shared)})")
            live.add(scaled.filter(pa.array([k in shared for k in held])))
        changed += sum(fix)
    if changed:
        try:
            live.optimize()  # fold the batches' small fragments back together
        except Exception:  # noqa: BLE001 - compaction is tidying, not correctness
            log.warning("compacting %s after normalizing its vectors failed", name, exc_info=True)
    return changed


_checked: set[str] = set()
_locks: dict[str, threading.Lock] = {}
_locks_lock = threading.Lock()


def normalize_library(db, path: Path) -> dict[str, int]:
    """Make every stored embedding in the library at `path` unit length,
    once per process: {table: rows rewritten} for the tables it rewrote.

    Runs where the library is opened (LanceStore). The check is a sample of
    a few rows per table; only a table where one is not unit is rewritten,
    so a library that was always unit pays a few reads, once. A file lock
    in the library keeps two processes (server workers, a CLI beside the
    server) from rewriting the same table at once; whoever finds it held
    skips, and checks again on its next open."""
    marker = str(Path(path).resolve())
    if marker in _checked:
        return {}
    with _locks_lock:  # one lock per library: another user's open never waits on this one
        library_lock = _locks.setdefault(marker, threading.Lock())
    with library_lock:
        if marker in _checked:
            return {}
        done: dict[str, int] = {}
        try:
            import fcntl
        except ImportError:  # not POSIX: the thread lock alone
            fcntl = None
        try:
            lock = open(Path(path) / ".normalize.lock", "a+")
        except OSError:  # a read-only library: nothing this process could rewrite anyway
            log.warning("%s: cannot open the normalize lock; vectors not checked", path)
            return {}
        with lock:
            if fcntl is not None:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return {}
            existing = set(db.list_tables().tables)
            for name, key in EMBEDDING_TABLES.items():
                if name not in existing:
                    continue
                table = db.open_table(name)
                if not needs_normalizing(table):
                    continue
                log.warning("%s: table %s holds embeddings that are not unit length "
                            "(an embedding server that does not normalize); rewriting "
                            "them at unit length", path, name)
                done[name] = normalize_table(db, name, key)
                log.warning("%s: normalized %d vectors in table %s", path, done[name], name)
        _checked.add(marker)
        return done

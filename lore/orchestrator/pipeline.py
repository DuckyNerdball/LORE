"""The stage runner: drives one book through its stages, saving where it is.

A stage declares its items and skips the ones already done, so running it
again after a stop does only the missing work. The runner owns the
`book_jobs` row (see jobs.py): a QuotaStop parks the job as waiting_quota
until the daily allowance resets; Gemini's 402 (prepaid credit used up, from
any stage) parks it as waiting_key with a friendly reason, resumable with
Continue; any other exception marks it failed.

Not everything that stops a book is a day's wait (`_pause_for`). A provider
that could not be reached (a transport failure or a 5xx, after the patient
client's own retries) and a per-minute limit that outlasted its patience
park it as waiting_quota for a few minutes instead (BookJob.retries counts
them; each waits longer, SHORT_PAUSES), never as failed. Either way the
book resumes on its own at `resumable_at` (the worker's queue in multi mode,
the web app's sweep in local mode), and Continue still means "now" for a
short pause. After MAX_SHORT_PAUSES in a row with no progress, the book
waits for Continue.

A later stage that finds completed extraction units with missing or damaged
files (DamagedUnitsError, after a hard kill) sends the book back to
`extract` once in the same run, which redoes exactly those units; a run
with no extract stage fails with the job saved at `extract`, so Continue
re-extracts them.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Protocol

from lore import library_lock
from lore.config import LoreConfig
from lore.graph.artifacts import DamagedUnitsError
from lore.inference import key_scope
from lore.inference.gemini import (
    CREDIT_MESSAGE,
    GeminiCreditError,
    GeminiQuotaError,
    GeminiServerError,
    GeminiTransportError,
    limits_for,
)
from lore.inference.providers import factory as providers
from lore.orchestrator import jobs, plan
from lore.orchestrator.gemini_budget import calls_today, today

# Order matters. `beats` needs the loaded graph (its entities), so it follows load;
# `codex` profiles entities from their beats and passages, so it follows beats.
# `remove` and `reassign` belong to moving a book to another world (see
# move.py): take it out of the graph, change its world, then load and
# beats as usual. Only a move runs them, ahead of `load`.
STAGES = ("chunk", "extract", "remove", "reassign", "load", "disambiguate",
          "beats", "codex", "ready")


class QuotaStop(Exception):
    """The daily Gemini allowance (or the answer reserve) is reached.

    Raised by a stage; the runner parks the job as waiting_quota.
    """


class KeyStop(Exception):
    """The user's Gemini key is missing or Gemini refused it (multi mode).

    Raised by the worker's stage guard (lore.worker); the runner parks the
    job as waiting_key, resumable once a working key is saved. Local mode
    never raises it.
    """


class ProviderSwitch(QuotaStop):
    """The user switched provider (or removed the key in use) mid-job.

    Raised at a safe point (JobCtl.spend_check, before a request, between
    items); the runner parks the job as idle with SWITCH_REASON, and the
    worker requeues it to resume on the new provider. A QuotaStop so every
    path that halts cleanly on a spent allowance (extraction never retries
    or dead-letters on one) halts the same way on this.
    """


SWITCH_REASON = "Paused: you switched AI provider. Continuing with your new choice."

JobRefused = jobs.JobRefused  # run_book will not start (see jobs.py)


def caused_by(exc: BaseException | None, kind: type | tuple[type, ...]) -> bool:
    """True when `exc` or anything in its cause/context chain is a `kind`."""
    return cause_of(exc, kind) is not None


def cause_of(exc: BaseException | None, kind: type | tuple[type, ...]):
    """The first `kind` in `exc`'s cause/context chain (itself first), or None."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        if isinstance(exc, kind):
            return exc
        seen.add(id(exc))
        exc = exc.__cause__ or exc.__context__
    return None


# Short pauses (see the module docstring): the wait before the n-th one in a
# row is resumed, doubling from two minutes up to an hour; after
# MAX_SHORT_PAUSES with no progress the book waits for Continue instead
# (about four hours of trying in all).
FIRST_SHORT_PAUSE = timedelta(minutes=2)
LONGEST_SHORT_PAUSE = timedelta(hours=1)
MAX_SHORT_PAUSES = 8
_DETAIL_CHARS = 600

UNREACHABLE = "unreachable"   # transport failure or 5xx, after retries
RATE_LIMITED = "rate_limited"  # a per-minute limit (or an overload)
DAILY = "daily"               # a day's allowance: wait for the reset


def short_pause_delay(retries: int) -> timedelta:
    """How long the `retries`-th short pause in a row waits (1 = the first)."""
    return min(LONGEST_SHORT_PAUSE, FIRST_SHORT_PAUSE * 2 ** max(0, retries - 1))


log = logging.getLogger(__name__)


def _log_failure(book_id: str, stage: str, exc: BaseException) -> None:
    """The full traceback of a step that failed a book, in the worker's log:
    the job row keeps only the one-line message, and a reader (#32) had to
    reproduce a failure by hand to find where it came from. A spent daily
    allowance is expected, so it gets one line."""
    if cause_of(exc, GeminiQuotaError) is not None:
        log.info("book %s: %s stopped on the provider's allowance: %s", book_id, stage, exc)
    else:
        log.error("book %s: %s failed", book_id, stage, exc_info=exc)


def pause_kind(exc: BaseException) -> tuple[str, float | None]:
    """(UNREACHABLE, RATE_LIMITED or DAILY, the provider's retry-after in
    seconds) for an exception that stops a book. DAILY covers a plain
    QuotaStop (the processing reserve, the token cap) and a 429 that is, or
    may be, a daily allowance."""
    if caused_by(exc, (GeminiTransportError, GeminiServerError)):
        return UNREACHABLE, None
    quota = cause_of(exc, GeminiQuotaError)
    if quota is not None and not getattr(quota, "daily", True):
        return RATE_LIMITED, getattr(quota, "retry_after", None)
    return DAILY, None


def _utc_clock(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%H:%M")


@dataclass
class StageContext:
    conn: sqlite3.Connection
    config: LoreConfig
    book_id: str


class Stage(Protocol):
    name: str

    def total(self, ctx: StageContext) -> int: ...

    def run(self, ctx: StageContext, job_ctl: "JobCtl") -> None: ...


def processing_budget_left(conn: sqlite3.Connection, config: LoreConfig,
                           day: str) -> int:
    """Requests left today across the extraction cascade, from the ledger."""
    models = dict.fromkeys(config.extraction.gemini_models)
    return sum(max(0, limits_for(m).rpd - calls_today(conn, m, day))
               for m in models)


Clock = Callable[[], datetime]


def wall_clock() -> datetime:
    return datetime.now(timezone.utc)


def _db_path(conn: sqlite3.Connection) -> str:
    return next(r[2] for r in conn.execute("PRAGMA database_list") if r[1] == "main")


@contextmanager
def keep_alive(conn: sqlite3.Connection, book_id: str, clock: Clock = wall_clock,
               interval: float = 30.0) -> Iterator[None]:
    """Heartbeat the job row every `interval` seconds while the body runs.

    A daemon thread with its OWN connection (sqlite connections are not
    shared across threads). Stopped and joined on exit, whatever the exit:
    success, QuotaStop or failure, so it never writes after the stage.
    """
    stop = threading.Event()
    path = _db_path(conn)

    def beat() -> None:
        own = sqlite3.connect(path, timeout=5)
        try:
            while not stop.wait(interval):
                try:
                    with own:
                        own.execute(
                            "UPDATE book_jobs SET updated_at = ?"
                            " WHERE book_id = ? AND state = 'running'",
                            (jobs._iso(jobs._aware(clock())), book_id))
                except sqlite3.Error:
                    pass  # a busy database: the next beat tries again
        finally:
            own.close()

    thread = threading.Thread(target=beat, name="lore-keepalive", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


class JobCtl:
    """What a running stage uses to report progress and check the budget.

    `clock` is read on every call, so a long run keeps stamping fresh times.
    """

    def __init__(self, ctx: StageContext, clock: Clock = wall_clock) -> None:
        self._ctx = ctx
        self._clock = clock

    def _moment(self) -> datetime:
        return self._clock()

    def advance(self, done: int) -> None:
        jobs.advance(self._ctx.conn, self._ctx.book_id, done, now=self._moment())

    def heartbeat(self) -> None:
        jobs.heartbeat(self._ctx.conn, self._ctx.book_id, now=self._moment())

    def progress(self, done: int, total: int) -> None:
        """Both counts, for a stage that learns its total once under way."""
        jobs.set_progress(self._ctx.conn, self._ctx.book_id, done, total,
                          now=self._moment())

    def spend_check(self) -> None:
        """Call before each Gemini request; stops once only the answer
        reserve (or less) of today's requests remains."""
        cfg = self._ctx.config
        if key_scope.provider_changed():
            raise ProviderSwitch(SWITCH_REASON)
        if not providers.on_gemini(cfg):
            # Claude, OpenAI or a paid Gemini plan: billed to the user, so no
            # free-tier ledger and no reserve; only the user's own daily token
            # cap stops processing.
            if key_scope.over_token_cap():
                raise QuotaStop("your daily token cap is reached (Account settings);"
                                " processing continues after midnight Pacific")
            return
        left = processing_budget_left(self._ctx.conn, cfg, today(self._moment()))
        reserve = cfg.processing.answer_reserve
        if left <= reserve:
            raise QuotaStop(
                f"Gemini processing reserve reached ({left} requests left today,"
                f" {reserve} held back for answering questions)")


def _next_stage(name: str) -> str:
    return STAGES[min(STAGES.index(name) + 1, len(STAGES) - 1)]


def run_book(conn: sqlite3.Connection, config: LoreConfig, book_id: str,
             stages: list[Stage], *, clock: Clock | None = None,
             now: datetime | None = None, force: bool = False,
             claimed: bool = False,
             keepalive_interval: float = 30.0) -> jobs.BookJob:
    """Run `stages` (in the given order) for one book, resuming a saved job.

    `clock` is a callable read on every stamp (default: the wall clock);
    `now` is shorthand for a fixed clock, for tests. `claimed` means the
    caller already marked the row running (jobs.claim_job) and owns it.

    Returns the final job row (done, waiting_quota or failed). Raises
    JobRefused, leaving the row untouched, when a fresh `running` row exists
    (never overridden, even by `force`) or when the allowance has not reset
    yet (`force` overrides that one), and while a book of the library is
    being deleted (lore.library_lock).
    """
    if clock is None:
        clock = (lambda: now) if now is not None else wall_clock
    job = jobs.get_job(conn, book_id)
    if not claimed:
        if job is not None and jobs.is_fresh(job, clock()):
            raise JobRefused("a job is already running for this book")
        if (job is not None and job.state == jobs.WAITING_QUOTA and not force):
            ok, why = jobs.can_continue(job, clock())
            if not ok:
                raise JobRefused(why)

    # Held for the whole run: a book's delete (lore.book_delete) never
    # overlaps a run that writes the same stores, and no run starts while
    # one is under way. The claimed row is left as it was (see above).
    try:
        held = library_lock.hold(config.data_dir, exclusive=False)
        held.__enter__()
    except library_lock.LibraryBusy:
        raise JobRefused("a book of this library is being deleted;"
                         " try again in a moment") from None
    try:
        return _run_stages(conn, config, book_id, stages, clock, job, claimed,
                           keepalive_interval)
    finally:
        held.__exit__(None, None, None)


def _run_stages(conn: sqlite3.Connection, config: LoreConfig, book_id: str,
                stages: list[Stage], clock: Clock, job: jobs.BookJob | None,
                claimed: bool, keepalive_interval: float) -> jobs.BookJob:
    # Resume at the saved stage; a finished or absent job starts over, which
    # is safe because every stage skips what it has already done.
    resume_at = 0
    if job is not None and job.state != jobs.DONE and job.stage in STAGES:
        resume_at = STAGES.index(job.stage)

    # Claim the row once, atomically, and own it until the run ends: every
    # later stamp is unguarded, and the row stays `running` between stages.
    if not claimed:
        jobs.claim_job(conn, book_id, now=clock())
    provider = providers.active_provider(config)
    model = providers.processing_model(config)
    jobs.set_provider(conn, book_id, provider)

    ctx = StageContext(conn, config, book_id)
    ctl = JobCtl(ctx, clock)
    queue = [stage for stage in stages if STAGES.index(stage.name) >= resume_at]
    rewound = False
    while queue:
        stage = queue.pop(0)
        total = stage.total(ctx)
        jobs.start_job(conn, book_id, stage.name, total, now=clock(), guard=False)
        jobs.reset_stage_clock(conn, book_id)
        try:
            with keep_alive(conn, book_id, clock, keepalive_interval):
                stage.run(ctx, ctl)
        except KeyStop as stop:
            jobs.stop_key(conn, book_id, str(stop), now=clock())
            return jobs.get_job(conn, book_id)
        except Exception as exc:  # noqa: BLE001 - sorted below
            if caused_by(exc, DamagedUnitsError) and stage.name != "extract":
                # The damaged units are already demoted to `failed`.
                at = next((i for i, s in enumerate(stages) if s.name == "extract"), None)
                if at is not None and not rewound:
                    rewound = True
                    queue = list(stages[at:])
                    continue
                _log_failure(book_id, stage.name, exc)
                jobs.fail(conn, book_id, f"{type(exc).__name__}: {exc}"[:4000],
                          now=clock())
                jobs.set_stage(conn, book_id, "extract")
                return jobs.get_job(conn, book_id)
            if caused_by(exc, ProviderSwitch):
                jobs.stop_switch(conn, book_id, SWITCH_REASON, now=clock())
                return jobs.get_job(conn, book_id)
            if caused_by(exc, GeminiCreditError):
                # Gemini 402: the key's prepaid credit is used up. Paused with
                # a fixed, friendly reason (never Google's JSON); Continue
                # resumes it once topped up, or on another provider.
                jobs.stop_key(conn, book_id, CREDIT_MESSAGE, now=clock())
                return jobs.get_job(conn, book_id)
            kind, retry_after = pause_kind(exc)
            if kind == DAILY and not isinstance(exc, QuotaStop):
                _log_failure(book_id, stage.name, exc)
                jobs.fail(conn, book_id, f"{type(exc).__name__}: {exc}"[:4000],
                          now=clock())
                return jobs.get_job(conn, book_id)
            _pause(conn, book_id, stage.name, exc, kind, retry_after, job,
                   providers.label(provider), clock())
            return jobs.get_job(conn, book_id)
        try:  # this stage's measured speed, for the next book's estimates
            plan.record_stage(conn, book_id, stage.name, provider, model, clock())
        except sqlite3.Error:
            pass
        jobs.finish_stage(conn, book_id, _next_stage(stage.name), now=clock(),
                          keep_running=True)
    jobs.done(conn, book_id, now=clock())
    return jobs.get_job(conn, book_id)


def _progressed(before: jobs.BookJob | None, after: jobs.BookJob) -> bool:
    """Whether this run got further than the row it started from."""
    if before is None or before.stage not in STAGES or after.stage not in STAGES:
        return True
    if STAGES.index(after.stage) != STAGES.index(before.stage):
        return STAGES.index(after.stage) > STAGES.index(before.stage)
    return after.done_items > before.done_items


def _pause(conn: sqlite3.Connection, book_id: str, stage: str, exc: BaseException,
           kind: str, retry_after: float | None, before: jobs.BookJob | None,
           label: str, now: datetime) -> None:
    """Park the book as waiting_quota with a plain reason: until the daily
    reset (DAILY), or for a short, growing wait (UNREACHABLE, RATE_LIMITED);
    a book that has had too many short ones in a row waits for Continue."""
    cur = jobs.get_job(conn, book_id)
    where = f" (during {stage}: {cur.done_items}/{cur.total_items})"
    provider_error = cause_of(exc, GeminiQuotaError) or cause_of(
        exc, (GeminiTransportError, GeminiServerError))
    detail = f" Details: {exc}"[:_DETAIL_CHARS] if provider_error is not None else ""
    if getattr(provider_error, "provider", None):  # the error knows best
        label = providers.label(provider_error.provider)
    if kind == DAILY:
        reset = jobs.next_reset_utc(now)
        if provider_error is None:  # the reserve, the token cap: their own words
            reason = f"{exc}{where}"
        elif label == "Gemini":
            reason = ("Paused: Gemini's free-tier daily limit is used up. It resets at"
                      f" midnight Pacific (\u2248 {_utc_clock(reset)} UTC){where}.{detail}")
        else:
            reason = (f"Paused: {label} refused more requests for now. LORE tries"
                      f" again after midnight Pacific (\u2248 {_utc_clock(reset)} UTC)"
                      f"{where}.{detail}")
        jobs.stop_quota(conn, book_id, reason[:4000], now=now)
        return
    retries = 1 if _progressed(before, cur) else (before.retries if before else 0) + 1
    if retries > MAX_SHORT_PAUSES:
        jobs.stop_switch(conn, book_id, (
            f"Paused: LORE couldn't reach {label} after several tries. Press Continue"
            f" to try again{where}.{detail}")[:4000], now=now)
        return
    delay = short_pause_delay(retries)
    if retry_after is not None:
        delay = max(delay, timedelta(seconds=retry_after))
    minutes = max(1, round(delay.total_seconds() / 60))
    soon = f"about {minutes} minute{'s' if minutes != 1 else ''}"
    if kind == UNREACHABLE:
        reason = f"Paused: LORE couldn't reach {label}; it will retry in {soon}"
    else:
        reason = (f"Paused: {label} is limiting how fast LORE can send requests"
                  f" (a per-minute limit, or it is busy); LORE continues in {soon}")
    jobs.stop_quota(conn, book_id, f"{reason}{where}.{detail}"[:4000], now=now,
                    resume_at=now + delay, retries=retries)

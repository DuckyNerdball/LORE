import { addedTime, buildEntries, processingState, readingFraction, readingLine } from "./libraryModel";
import type { LibraryBook, PositionBook, ReadingPositionData, World } from "./types";

const job = (state: string) => ({ stage: "extract", state, done: 0, total: 1, stopped_reason: null, resumable_at: null, can_continue: false, continue_reason: "" }) as LibraryBook["job"];
const book = (o: Partial<LibraryBook> = {}): LibraryBook => ({ id: "b", title: "B", author: null, status: "graphed", world: "W", series: null, series_index: null, job: null, ...o });

test("processing state: running and queued books are processing, paused and failed need attention, a graphed book is ready", () => {
  expect(processingState(book({ job: job("running") }))).toBe("processing");
  expect(processingState(book({ processing: true, status: "ingested" }))).toBe("processing");
  expect(processingState(book({ status: "ingested" }), new Set(["b"]))).toBe("processing");
  for (const s of ["failed", "waiting_quota", "waiting_key", "idle"]) expect(processingState(book({ job: job(s) }))).toBe("attention");
  expect(processingState(book({ job: job("done") }))).toBe("ready");
  expect(processingState(book())).toBe("ready");
  expect(processingState(book({ status: "chunked" }))).toBe("not_processed");
});

test("the server's UTC timestamp reads as UTC, and a missing or odd one is unknown", () => {
  expect(addedTime("2026-01-02 03:04:05")).toBe(Date.UTC(2026, 0, 2, 3, 4, 5) / 1000);
  expect(addedTime("2026-01-02T03:04:05Z")).toBe(Date.UTC(2026, 0, 2, 3, 4, 5) / 1000);
  expect(addedTime(null)).toBeNull();
  expect(addedTime("yesterday")).toBeNull();
});

test("entries join each book with its world, its reading progress and when it was last read", () => {
  const worlds: World[] = [{ id: 7, name: "W", books: [] }];
  const pb = (id: string, state: PositionBook["state"], chapter: number): PositionBook =>
    ({ id, title: id, series: null, series_index: null, chapters: 4, order: "unknown", state, progress_chapter: chapter,
      sections: [1, 2, 3, 4].map((n) => ({ seq: n * 2, number: n, heading: null })) });
  const position = { world: { id: 7, name: "W" }, enabled: true, book_id: null, chapter: 0, read_books: [], books: [pb("b", "reading", 6), pb("c", "finished", 0)] } as ReadingPositionData;
  const entries = buildEntries([book(), book({ id: "c" }), book({ id: "z", world: null, added_at: "2026-01-02 03:04:05" })], worlds, [position], (id) => (id === "b" ? { seq: 2, scroll: 0, at: 99 } : null));
  expect(entries.map((e) => [e.book.id, e.worldId, e.lastRead])).toEqual([["b", 7, 99], ["c", 7, null], ["z", null, null]]);
  expect(entries[0].reading).toEqual({ state: "reading", chapter: 3, chapters: 4 });
  expect(entries[2].reading).toEqual({ state: "not_started", chapter: 0, chapters: 0 });
  expect(entries[2].added).toBe(Date.UTC(2026, 0, 2, 3, 4, 5) / 1000);
});

test("finished only when marked or read past the end; reading with a place; else not started", () => {
  const sections = [1, 2, 3, 4].map((n) => ({ seq: n * 2, number: n, heading: null }));
  const state = (o: Partial<PositionBook>, place: { seq: number; scroll: number } | null = null) => {
    const pb = { id: "b", title: "B", series: null, series_index: null, chapters: 4, order: "unknown", state: "finished", progress_chapter: 0, sections, ...o } as PositionBook;
    const data = { world: { id: 7, name: "W" }, enabled: false, book_id: null, chapter: 0, read_books: [], books: [pb] } as ReadingPositionData;
    const [e] = buildEntries([book()], [], [data], () => place);
    return [e.reading.state, e.reading.chapter];
  };
  // The server's default "finished" says nothing about a book never opened.
  expect(state({})).toEqual(["not_started", 0]);
  expect(state({ marked_finished: true })).toEqual(["finished", 0]);
  expect(state({}, { seq: 4, scroll: 0.5 })).toEqual(["reading", 2]);
  expect(state({}, { seq: 8, scroll: 0.2 })).toEqual(["reading", 4]);
  expect(state({}, { seq: 8, scroll: 1 })).toEqual(["finished", 0]);
  expect(state({}, { seq: 9, scroll: 0 })).toEqual(["finished", 0]);
  expect(state({ state: "reading", progress_chapter: 6 })).toEqual(["reading", 3]);
  expect(state({ state: "reading", progress_chapter: 8 })).toEqual(["finished", 0]);
  expect(state({ state: "not_started" }, { seq: 4, scroll: 0 })).toEqual(["not_started", 0]);
});

test("the reading line: chapter and percent, reading, finished, not started", () => {
  expect(readingLine({ state: "reading", chapter: 12, chapters: 35 })).toBe("Ch. 12 · 34%");
  expect(readingLine({ state: "reading", chapter: 1, chapters: 0 })).toBe("Ch. 1");
  expect(readingLine({ state: "reading", chapter: 0, chapters: 0 })).toBe("Reading");
  expect(readingLine({ state: "finished", chapter: 0, chapters: 9 })).toBe("Finished");
  expect(readingLine({ state: "not_started", chapter: 0, chapters: 9 })).toBe("Not started");
  expect(readingFraction({ state: "reading", chapter: 5, chapters: 10 })).toBe(0.5);
  expect(readingFraction({ state: "finished", chapter: 0, chapters: 10 })).toBe(1);
});

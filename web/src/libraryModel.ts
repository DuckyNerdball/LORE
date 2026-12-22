// What the Library page knows about each book: the server's book row joined with its world, its reading progress
// (the per-world list the server stores and the place saved in this browser) and when it was last read here. Pure: the page, its filters and
// its sort all work on these entries.
import { chapterOf, storyOf } from "./progress";
import { LIBPAGE } from "./messages";
import type { BookPlace } from "./readerStore";
import type { LibraryBook, PositionBook, ProgressState, ReadingPositionData, World } from "./types";

export type ReadingState = ProgressState;
// A saved place this far through the last chapter has reached the end.
const READ_TO_THE_END = 0.95;

export type ProcessingState = "ready" | "processing" | "attention" | "not_processed";

export interface BookReading { state: ReadingState; chapter: number; chapters: number }

export interface LibraryEntry {
  book: LibraryBook;
  /** The world's id; null for a book in no world. */
  worldId: number | null;
  reading: BookReading;
  processing: ProcessingState;
  /** Seconds since the epoch; null when never opened in Read here, or unknown. */
  lastRead: number | null;
  added: number | null;
}

/** Where a book is in processing, as the filter and the book's status line see it. `active`: books just started, whose
 *  job may not have shown up in the list yet. */
export function processingState(book: LibraryBook, active: ReadonlySet<string> = new Set()): ProcessingState {
  const state = book.job?.state;
  if (state === "running" || book.processing || active.has(book.id)) return "processing";
  if (state === "failed" || state === "waiting_quota" || state === "waiting_key" || state === "idle") return "attention";
  if (state === "done" || (!book.job && book.status === "graphed")) return "ready";
  return "not_processed";
}

/** The server stores "YYYY-MM-DD HH:MM:SS" in UTC. */
export function addedTime(value: string | null | undefined): number | null {
  if (!value) return null;
  const t = Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value.replace(" ", "T")}Z`);
  return Number.isFinite(t) ? Math.floor(t / 1000) : null;
}

/** How far the reader is, for the Library. The server's progress list calls every book finished until told otherwise
 *  (nothing is held back), so here a book is finished only when the reader said so or their place is past its end;
 *  with a place in it, it is being read; otherwise it was never started. */
function readingOf(book: PositionBook | undefined, place: BookPlace | null): BookReading {
  const story = book ? storyOf(book) : [];
  const end = story.at(-1)?.seq ?? Infinity;
  const at = (state: ReadingState, chapter = 0): BookReading => ({ state, chapter, chapters: story.length });
  if (book?.marked_finished) return at("finished");
  if (book?.state === "not_started") return at("not_started");
  if (place && (place.seq > end || (place.seq === end && place.scroll >= READ_TO_THE_END))) return at("finished");
  // The server's chapter is the last one read through, so the story's last one means the end.
  if (book?.state === "reading") return book.progress_chapter >= end ? at("finished") : at("reading", chapterOf(book, book.progress_chapter));
  return place ? at("reading", book ? chapterOf(book, place.seq) : 0) : at("not_started");
}

export function buildEntries(books: LibraryBook[], worlds: World[], positions: ReadingPositionData[],
  placeOf: (bookId: string) => BookPlace | null, active: ReadonlySet<string> = new Set()): LibraryEntry[] {
  const worldId = new Map(worlds.map((w) => [w.name, w.id]));
  const progress = new Map(positions.flatMap((p) => p.books.map((b) => [b.id, b] as const)));
  return books.map((book) => {
    const place = placeOf(book.id);
    return {
      book, worldId: book.world ? worldId.get(book.world) ?? null : null,
      reading: readingOf(progress.get(book.id), place),
      processing: processingState(book, active), lastRead: place?.at ?? null, added: addedTime(book.added_at),
    };
  });
}

/** "Ch. 12 · 34%", "Reading" (no chapter known), "Finished" or "Not started". */
export function readingLine(r: BookReading): string {
  if (r.state === "finished") return LIBPAGE.finished;
  if (r.state === "not_started") return LIBPAGE.readingStart;
  if (r.chapter === 0) return LIBPAGE.readingStates.reading;
  return LIBPAGE.chapter(r.chapter, r.chapters > 0 ? Math.min(100, Math.round((r.chapter / r.chapters) * 100)) : null);
}

/** The share read, 0 to 1, for a progress bar; null where it is not known. */
export function readingFraction(r: BookReading): number | null {
  if (r.state === "finished") return 1;
  if (r.state === "not_started") return 0;
  return r.chapters > 0 ? Math.min(1, r.chapter / r.chapters) : null;
}

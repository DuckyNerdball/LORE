// What the Library page knows about each book: the server's book row joined with its world, its reading progress
// (the per-world list the server stores) and when it was last read in this browser. Pure: the page, its filters and
// its sort all work on these entries.
import { chapterOf, storyOf } from "./progress";
import { LIBPAGE } from "./messages";
import type { LibraryBook, PositionBook, ProgressState, ReadingPositionData, World } from "./types";

export type ReadingState = ProgressState;
export type ProcessingState = "ready" | "processing" | "attention" | "not_processed";

export interface BookReading { state: ReadingState; chapter: number; chapters: number }

export interface LibraryEntry {
  book: LibraryBook;
  /** The world's id; null for a book in no world. */
  worldId: number | null;
  reading: BookReading | null;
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

function readingOf(book: PositionBook): BookReading {
  return { state: book.state, chapter: book.state === "reading" ? chapterOf(book, book.progress_chapter) : 0, chapters: storyOf(book).length };
}

export function buildEntries(books: LibraryBook[], worlds: World[], positions: ReadingPositionData[],
  lastRead: (bookId: string) => number | null, active: ReadonlySet<string> = new Set()): LibraryEntry[] {
  const worldId = new Map(worlds.map((w) => [w.name, w.id]));
  const place = new Map(positions.flatMap((p) => p.books.map((b) => [b.id, b] as const)));
  return books.map((book) => {
    const position = place.get(book.id);
    return {
      book, worldId: book.world ? worldId.get(book.world) ?? null : null,
      reading: position ? readingOf(position) : null,
      processing: processingState(book, active), lastRead: lastRead(book.id), added: addedTime(book.added_at),
    };
  });
}

/** "Ch. 12 · 34%", "Finished", "Not started"; null where the server has no progress for the book. */
export function readingLine(r: BookReading | null): string | null {
  if (!r) return null;
  if (r.state === "finished") return LIBPAGE.finished;
  if (r.state === "not_started") return LIBPAGE.readingStart;
  return LIBPAGE.chapter(r.chapter, r.chapters > 0 ? Math.min(100, Math.round((r.chapter / r.chapters) * 100)) : null);
}

/** The share read, 0 to 1, for a progress bar; null where there is nothing to show. */
export function readingFraction(r: BookReading | null): number | null {
  if (!r) return null;
  if (r.state === "finished") return 1;
  if (r.state === "not_started") return 0;
  return r.chapters > 0 ? Math.min(1, r.chapter / r.chapters) : null;
}

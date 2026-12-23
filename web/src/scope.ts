// The scope chip's logic: which books the shown world holds, and the chip's text in three lengths (the bar shows the
// longest that fits its screen). All of it comes from the app's real state: the worlds (which books each holds), the
// books' filter and the reading progress the server stores per world.
// Also what the selection shows: what is in none of the selected books is not in the graph or the explorer's panels.
import { createContext } from "react";
import { api, isError } from "./api";
import { POSITION, SCOPE, WORLDS } from "./messages";
import { bookLabel, chapterOf, storyOf, topBarLabel } from "./progress";
import type { Book, EntityKind, PositionBook, ReadingPositionData, World } from "./types";
import { ALL_WORLDS } from "./worlds";

/** The books the reader has unselected, for the panels inside the graph pane. */
export const HiddenBooks = createContext<ReadonlySet<string>>(new Set());

/** Whether something in these books is shown: one of them is selected. With no known book it is shown. */
export const inScope = (books: string[], hidden: ReadonlySet<string>) => books.length === 0 || books.some((b) => !hidden.has(b));

// Ids per /api/entities request: keeps the URL well under the server's request-line limit.
const LOOKUP_BATCH = 100;
export async function lookupEntities(ids: string[], world?: string): Promise<EntityKind[]> {
  const batches = [];
  for (let i = 0; i < ids.length; i += LOOKUP_BATCH) batches.push(api.entities(ids.slice(i, i + LOOKUP_BATCH), world));
  return (await Promise.all(batches)).flatMap((r) => (isError(r) ? [] : r.entities));
}

/** Which of these entities are in none of the selected books (nothing is asked while every book is selected). */
export async function outOfScope(ids: string[], world: string | undefined, hidden: ReadonlySet<string>): Promise<Set<string>> {
  if (hidden.size === 0) return new Set();
  return new Set((await lookupEntities(ids, world)).filter((e) => !inScope(e.books, hidden)).map((e) => e.id));
}

export interface BookGroup { world: World | null; books: Book[] }

/** The books of the shown world (every world's, grouped, under "All worlds"). Books in no world come last, ungrouped. */
export function scopeGroups(books: Book[], worlds: World[], world: string): BookGroup[] {
  const byId = new Map(books.map((b) => [b.id, b]));
  const shown = world === ALL_WORLDS ? worlds : worlds.filter((w) => String(w.id) === world);
  const groups = shown.map((w) => ({ world: w, books: w.books.map((b) => byId.get(b.id)).filter((b): b is Book => !!b) }));
  if (world !== ALL_WORLDS) return groups;
  const placed = new Set(groups.flatMap((g) => g.books.map((b) => b.id)));
  const loose = books.filter((b) => !placed.has(b.id));
  return loose.length ? [...groups, { world: null, books: loose }] : groups;
}

export interface Chip { full: string; mid: string; short: string; limited: boolean }

const join = (parts: (string | false | null | undefined)[]) => parts.filter(Boolean).join(" \u00b7 ");

/** The chapter being read, named: "Ch. 12 · The Chase", and the book too when the world has several. */
function reading(book: PositionBook, withBook: boolean) {
  const n = chapterOf(book, book.progress_chapter);
  const heading = storyOf(book).find((s) => s.number === n)?.heading ?? null;
  return { full: join([POSITION.chapterName(n, heading), withBook && book.title]), short: n === 0 ? POSITION.chapterName(0, null) : `Ch. ${n}` };
}

export function scopeChip({ world, worlds, books, hidden, lists, focused = null }:
  { world: string; worlds: World[]; books: Book[]; hidden: Set<string>; lists: ReadingPositionData[]; focused?: PositionBook | null }): Chip {
  const all = world === ALL_WORLDS;
  const inScope = scopeGroups(books, worlds, world).flatMap((g) => g.books);
  const graphed = inScope.filter((b) => b.status === "graphed");
  const shown = graphed.filter((b) => !hidden.has(b.id)).length;
  const count = !graphed.length ? (inScope.length ? SCOPE.noneSetUp : SCOPE.noBooks) : !shown ? SCOPE.noBooksShown : SCOPE.booksOf(shown, graphed.length);
  const where = all ? WORLDS.all : worlds.find((w) => String(w.id) === world)?.name ?? "";
  const limitedWorlds = lists.filter((l) => l.books.some((b) => b.state !== "finished"));
  const limited = limitedWorlds.length > 0;
  let [full, mid, short] = [SCOPE.limitOff, SCOPE.limitOffShort, SCOPE.limitOffShort];
  const listed = lists.flatMap((l) => l.books);
  if (!focused && listed.length && listed.every((b) => b.state === "not_started")) {
    full = mid = short = POSITION.states.not_started;
  } else if (limited && all) {
    [full, mid, short] = [SCOPE.worldsLimited(limitedWorlds.length), SCOPE.limitsOn, SCOPE.limitsOn];
  } else if (limited || focused) {
    const now = (focused ? [focused] : listed.filter((b) => b.state === "reading"));
    if (focused && focused.state !== "reading") { full = mid = short = bookLabel(focused); }
    else if (now.length) {
      const r = reading(now[0], !!focused || (lists[0]?.books.length ?? 0) > 1);
      const more = now.length > 1 ? ` ${POSITION.more(now.length - 1)}` : "";
      [full, mid, short] = [r.full + more, r.short + more, r.short + more];
    } else full = mid = short = topBarLabel(lists);
  }
  return { full: join([where, count, full]), mid: join([count, mid]), short, limited };
}

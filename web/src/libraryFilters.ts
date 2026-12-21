// The Library page's filters and sort, and how they live in the address (so back and shared links keep them).
// Everything here is pure: the page passes in entries (libraryModel.ts) and a query.
import type { LibraryEntry, ProcessingState, ReadingState } from "./libraryModel";
import { ALL_WORLDS } from "./worlds";

export const NO_WORLD = "none";
export const SORTS = ["recent", "added", "title", "author", "series"] as const;
export type SortKey = (typeof SORTS)[number];
export const READING_STATES: ReadingState[] = ["not_started", "reading", "finished"];
export const PROCESSING_STATES: ProcessingState[] = ["ready", "processing", "attention", "not_processed"];

export interface LibraryQuery {
  q: string;
  /** "all", a world's id, or NO_WORLD (books in no world). */
  world: string;
  reading: ReadingState[];
  processing: ProcessingState[];
  series: string | null;
  author: string | null;
  sort: SortKey;
  /** A book just added: marked and watched. Not a filter. */
  focus: string | null;
}

export const DEFAULT_QUERY: LibraryQuery = { q: "", world: ALL_WORLDS, reading: [], processing: [], series: null, author: null, sort: "recent", focus: null };

const pick = <T extends string>(raw: string | null, allowed: readonly T[]): T[] =>
  (raw ?? "").split(",").filter((v): v is T => (allowed as readonly string[]).includes(v));

/** The query an address (its `?…`) asks for; anything unknown falls back to the default. */
export function parseQuery(search: string): LibraryQuery {
  const p = new URLSearchParams(search);
  const sort = p.get("sort");
  return {
    q: p.get("q") ?? "",
    world: p.get("world") || ALL_WORLDS,
    reading: pick(p.get("reading"), READING_STATES),
    processing: pick(p.get("processing"), PROCESSING_STATES),
    series: p.get("series") || null,
    author: p.get("author") || null,
    sort: (SORTS as readonly string[]).includes(sort ?? "") ? (sort as SortKey) : DEFAULT_QUERY.sort,
    focus: p.get("focus") || null,
  };
}

export const isLibrarySearch = (search: string) => new URLSearchParams(search).get("view") === "library";

/** The address's `?…` for a query: only what differs from the default, after `view=library`. */
export function toSearch(query: LibraryQuery): string {
  const p = new URLSearchParams({ view: "library" });
  if (query.q) p.set("q", query.q);
  if (query.world !== ALL_WORLDS) p.set("world", query.world);
  if (query.reading.length) p.set("reading", query.reading.join(","));
  if (query.processing.length) p.set("processing", query.processing.join(","));
  if (query.series) p.set("series", query.series);
  if (query.author) p.set("author", query.author);
  if (query.sort !== DEFAULT_QUERY.sort) p.set("sort", query.sort);
  if (query.focus) p.set("focus", query.focus);
  return `?${p.toString()}`;
}

/** How many filters are on (the sort, the focus and the search box do not count: the search has its own field). */
export function activeFilters(q: LibraryQuery): number {
  return (q.world !== ALL_WORLDS ? 1 : 0) + q.reading.length + q.processing.length + (q.series ? 1 : 0) + (q.author ? 1 : 0);
}
export const isFiltered = (q: LibraryQuery) => activeFilters(q) > 0 || q.q.trim() !== "";
/** The query with every filter and the search cleared; the sort stays. */
export const clearFilters = (q: LibraryQuery): LibraryQuery => ({ ...DEFAULT_QUERY, sort: q.sort });

const squash = (s: string) => s.toLowerCase().normalize("NFKD").replace(/\p{M}+/gu, "").replace(/[^\p{L}\p{N}]+/gu, " ").trim();

/** Every word typed must be found in the title, author or series. */
function matches(e: LibraryEntry, words: string[]): boolean {
  if (!words.length) return true;
  const hay = squash([e.book.title, e.book.author, e.book.series].filter(Boolean).join(" "));
  return words.every((w) => hay.includes(w));
}

export function filterEntries(entries: LibraryEntry[], q: LibraryQuery): LibraryEntry[] {
  const words = squash(q.q).split(" ").filter(Boolean);
  return entries.filter((e) =>
    matches(e, words)
    && (q.world === ALL_WORLDS || (q.world === NO_WORLD ? e.worldId === null : String(e.worldId) === q.world))
    && (!q.reading.length || (e.reading !== null && q.reading.includes(e.reading.state)))
    && (!q.processing.length || q.processing.includes(e.processing))
    && (!q.series || e.book.series === q.series)
    && (!q.author || e.book.author === q.author));
}

const collator = new Intl.Collator("en", { numeric: true, sensitivity: "base" });
const sortKey = (title: string) => title.replace(/^(the|a|an)\s+/i, "");
const byTitle = (a: LibraryEntry, b: LibraryEntry) => collator.compare(sortKey(a.book.title), sortKey(b.book.title));
// Missing values go last, whichever way the rest runs.
const present = <T>(a: T | null | undefined, b: T | null | undefined, cmp: (x: T, y: T) => number): number =>
  a == null ? (b == null ? 0 : 1) : b == null ? -1 : cmp(a, b);
const newest = (a: number | null, b: number | null) => present(a, b, (x, y) => y - x);

const COMPARE: Record<SortKey, (a: LibraryEntry, b: LibraryEntry) => number> = {
  recent: (a, b) => newest(a.lastRead, b.lastRead) || newest(a.added, b.added),
  added: (a, b) => newest(a.added, b.added),
  title: byTitle,
  author: (a, b) => present(a.book.author, b.book.author, (x, y) => collator.compare(x, y)) || COMPARE.series(a, b),
  series: (a, b) => present(a.book.series, b.book.series, (x, y) => collator.compare(x, y))
    || present(a.book.series_index, b.book.series_index, (x, y) => x - y),
};

/** A new array in the order asked for; ties fall back to the title, so the order never jumps. */
export function sortEntries(entries: LibraryEntry[], sort: SortKey): LibraryEntry[] {
  return [...entries].sort((a, b) => COMPARE[sort](a, b) || byTitle(a, b));
}

export interface Facets { series: string[]; authors: string[] }

/** The series and authors the library has, each once, sorted. */
export function facets(entries: LibraryEntry[]): Facets {
  const uniq = (xs: (string | null)[]) => [...new Set(xs.filter((x): x is string => !!x))].sort(collator.compare);
  return { series: uniq(entries.map((e) => e.book.series)), authors: uniq(entries.map((e) => e.book.author)) };
}

/** How many books each world holds (by id; NO_WORLD for books in none). */
export function worldCounts(entries: LibraryEntry[]): Map<string, number> {
  const counts = new Map<string, number>();
  for (const e of entries) {
    const key = e.worldId === null ? NO_WORLD : String(e.worldId);
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  return counts;
}

import { activeFilters, clearFilters, DEFAULT_QUERY, facets, filterEntries, isFiltered, isLibrarySearch, parseQuery, sortEntries, toSearch, worldCounts, NO_WORLD,
  type LibraryQuery } from "./libraryFilters";
import type { LibraryEntry } from "./libraryModel";

const entry = (id: string, o: Partial<LibraryEntry> & { title?: string; author?: string | null; series?: string | null; index?: number | null } = {}): LibraryEntry => ({
  book: { id, title: o.title ?? `Book ${id}`, author: o.author ?? null, status: "graphed", world: null, series: o.series ?? null, series_index: o.index ?? null, job: null },
  worldId: o.worldId ?? null, reading: o.reading ?? { state: "not_started", chapter: 0, chapters: 0 }, processing: o.processing ?? "ready", lastRead: o.lastRead ?? null, added: o.added ?? null,
});
const q = (o: Partial<LibraryQuery> = {}): LibraryQuery => ({ ...DEFAULT_QUERY, ...o });
const ids = (es: LibraryEntry[]) => es.map((e) => e.book.id);

const shelf = [
  entry("dune", { title: "Dune", author: "Frank Herbert", worldId: 1, reading: { state: "reading", chapter: 3, chapters: 10 }, processing: "ready", lastRead: 300, added: 10 }),
  entry("messiah", { title: "Dune Messiah", author: "Frank Herbert", series: "Dune", index: 2, worldId: 1, reading: { state: "not_started", chapter: 0, chapters: 9 }, processing: "processing", added: 30 }),
  entry("emma", { title: "The Emma", author: "Jane Austen", worldId: 2, reading: { state: "finished", chapter: 0, chapters: 55 }, processing: "attention", lastRead: 100, added: 20 }),
  entry("loose", { title: "Älphabet", processing: "not_processed" }),
];

describe("filters", () => {
  test("search needs every word, ignores case, accents and punctuation, and looks at title, author and series", () => {
    expect(ids(filterEntries(shelf, q({ q: "herbert" })))).toEqual(["dune", "messiah"]);
    expect(ids(filterEntries(shelf, q({ q: "DUNE messiah" })))).toEqual(["messiah"]);
    expect(ids(filterEntries(shelf, q({ q: "alphabet" })))).toEqual(["loose"]);
    expect(ids(filterEntries(shelf, q({ q: "  " })))).toHaveLength(4);
    expect(ids(filterEntries(shelf, q({ q: "dune dune" })))).toEqual(["dune", "messiah"]);
    expect(ids(filterEntries(shelf, q({ q: "nothing here" })))).toEqual([]);
  });
  test("world: one world, or the books in no world", () => {
    expect(ids(filterEntries(shelf, q({ world: "1" })))).toEqual(["dune", "messiah"]);
    expect(ids(filterEntries(shelf, q({ world: "2" })))).toEqual(["emma"]);
    expect(ids(filterEntries(shelf, q({ world: NO_WORLD })))).toEqual(["loose"]);
  });
  test("reading state: any of those chosen; a book with no progress matches none of them", () => {
    expect(ids(filterEntries(shelf, q({ reading: ["reading"] })))).toEqual(["dune"]);
    expect(ids(filterEntries(shelf, q({ reading: ["reading", "finished"] })))).toEqual(["dune", "emma"]);
  });
  test("processing: any of those chosen", () => {
    expect(ids(filterEntries(shelf, q({ processing: ["attention", "not_processed"] })))).toEqual(["emma", "loose"]);
    expect(ids(filterEntries(shelf, q({ processing: ["ready"] })))).toEqual(["dune"]);
  });
  test("series and author are exact, and filters combine", () => {
    expect(ids(filterEntries(shelf, q({ series: "Dune" })))).toEqual(["messiah"]);
    expect(ids(filterEntries(shelf, q({ author: "Frank Herbert", processing: ["ready"] })))).toEqual(["dune"]);
    expect(ids(filterEntries(shelf, q({ author: "Jane Austen", world: "1" })))).toEqual([]);
  });
  test("facets list each series and author once, sorted; world counts include the books in none", () => {
    expect(facets(shelf)).toEqual({ series: ["Dune"], authors: ["Frank Herbert", "Jane Austen"] });
    expect([...worldCounts(shelf)]).toEqual([["1", 2], ["2", 1], [NO_WORLD, 1]]);
  });
});

describe("sort", () => {
  test("recently read: the latest first, books never read after, then by when they were added", () => {
    expect(ids(sortEntries(shelf, "recent"))).toEqual(["dune", "emma", "messiah", "loose"]);
  });
  test("recently added: newest first, unknown last", () => {
    expect(ids(sortEntries(shelf, "added"))).toEqual(["messiah", "emma", "dune", "loose"]);
  });
  test("title ignores a leading article and compares numbers as numbers", () => {
    expect(ids(sortEntries(shelf, "title"))).toEqual(["loose", "dune", "messiah", "emma"]);
    const nums = [entry("10", { title: "Volume 10" }), entry("2", { title: "Volume 2" })];
    expect(ids(sortEntries(nums, "title"))).toEqual(["2", "10"]);
  });
  test("author: A to Z, books with no author last; one author's books by series (those in one first), then title", () => {
    expect(ids(sortEntries(shelf, "author"))).toEqual(["messiah", "dune", "emma", "loose"]);
  });
  test("series order: by series, then its number; books outside a series after", () => {
    const books = [entry("b3", { series: "B", index: 3 }), entry("b1", { series: "B", index: 1 }), entry("a2", { series: "A", index: 2 }), entry("solo", {}), entry("b", { series: "B" })];
    expect(ids(sortEntries(books, "series"))).toEqual(["a2", "b1", "b3", "b", "solo"]);
  });
  test("it returns a new array and never reorders the input", () => {
    const input = [...shelf];
    const out = sortEntries(input, "title");
    expect(out).not.toBe(input);
    expect(input).toEqual(shelf);
  });
});

describe("the address", () => {
  test("the default query is a bare ?view=library", () => {
    expect(toSearch(DEFAULT_QUERY)).toBe("?view=library");
    expect(isLibrarySearch("?view=library")).toBe(true);
    expect(isLibrarySearch("")).toBe(false);
    expect(isLibrarySearch("?view=other")).toBe(false);
  });
  test("a query survives the round trip through the address", () => {
    const query = q({ q: "dune & co", world: "2", reading: ["reading", "finished"], processing: ["attention"], series: "The Series", author: "A. N. Other", sort: "title", focus: "abc" });
    expect(parseQuery(toSearch(query))).toEqual(query);
  });
  test("only what differs from the default is written", () => {
    expect(toSearch(q({ sort: "recent", world: "all" }))).toBe("?view=library");
    expect(toSearch(q({ world: "3" }))).toBe("?view=library&world=3");
  });
  test("an address with unknown values falls back to the defaults", () => {
    expect(parseQuery("?view=library&sort=bogus&reading=reading,bogus&processing=nope&world=")).toEqual(q({ reading: ["reading"] }));
  });
  test("counting and clearing the filters keeps the sort, drops the search and the focus", () => {
    const query = q({ q: "x", world: "1", reading: ["reading"], processing: ["ready", "attention"], series: "S", author: "A", sort: "added", focus: "f" });
    expect(activeFilters(query)).toBe(6);
    expect(isFiltered(query)).toBe(true);
    expect(clearFilters(query)).toEqual(q({ sort: "added" }));
    expect(isFiltered(q({ sort: "title" }))).toBe(false);
    expect(isFiltered(q({ q: "x" }))).toBe(true);
    expect(activeFilters(q({ q: "x" }))).toBe(0);
  });
});

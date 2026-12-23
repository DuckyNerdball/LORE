import { scopeChip, scopeGroups } from "./scope";
import type { Book, PositionBook, ReadingPositionData, World } from "./types";

const book = (id: string, title: string): Book => ({ id, title, author: null, status: "graphed", chunk_count: 1, entity_count: 1 });
const BOOKS = [book("m", "Monte Cristo"), book("e", "The Eye of the World"), book("g", "The Great Hunt"), book("s", "A Study in Scarlet")];
const WORLDS: World[] = [
  { id: 1, name: "Monte Cristo", books: [{ id: "m", title: "Monte Cristo", series: null, series_index: null }] },
  { id: 2, name: "Wheel of Time", books: [{ id: "e", title: "The Eye of the World", series: "WoT", series_index: 1 }, { id: "g", title: "The Great Hunt", series: "WoT", series_index: 2 }] },
  { id: 3, name: "Holmes", books: [{ id: "s", title: "A Study in Scarlet", series: null, series_index: null }] },
];
const pb = (id: string, title: string, state: PositionBook["state"], chapter = 0): PositionBook =>
  ({ id, title, series: null, series_index: null, chapters: 50, sections: Array.from({ length: 50 }, (_, i) => ({ seq: i + 2, number: i + 1, heading: i === 11 ? "The Chase" : null })),
    order: "unknown", state, progress_chapter: chapter });
const list = (world: World, books: PositionBook[]): ReadingPositionData =>
  ({ world: { id: world.id, name: world.name }, enabled: false, book_id: null, chapter: 0, read_books: [], filled: [], books });
const chip = (world: string, lists: ReadingPositionData[], extra = {}) => scopeChip({ world, worlds: WORLDS, books: BOOKS, hidden: new Set(), lists, ...extra });

test("a world lists only its own books; All worlds groups every book by world", () => {
  expect(scopeGroups(BOOKS, WORLDS, "1").map((g) => g.books.map((b) => b.title))).toEqual([["Monte Cristo"]]);
  expect(scopeGroups(BOOKS, WORLDS, "2").flatMap((g) => g.books.map((b) => b.id))).toEqual(["e", "g"]);
  expect(scopeGroups(BOOKS, WORLDS, "all").map((g) => [g.world?.name, g.books.length])).toEqual([["Monte Cristo", 1], ["Wheel of Time", 2], ["Holmes", 1]]);
});

test("books in no world come last under All worlds and never into a world", () => {
  const loose = [...BOOKS, book("x", "Loose")];
  expect(scopeGroups(loose, WORLDS, "all").at(-1)).toMatchObject({ world: null, books: [{ id: "x" }] });
  expect(scopeGroups(loose, WORLDS, "1").flatMap((g) => g.books.map((b) => b.id))).toEqual(["m"]);
});

test("one world with one book, nothing limited: the limit is plainly off", () => {
  const c = chip("1", [list(WORLDS[0], [pb("m", "Monte Cristo", "finished")])]);
  expect(c).toEqual({ full: "Monte Cristo \u00b7 1 book \u00b7 Spoiler limit off", mid: "1 book \u00b7 No limit", short: "No limit", limited: false });
});

test("one book being read: the chapter and its name", () => {
  const c = chip("1", [list(WORLDS[0], [pb("m", "Monte Cristo", "reading", 13)])]);
  expect(c.full).toBe("Monte Cristo \u00b7 1 book \u00b7 Ch. 12 \u00b7 The Chase");
  expect(c.short).toBe("Ch. 12");
  expect(c.limited).toBe(true);
});

test("a series world mid-book 2 names the book too", () => {
  const c = chip("2", [list(WORLDS[1], [pb("e", "The Eye of the World", "finished"), pb("g", "The Great Hunt", "reading", 13)])]);
  expect(c.full).toBe("Wheel of Time \u00b7 2 books \u00b7 Ch. 12 \u00b7 The Chase \u00b7 The Great Hunt");
  expect(c.mid).toBe("2 books \u00b7 Ch. 12");
});

test("books switched off show as N of M", () => {
  const c = chip("2", [], { hidden: new Set(["g"]) });
  expect(c.full).toContain("1 of 2 books");
});

test("All worlds: how many worlds are limited, not one chapter", () => {
  const lists = [list(WORLDS[0], [pb("m", "Monte Cristo", "reading", 5)]), list(WORLDS[1], [pb("e", "E", "finished"), pb("g", "G", "not_started")]), list(WORLDS[2], [pb("s", "S", "finished")])];
  const c = chip("all", lists);
  expect(c.full).toBe("All worlds \u00b7 4 books \u00b7 limits on in 2 worlds");
  expect(c.short).toBe("limits on");
  expect(chip("all", [list(WORLDS[2], [pb("s", "S", "finished")])]).full).toBe("All worlds \u00b7 4 books \u00b7 Spoiler limit off");
});

test("in the reader the chip follows the book being read", () => {
  const read = pb("g", "The Great Hunt", "reading", 13);
  expect(chip("2", [list(WORLDS[1], [pb("e", "E", "finished"), read])], { focused: read }).full).toContain("Ch. 12 \u00b7 The Chase \u00b7 The Great Hunt");
});

test("books that are not set up are counted as such, not as no books", () => {
  const books = [{ ...book("m", "Monte Cristo"), status: "chunked" }];
  expect(chip("1", [], { books }).full).toContain("Nothing set up yet");
  expect(chip("1", [], { books: [] }).full).toContain("No books");
});

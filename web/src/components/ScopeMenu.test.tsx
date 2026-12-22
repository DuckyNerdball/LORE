import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ScopeMenu } from "./ScopeMenu";
import type { Book, World } from "../types";

const readingPosition = vi.fn((_w: string): Promise<object> => Promise.resolve({ error: { code: "x", message: "x" } }));
vi.mock("../api", () => ({
  api: { readingPosition: (w: string) => readingPosition(w), setReadingPosition: vi.fn() },
  isError: (x: unknown) => typeof x === "object" && x !== null && "error" in x,
}));

const book = (id: string, title: string): Book => ({ id, title, author: null, status: "graphed", chunk_count: 1, entity_count: 3 });
const books = [book("m", "Monte Cristo"), book("s", "A Study in Scarlet"), book("w", "The Eye of the World")];
const worlds: World[] = [
  { id: 1, name: "Monte Cristo", books: [{ id: "m", title: "Monte Cristo", series: null, series_index: null }] },
  { id: 2, name: "Holmes", books: [{ id: "s", title: "A Study in Scarlet", series: null, series_index: null }] },
  { id: 3, name: "Wheel of Time", books: [{ id: "w", title: "The Eye of the World", series: null, series_index: null }] },
];
const menu = async (world: string, hidden = new Set<string>(), onBooksChange = vi.fn()) => {
  render(<ScopeMenu books={books} hiddenBooks={hidden} onBooksChange={onBooksChange} worlds={worlds} world={world} onWorldChange={() => {}} />);
  await userEvent.click(screen.getByRole("button", { name: /World, books and spoiler limit/ }));
  return screen.getByRole("dialog");
};

test("a world's popover lists only that world's books", async () => {
  const dialog = await menu("1");
  expect(within(dialog).getAllByRole("checkbox").map((c) => c.closest("label")?.textContent)).toEqual([expect.stringContaining("Monte Cristo")]);
  expect(within(dialog).queryByText(/Scarlet|Eye of the World/)).toBeNull();
});

test("All worlds lists every book, grouped under its world, and a box switches a book off", async () => {
  const onBooksChange = vi.fn();
  const dialog = await menu("all", new Set(), onBooksChange);
  expect(within(dialog).getAllByRole("checkbox")).toHaveLength(3);
  expect(within(dialog).getAllByRole("heading", { level: 4 }).map((h) => h.textContent).slice(0, 4)).toEqual(["World", "Books shown", "Monte Cristo", "Holmes"]);
  await userEvent.click(within(dialog).getByRole("checkbox", { name: /Scarlet/ }));
  expect(onBooksChange).toHaveBeenCalledWith(new Set(["s"]));
});

test("the chip says which world, how many books and the limit; a hidden book shows as N of M", async () => {
  render(<ScopeMenu books={books} hiddenBooks={new Set(["s"])} onBooksChange={() => {}} worlds={worlds} world="all" onWorldChange={() => {}} />);
  expect(screen.getByRole("button", { name: /All worlds \u00b7 2 of 3 books/ })).toBeInTheDocument();
});

test("a world with nothing started still counts and lists its book, labelled; its box stays the reader's own choice", async () => {
  readingPosition.mockResolvedValue({ world: { id: 3, name: "Wheel of Time" }, books: [{ id: "w", title: "The Eye of the World", series: null, series_index: null,
    chapters: 2, order: "unknown", state: "not_started", progress_chapter: 0 }] });
  const shelf = books.map((b) => ({ ...b, not_started: b.id === "w" }));
  render(<ScopeMenu books={shelf} hiddenBooks={new Set()} onBooksChange={() => {}} worlds={worlds} world="3" onWorldChange={() => {}} />);
  await userEvent.click(await screen.findByRole("button", { name: /Wheel of Time \u00b7 1 book \u00b7 Not started$/ }));
  const dialog = screen.getByRole("dialog");
  expect(within(dialog).getByRole("checkbox", { name: /Eye of the World.*Not started: not used in answers yet/ })).toBeChecked();
  expect(within(dialog).queryByText("No books")).toBeNull();
});

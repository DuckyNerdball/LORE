import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Reader } from "./Reader";
import { ModeSwitch } from "./ModeSwitch";
import { OpenInReader, ReaderLinkContext } from "../readerLink";
import { loadPlace, loadText, TEXT_KEY } from "../readerStore";

const chapters = vi.fn();
const chapter = vi.fn();
const position = vi.fn();
const setPosition = vi.fn();
vi.mock("../api", () => ({
  api: { chapters: (b: string) => chapters(b), chapter: (b: string, s: number) => chapter(b, s),
    readingPosition: (w: string) => position(w), setReadingPosition: (w: string, body: object) => setPosition(w, body) },
  isError: (x: unknown) => Boolean(x && typeof x === "object" && "error" in (x as object)),
}));

const books = [{ id: "b1", title: "Scarlet", author: null, status: "graphed", chunk_count: 4, entity_count: 1 }];
const worlds = [{ id: 1, name: "Holmes", books: [{ id: "b1", title: "Scarlet", series: null, series_index: null }] }];
const toc = { book_id: "b1", book_title: "Scarlet", chapters: [{ seq: 1, number: 1, heading: "Mr. Sherlock Holmes" }, { seq: 2, number: 2, heading: null }] };
const text = (seq: number) => ({ book_id: "b1", book_title: "Scarlet", seq, number: seq, heading: seq === 1 ? "Mr. Sherlock Holmes" : null,
  prev: seq === 2 ? 1 : null, next: seq === 1 ? 2 : null,
  blocks: [{ chunk_id: `b1:${seq}:0`, text: `First block of ${seq}.`, scene_break: false }, { chunk_id: `b1:${seq}:1`, text: "The game is afoot.", scene_break: true }] });

beforeEach(() => {
  localStorage.clear();
  chapters.mockReset().mockResolvedValue(toc);
  chapter.mockReset().mockImplementation((_b: string, s: number) => Promise.resolve(text(s)));
  position.mockReset().mockResolvedValue({ books: [{ id: "b1", state: "reading", progress_chapter: 1 }] });
  setPosition.mockReset().mockResolvedValue({ books: [] });
  Element.prototype.scrollIntoView = vi.fn();
});

const open = (props: Partial<React.ComponentProps<typeof Reader>> = {}) =>
  render(<Reader books={books} worlds={worlds} target={null} onAsk={vi.fn()} onWhat={vi.fn()} {...props} />);

describe("ModeSwitch", () => {
  it("shows the mode, changes it on click and with the arrow keys", async () => {
    const onChange = vi.fn();
    render(<ModeSwitch mode="explore" onChange={onChange} />);
    expect(screen.getByRole("radio", { name: "Explore" })).toBeChecked();
    await userEvent.click(screen.getByRole("radio", { name: "Read" }));
    expect(onChange).toHaveBeenLastCalledWith("read");
    fireEvent.keyDown(screen.getByRole("radiogroup"), { key: "ArrowRight" });
    expect(onChange).toHaveBeenCalledTimes(2);
  });
});

describe("Reader", () => {
  it("lists the contents, opens the first chapter, and moves between chapters remembering the place", async () => {
    open();
    expect(await screen.findByText("First block of 1.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /Chapter 1 · Mr. Sherlock Holmes/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous chapter" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Next chapter" }));
    expect(await screen.findByText("First block of 2.")).toBeInTheDocument();
    await waitFor(() => expect(loadPlace("b1")?.seq).toBe(2));
    await userEvent.click(screen.getByRole("button", { name: "Contents" }));
    await userEvent.click(within1("1 · Mr. Sherlock Holmes"));
    expect(await screen.findByText("First block of 1.")).toBeInTheDocument();
  });

  it("returns to the remembered chapter", async () => {
    localStorage.setItem("lore.reader.places", JSON.stringify({ b1: { seq: 2, scroll: 0 } }));
    localStorage.setItem("lore.reader.book", "b1");
    open();
    expect(await screen.findByText("First block of 2.")).toBeInTheDocument();
  });

  it("stores the text settings", async () => {
    open();
    await screen.findByText("First block of 1.");
    await userEvent.click(screen.getByRole("button", { name: "Text settings" }));
    await userEvent.click(screen.getByRole("radio", { name: "Sans" }));
    await userEvent.click(screen.getByRole("radio", { name: "Wide" }));
    expect(loadText()).toMatchObject({ family: "sans", width: "wide" });
    expect(localStorage.getItem(TEXT_KEY)).toContain("sans");
  });

  it("says when a chapter cannot be opened, and tries again", async () => {
    chapter.mockResolvedValueOnce({ error: { code: "not_found", message: "" } });
    open();
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("First block of 1.")).toBeInTheDocument();
  });

  it("offers to move the spoiler limit when reading past it, and never moves it by itself", async () => {
    open({ target: { bookId: "b1", seq: 2, nonce: 1 } });
    expect(await screen.findByText(/You’re reading chapter 2/)).toBeInTheDocument();
    expect(setPosition).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Move it here" }));
    expect(setPosition).toHaveBeenCalledWith("1", { change: { book_id: "b1", state: "reading", chapter: 2 } });
  });

  it("does not prompt inside the saved position", async () => {
    open();
    await screen.findByText("First block of 1.");
    expect(screen.queryByText(/move your spoiler limit/)).toBeNull();
  });

  it("citation: opens the cited chapter, scrolls to the passage and flashes it", async () => {
    open({ target: { bookId: "b1", seq: 2, chunkId: "b1:2:1", nonce: 7 } });
    const para = await screen.findByText("The game is afoot.");
    const block = para.closest("[data-chunk-id]") as HTMLElement;
    await waitFor(() => expect(block).toHaveClass("flash"));
    expect(block.scrollIntoView).toBeDefined();
    expect(chapter).toHaveBeenCalledWith("b1", 2);
  });
});

function within1(name: string) {
  return screen.getAllByRole("button").find((b) => b.textContent === name)!;
}

describe("selection popover", () => {
  const select = (el: HTMLElement) => {
    act(() => { document.getSelection()!.selectAllChildren(el); document.dispatchEvent(new Event("selectionchange")); });
  };
  it("asks about a selected passage with its place", async () => {
    const onAsk = vi.fn(), onWhat = vi.fn();
    open({ onAsk, onWhat });
    select(await screen.findByText("The game is afoot."));
    await userEvent.click(await screen.findByRole("button", { name: "Ask about this" }));
    expect(onAsk).toHaveBeenCalledWith(expect.objectContaining({ quote: "The game is afoot.", bookId: "b1", chapter: 1, chunkId: "b1:1:1" }));
    select(screen.getByText("First block of 1."));
    await userEvent.click(await screen.findByRole("button", { name: "What is this?" }));
    expect(onWhat).toHaveBeenCalledWith(expect.objectContaining({ quote: "First block of 1.", chunkId: "b1:1:0" }));
    expect(screen.queryByRole("toolbar")).toBeNull();
  });
  it("shows nothing for no selection", async () => {
    open();
    await screen.findByText("First block of 1.");
    expect(screen.queryByRole("toolbar")).toBeNull();
  });
});

describe("OpenInReader (a citation)", () => {
  it("opens Read at the cited passage, and is absent outside the shell", async () => {
    const open = vi.fn();
    const { unmount } = render(<ReaderLinkContext.Provider value={open}><OpenInReader bookId="b1" seq={34} chunkId="b1:34:2" quote="q" /></ReaderLinkContext.Provider>);
    await userEvent.click(screen.getByRole("button", { name: "Open this passage in the book" }));
    expect(open).toHaveBeenCalledWith({ bookId: "b1", seq: 34, chunkId: "b1:34:2", quote: "q" });
    unmount();
    render(<OpenInReader bookId="b1" seq={1} />);
    expect(screen.queryByRole("button")).toBeNull();
  });
});

describe("Reader with the book's own paragraphs", () => {
  const withParas = (seq: number) => ({ ...text(seq), paragraphs: [{ text: "Para zero.", scene_break: false }, { text: "Para one.", scene_break: false }, { text: "Para two.", scene_break: true }],
    anchors: [{ chunk_id: `b1:${seq}:0`, paragraph: 0, offset: 0 }, { chunk_id: `b1:${seq}:1`, paragraph: 2, offset: 0 }] });
  it("draws paragraphs, and a citation flashes the paragraph its passage starts in", async () => {
    chapter.mockImplementation((_b: string, s: number) => Promise.resolve(withParas(s)));
    open({ target: { bookId: "b1", seq: 1, chunkId: "b1:1:1", nonce: 3 } });
    const p = await screen.findByText("Para two.");
    expect(screen.getByText("Para one.")).toBeInTheDocument();
    await waitFor(() => expect(p.closest("[data-p]")).toHaveClass("flash"));
    expect(p.closest("[data-p]")).toHaveAttribute("data-chunk-id", "b1:1:1");
    expect(screen.getByText("Para one.").closest("[data-p]")).toHaveAttribute("data-chunk-id", "b1:1:0");
  });
});

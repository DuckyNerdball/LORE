import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Reader, headingAt } from "./Reader";
import { OpenInReader, ReaderLinkContext } from "../readerLink";
import { DEFAULT_TEXT, loadPlace, loadText, PLACE_KEY, saveText, TEXT_KEY } from "../readerStore";

const chapters = vi.fn();
const chapter = vi.fn();
const position = vi.fn();
const setPosition = vi.fn();
vi.mock("../api", () => ({
  api: { syncedPlace: () => Promise.resolve({ linked: false }), pushPlace: () => Promise.resolve({ linked: false }), chapters: (b: string) => chapters(b), chapter: (b: string, s: number) => chapter(b, s),
    readingPosition: (w: string) => position(w), setReadingPosition: (w: string, body: object) => setPosition(w, body) },
  isError: (x: unknown) => Boolean(x && typeof x === "object" && "error" in (x as object)),
}));

const books = [{ id: "b1", title: "Scarlet", author: null, status: "graphed", chunk_count: 4, entity_count: 1 }];
const worlds = [{ id: 1, name: "Holmes", books: [{ id: "b1", title: "Scarlet", series: null, series_index: null }] }];
const toc = { book_id: "b1", book_title: "Scarlet", chapters: [{ seq: 1, number: 1, heading: "Mr. Sherlock Holmes" }, { seq: 2, number: 2, heading: "The Science" }], matter: [] };
const text = (seq: number) => ({ book_id: "b1", book_title: "Scarlet", seq, number: seq, heading: seq === 1 ? "Mr. Sherlock Holmes" : "The Science",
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

// The reader's controls are portaled into the app bar's slot.
const open = (props: Partial<React.ComponentProps<typeof Reader>> = {}) => {
  const slot = document.body.appendChild(document.createElement("div"));
  return render(<Reader books={books} worlds={worlds} target={null} onAsk={vi.fn()} onWhat={vi.fn()} barSlot={slot} {...props} />);
};

describe("Reader", () => {
  it("flows from one chapter into the next with inline chapter headings", async () => {
    open();
    expect(await screen.findByText("First block of 1.")).toBeInTheDocument();
    expect(await screen.findByText("First block of 2.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Mr. Sherlock Holmes" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "The Science" })).toBeInTheDocument();
    expect(screen.getByText("Chapter 2")).toBeInTheDocument();
    expect(chapter).toHaveBeenCalledWith("b1", 1);
    expect(chapter).toHaveBeenCalledWith("b1", 2);
  });

  it("starts in the story, keeps the front matter in its own group, and jumps from Contents", async () => {
    chapters.mockResolvedValue({ ...toc, chapters: [{ seq: 2, number: 1, heading: "One" }, { seq: 3, number: 2, heading: "Two" }],
      matter: [{ seq: 1, heading: "Copyright", matter: "front" }] });
    open();
    await screen.findByText("First block of 2.");
    expect(chapter.mock.calls[0]).toEqual(["b1", 2]);
    await userEvent.click(screen.getByRole("button", { name: "Contents" }));
    expect(screen.getByRole("heading", { name: "Front matter" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Copyright" }));
    expect(await screen.findByText("First block of 1.")).toBeInTheDocument();
  });

  it("skips a copyright page inside the first chapter", async () => {
    const withStart = { ...text(1), story_start: 2, paragraphs: [{ text: "All rights reserved.", scene_break: false }, { text: "A Tor Book", scene_break: false }, { text: "PROLOGUE", scene_break: false }],
      anchors: [{ chunk_id: "b1:1:0", paragraph: 0, offset: 0 }] };
    chapter.mockImplementation((_b: string, s: number) => Promise.resolve(s === 1 ? withStart : text(s)));
    const scroll = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect");
    open();
    await screen.findByText("PROLOGUE");
    expect(scroll).toHaveBeenCalled();
    scroll.mockRestore();
  });

  it("returns to the remembered chapter", async () => {
    localStorage.setItem("lore.reader.places", JSON.stringify({ b1: { seq: 2, scroll: 0.4 } }));
    localStorage.setItem("lore.reader.book", "b1");
    open();
    await screen.findByText("First block of 2.");
    expect(chapter.mock.calls[0]).toEqual(["b1", 2]);
  });

  it("remembers the chapter in view as the reader scrolls", async () => {
    open();
    await screen.findByText("First block of 2.");
    await waitFor(() => expect(loadPlace("b1")).not.toBeNull());
  });

  // A scroll schedules the save for a moment later; leaving before then must not lose it.
  const scrolled = async () => {
    const view = open();
    await screen.findByText("First block of 2.");
    await waitFor(() => expect(loadPlace("b1")).not.toBeNull());
    localStorage.removeItem(PLACE_KEY);
    fireEvent.scroll(document.querySelector(".reader-scroll")!);
    await act(() => new Promise((done) => requestAnimationFrame(() => done(null))));   // the scroll is handled a frame later
    expect(loadPlace("b1")).toBeNull();
    return view;
  };

  it("saves the place that is still waiting when the reader goes to another view", async () => {
    (await scrolled()).unmount();
    expect(loadPlace("b1")).not.toBeNull();
  });

  it("saves the place that is still waiting when the page is hidden", async () => {
    await scrolled();
    window.dispatchEvent(new Event("pagehide"));
    expect(loadPlace("b1")).not.toBeNull();
  });

  it("stores the text settings, including Scroll or Pages", async () => {
    open();
    await screen.findByText("First block of 1.");
    await userEvent.click(screen.getByRole("button", { name: "Text settings" }));
    await userEvent.click(screen.getByRole("radio", { name: "Sans" }));
    await userEvent.click(screen.getByRole("radio", { name: "Wide" }));
    await userEvent.click(screen.getByRole("radio", { name: "Pages" }));
    expect(loadText()).toMatchObject({ family: "sans", width: "wide", mode: "pages" });
    expect(localStorage.getItem(TEXT_KEY)).toContain("pages");
    expect(document.querySelector(".pages-clip")).not.toBeNull();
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
    position.mockResolvedValue({ books: [{ id: "b1", state: "reading", progress_chapter: 2 }] });
    open();
    await screen.findByText("First block of 2.");
    expect(screen.queryByText(/move your spoiler limit/)).toBeNull();
  });

  it("lists a book not started, opens it, and reading into it offers to mark it Reading there", async () => {
    const shelf = [...books, { ...books[0], id: "b2", title: "The Eye of the World", not_started: true }];
    const both = [{ ...worlds[0], books: [...worlds[0].books, { id: "b2", title: "The Eye of the World", series: null, series_index: null }] }];
    position.mockResolvedValue({ books: [{ id: "b2", state: "not_started", progress_chapter: 0 }] });
    open({ books: shelf, worlds: both, target: { bookId: "b2", nonce: 1 } });
    expect(await screen.findByRole("combobox", { name: "Book" })).toHaveValue("b2");
    expect(chapters).toHaveBeenCalledWith("b2");
    expect(await screen.findByText("First block of 1.")).toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "Move it here" }));
    expect(setPosition).toHaveBeenCalledWith("1", { change: { book_id: "b2", state: "reading", chapter: expect.any(Number) } });
  });

  it("citation: opens the cited chapter, scrolls to the passage and flashes it", async () => {
    open({ target: { bookId: "b1", seq: 2, chunkId: "b1:2:1", nonce: 7 } });
    const para = await screen.findByText("The game is afoot.", { selector: ".sent" });
    const block = para.closest("[data-chunk-id]") as HTMLElement;
    await waitFor(() => expect(document.querySelector('[data-chunk-id="b1:2:1"].flash')).not.toBeNull());
    expect(block).toBeTruthy();
  });

  it("draws the book's own paragraphs, and a citation flashes the paragraph its passage starts in", async () => {
    const withParas = (seq: number) => ({ ...text(seq), paragraphs: [{ text: "Para zero.", scene_break: false }, { text: "Para one.", scene_break: false }, { text: "Para two.", scene_break: true }],
      anchors: [{ chunk_id: `b1:${seq}:0`, paragraph: 0, offset: 0 }, { chunk_id: `b1:${seq}:1`, paragraph: 2, offset: 0 }] });
    chapter.mockImplementation((_b: string, s: number) => Promise.resolve(withParas(s)));
    open({ target: { bookId: "b1", seq: 1, chunkId: "b1:1:1", nonce: 3 } });
    const p = (await screen.findAllByText("Para two."))[0];
    await waitFor(() => expect(p.closest("[data-p]")).toHaveClass("flash"));
    expect(p.closest("[data-p]")).toHaveAttribute("data-chunk-id", "b1:1:1");
    expect(screen.getAllByText("Para one.")[0].closest("[data-p]")).toHaveAttribute("data-chunk-id", "b1:1:0");
  });
});

describe("Pages", () => {
  beforeEach(() => {
    localStorage.setItem(TEXT_KEY, JSON.stringify({ size: 18, family: "serif", width: "medium", mode: "pages" }));
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(1000);
    vi.spyOn(HTMLElement.prototype, "scrollWidth", "get").mockReturnValue(5000);
  });
  afterEach(() => vi.restoreAllMocks());
  const clip = () => document.querySelector(".pages-clip") as HTMLElement;

  it("turns pages with the arrow keys, Page keys and Space, and with a click on either edge", async () => {
    open();
    await screen.findByText("First block of 1.");
    clip().scrollLeft = 0;
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(clip().scrollLeft).toBe(1000);
    fireEvent.keyDown(window, { key: "PageDown" });
    expect(clip().scrollLeft).toBe(2000);
    fireEvent.keyDown(window, { key: " " });
    expect(clip().scrollLeft).toBe(3000);
    fireEvent.keyDown(window, { key: " ", shiftKey: true });
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(clip().scrollLeft).toBe(1000);
    await userEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(clip().scrollLeft).toBe(2000);
    await userEvent.click(screen.getByRole("button", { name: "Previous page" }));
    expect(clip().scrollLeft).toBe(1000);
  });

  // jsdom has no PointerEvent: the fields the touch handling reads are put on a plain event.
  const touch = (type: string, x: number, y = 100, t = 0) =>
    fireEvent(clip(), Object.defineProperties(new Event(type, { bubbles: true }), Object.fromEntries(
      Object.entries({ pointerType: "touch", isPrimary: true, pointerId: 1, clientX: x, clientY: y, timeStamp: t }).map(([k, value]) => [k, { value }]))));

  it("turns with a swipe, and tells the page and chapter", async () => {
    open();
    await screen.findByText("First block of 1.");
    clip().scrollLeft = 0;
    touch("pointerdown", 300, 100, 0); touch("pointermove", 200, 105, 40); touch("pointerup", 100, 110, 80);
    expect(clip().scrollLeft).toBe(1000);
    touch("pointerdown", 100, 100, 200); touch("pointermove", 200, 100, 240); touch("pointerup", 300, 100, 280);   // and back
    expect(clip().scrollLeft).toBe(0);
  });

  it("with the page curl on, a swipe curls the page under the finger, and past 30% the turn completes, else it uncurls", async () => {
    localStorage.setItem("lore.reader.text", JSON.stringify({ mode: "pages", turnAnim: true }));
    open();
    await screen.findByText("First block of 1.");
    clip().scrollLeft = 1000;
    touch("pointerdown", 300, 100, 0); touch("pointermove", 260, 100, 40); touch("pointermove", 150, 110, 80);
    const layers = () => [".curl-shadow", ".curl-front", ".curl-back"].map((q) => document.querySelector(`.page-curl ${q}`));
    expect(layers().every(Boolean)).toBe(true);
    expect((layers()[1] as HTMLElement).style.clipPath).toMatch(/^polygon/);
    expect(clip().scrollLeft).toBe(1000);                       // nothing is scrolled while the page curls
    touch("pointerup", 100, 110, 900);                          // 200 of 1000 px: not far enough, slow
    await waitFor(() => expect(document.querySelector(".page-curl")).toBeNull(), { timeout: 2000 });
    expect(clip().scrollLeft).toBe(1000);                       // uncurled: still the same page
    touch("pointerdown", 900, 100, 1000); touch("pointermove", 700, 100, 1040); touch("pointermove", 400, 100, 1100); touch("pointerup", 400, 100, 1500);
    await waitFor(() => expect(clip().scrollLeft).toBe(2000), { timeout: 2000 });   // 500 px: the turn completes
    expect(document.querySelector(".page-curl")).toBeNull();
    touch("pointerdown", 100, 100, 3000); touch("pointermove", 400, 100, 3040); touch("pointermove", 700, 100, 3100); touch("pointerup", 700, 100, 3500);
    await waitFor(() => expect(clip().scrollLeft).toBe(1000), { timeout: 2000 });   // and back
  });

  it("a tap on an edge plays the curl, then turns", async () => {
    localStorage.setItem("lore.reader.text", JSON.stringify({ mode: "pages", turnAnim: true }));
    open();
    await screen.findByText("First block of 1.");
    clip().scrollLeft = 1000;
    clip().closest(".pages-wrap")!.getBoundingClientRect = () => ({ left: 0, right: 300, width: 300, top: 0, bottom: 500, height: 500, x: 0, y: 0, toJSON: () => ({}) });
    touch("pointerdown", 280, 100, 0); touch("pointerup", 280, 100, 50);
    expect(document.querySelector(".page-curl")).not.toBeNull();
    await waitFor(() => expect(clip().scrollLeft).toBe(2000), { timeout: 2000 });
    expect(document.querySelector(".page-curl")).toBeNull();
  });

  it("the page-turn animation setting is offered on a touch screen only", async () => {
    const media = (touchy: boolean) => vi.stubGlobal("matchMedia", (q: string) => ({ matches: touchy && q.includes("coarse"), addEventListener() {}, removeEventListener() {} }));
    localStorage.setItem("lore.reader.text", JSON.stringify({ mode: "pages" }));
    media(false);
    const first = open();
    await screen.findByText("First block of 1.");
    await userEvent.click(screen.getByRole("button", { name: "Text settings" }));
    expect(screen.queryByRole("checkbox", { name: /Page-turn animation/ })).toBeNull();
    first.unmount();
    media(true);
    open();
    await screen.findByText("First block of 1.");
    await userEvent.click(screen.getByRole("button", { name: "Text settings" }));
    expect(screen.getByRole("checkbox", { name: /Page-turn animation/ })).toBeInTheDocument();
    vi.unstubAllGlobals();
  });

  it("a short, slow swipe turns nothing; a tap on the right or left third turns, a tap in the middle does not", async () => {
    open();
    await screen.findByText("First block of 1.");
    clip().scrollLeft = 0;
    touch("pointerdown", 300, 100, 0); touch("pointermove", 270, 100, 600); touch("pointerup", 270, 100, 1200);
    expect(clip().scrollLeft).toBe(0);
    const wrapLeft = clip().closest(".pages-wrap")!;
    wrapLeft.getBoundingClientRect = () => ({ left: 0, right: 300, width: 300, top: 0, bottom: 500, height: 500, x: 0, y: 0, toJSON: () => ({}) });
    touch("pointerdown", 280, 100, 2000); touch("pointerup", 280, 100, 2050);
    expect(clip().scrollLeft).toBe(1000);
    touch("pointerdown", 150, 100, 3000); touch("pointerup", 150, 100, 3050);
    expect(clip().scrollLeft).toBe(1000);
    touch("pointerdown", 20, 100, 4000); touch("pointerup", 20, 100, 4050);
    expect(clip().scrollLeft).toBe(0);
  });

  it("does not turn pages with keys typed into a field", async () => {
    open();
    await screen.findByText("First block of 1.");
    clip().scrollLeft = 0;
    fireEvent.keyDown(screen.getByRole("button", { name: "Contents" }), { key: "ArrowRight" });
    expect(clip().scrollLeft).toBe(0);
  });
});

describe("selecting and clicking", () => {
  const select = (el: HTMLElement) => {
    act(() => { document.getSelection()!.selectAllChildren(el); document.dispatchEvent(new Event("selectionchange")); });
  };
  it("asks about a selected passage with its place", async () => {
    const onAsk = vi.fn(), onWhat = vi.fn();
    open({ onAsk, onWhat });
    select(await screen.findByText("The game is afoot.", { selector: ".sent" }).then((e) => e.parentElement as HTMLElement));
    await userEvent.click(await screen.findByRole("button", { name: "Ask about this" }));
    expect(onAsk).toHaveBeenCalledWith(expect.objectContaining({ quote: "The game is afoot.", bookId: "b1", chunkId: "b1:1:1" }));
    select((await screen.findAllByText("First block of 1.", { selector: ".sent" }))[0].parentElement as HTMLElement);
    await userEvent.click(await screen.findByRole("button", { name: "What is this?" }));
    expect(onWhat).toHaveBeenCalledWith(expect.objectContaining({ quote: "First block of 1.", chunkId: "b1:1:0" }));
    expect(screen.queryByRole("toolbar")).toBeNull();
  });

  it("a single click on a sentence highlights it and shows the popover, without a drag", async () => {
    const onAsk = vi.fn();
    localStorage.clear();
    chapter.mockImplementation((_b: string, s: number) => Promise.resolve({ ...text(s), blocks: [{ chunk_id: `b1:${s}:0`, text: "He ran home. Then he sat down. Nobody came.", scene_break: false }] }));
    open({ onAsk });
    const sentence = (await screen.findAllByText("Then he sat down."))[0];
    await userEvent.click(sentence);
    expect(sentence).toHaveClass("sent-on");
    await userEvent.click(await screen.findByRole("button", { name: "Ask about this" }));
    expect(onAsk).toHaveBeenCalledWith(expect.objectContaining({ quote: "Then he sat down.", chunkId: "b1:1:0" }));
    await userEvent.click(sentence);
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("toolbar")).toBeNull();
    expect(sentence).not.toHaveClass("sent-on");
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

import { placePopover } from "./SelectionPopover";
import { bookLabel } from "../progress";

describe("placePopover", () => {
  const pick = (top: number, bottom: number) => ({ quote: "q", first: { left: 100, top, right: 200 }, last: { bottom } });
  it("sits below the passage, and above (with a line of space) only when there is no room below", () => {
    expect(placePopover(pick(300, 330), { width: 1000, height: 800 }).top).toBeGreaterThan(330);
    const above = placePopover(pick(700, 790), { width: 1000, height: 800 });
    expect(above.top + 40).toBeLessThan(700 - 20);
  });
});

test("the spoiler pill names the book being read", () => {
  const b = { id: "b1", title: "Scarlet", series: null, series_index: null, chapters: 3, order: "unknown" as const, state: "reading" as const, progress_chapter: 2, sections: [{ seq: 1, number: 1, heading: null }, { seq: 2, number: 2, heading: null }] };
  expect(bookLabel(b)).toContain("Scarlet");
  expect(bookLabel({ ...b, state: "finished" })).toContain("Finished");
});

describe("Pages: wheel, spread, front matter", () => {
  beforeEach(() => {
    localStorage.setItem(TEXT_KEY, JSON.stringify({ size: 18, family: "serif", width: "medium", mode: "pages" }));
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(1000);
    vi.spyOn(HTMLElement.prototype, "scrollWidth", "get").mockReturnValue(5000);
  });
  afterEach(() => vi.restoreAllMocks());
  const clip = () => document.querySelector(".pages-clip") as HTMLElement;

  it("one flick of the wheel turns one page, and trackpad momentum does not skip more", async () => {
    let now = 10_000;
    vi.spyOn(Date, "now").mockImplementation(() => now);
    open();
    await screen.findByText("First block of 1.");
    clip().scrollLeft = 0;
    const wrap = document.querySelector(".pages-wrap") as HTMLElement;
    fireEvent.wheel(wrap, { deltaY: 120 });
    expect(clip().scrollLeft).toBe(1000);
    for (const dt of [30, 60, 100, 140, 180, 220, 260]) { now += 40; fireEvent.wheel(wrap, { deltaY: 40 }); void dt; }
    expect(clip().scrollLeft).toBe(1000);          // momentum ignored
    now += 1000;
    fireEvent.wheel(wrap, { deltaY: -120 });
    expect(clip().scrollLeft).toBe(0);              // a new flick, the other way
  });

  // A pane `width` px wide: the resize observer reports it at once.
  const paneOf = (width: number) => {
    class Observer { constructor(private cb: () => void) {} observe() { this.cb(); } disconnect() {} }
    vi.stubGlobal("ResizeObserver", Observer);
    Object.defineProperty(HTMLElement.prototype, "clientWidth", { configurable: true, get: () => width });
  };
  afterEach(() => { vi.unstubAllGlobals(); delete (HTMLElement.prototype as { clientWidth?: number }).clientWidth; });

  it("the two-page spread is off by default and opt-in in Aa, where two columns fit", async () => {
    paneOf(1600);
    open();
    await screen.findByText("First block of 1.");
    await userEvent.click(screen.getByRole("button", { name: "Text settings" }));
    const box = screen.getByRole("checkbox", { name: "Two-page spread (wide screens)" });
    expect(box).not.toBeChecked();
    expect(loadText().spread).toBe(false);
    await userEvent.click(box);
    expect(loadText().spread).toBe(true);
  });

  it("on a narrow pane there is no spread option, and a saved one is not used", async () => {
    paneOf(700);
    saveText({ ...DEFAULT_TEXT, mode: "pages", spread: true });
    open();
    await screen.findByText("First block of 1.");
    await userEvent.click(screen.getByRole("button", { name: "Text settings" }));
    expect(screen.queryByRole("checkbox", { name: "Two-page spread (wide screens)" })).toBeNull();
    expect(document.querySelector(".reader-content")).toHaveStyle({ "--cols": "1" });
    expect(loadText().spread).toBe(true);  // remembered for the wide screen
  });

  it("a chapter that opens with a copyright page shows front matter, then its chapter heading where the story starts", async () => {
    chapter.mockImplementation((_b: string, s: number) => Promise.resolve({ ...text(s), story_start: 2, heading: "The Eye of the World",
      paragraphs: [{ text: "All rights reserved.", scene_break: false }, { text: "A Tor Book", scene_break: false }, { text: "PROLOGUE", scene_break: false }, { text: "The palace shook.", scene_break: false }],
      anchors: [{ chunk_id: `b1:${s}:0`, paragraph: 0, offset: 0 }] }));
    open();
    expect(await screen.findAllByText("Front matter")).not.toHaveLength(0);
    const h = (await screen.findAllByRole("heading", { name: "PROLOGUE" }))[0];
    expect(h.closest(".chapter-head")).toHaveClass("story-first");
    expect(screen.queryByRole("heading", { name: "The Eye of the World" })).toBeNull();
  });

  it("a saved place on front matter moves to the story start", async () => {
    chapters.mockResolvedValue({ ...toc, chapters: [{ seq: 2, number: 1, heading: "One" }], matter: [{ seq: 1, heading: "Copyright", matter: "front" }] });
    localStorage.setItem("lore.reader.places", JSON.stringify({ b1: { seq: 1, scroll: 0.5 } }));
    localStorage.setItem("lore.reader.book", "b1");
    open();
    await screen.findByText("First block of 2.");
    expect(chapter.mock.calls[0]).toEqual(["b1", 2]);
  });
});

describe("headingAt", () => {
  const p = (...t: string[]) => t.map((text) => ({ text }));
  it("merges a bare chapter label with the title line below it, and drops that line from the body", () => {
    expect(headingAt(p("x", "CHAPTER 1", "Marseilles\u2014The Arrival", "On the 24th"), 1, "Fallback")).toEqual({ title: "Marseilles\u2014The Arrival", skip: 1 });
    expect(headingAt(p("CHAPTER I.", "A Scandal in Bohemia"), 0, null)).toEqual({ title: "A Scandal in Bohemia", skip: 1 });
  });
  it("keeps a title line as the heading, and never repeats the label as the title", () => {
    expect(headingAt(p("PROLOGUE", "Dragonmount"), 0, null)).toEqual({ title: "PROLOGUE", skip: 0 });
    expect(headingAt(p("Chapter 3"), 0, "The Real Title")).toEqual({ title: "The Real Title", skip: 0 });
  });
});

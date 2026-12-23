import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "./App";

vi.mock("./components/GraphCanvas", () => ({ GraphCanvas: () => <div data-testid="graph" /> }));
const asks: { question: string; context?: unknown }[] = [];
const book = { id: "b1", title: "Scarlet", author: null, status: "graphed", chunk_count: 2, entity_count: 1 };
vi.mock("./chatsApi", async (importOriginal) => ({ ...(await importOriginal<typeof import("./chatsApi")>()),
  chatsApi: { list: () => Promise.resolve({ error: { code: "unreachable", message: "" } }), get: vi.fn(), create: vi.fn(), rename: vi.fn(),
    remove: () => Promise.resolve({ deleted: true }) } }));
vi.mock("./api", () => ({
  authApi: { me: () => Promise.resolve({ error: { code: "x", message: "" } }) },
  keyApi: {}, onKeyProblem: () => () => {}, reportKeyProblem: () => {},
  api: {
    readingPosition: () => Promise.resolve({ books: [] }), settings: () => Promise.resolve({ show_internals: true }),
    library: () => Promise.resolve({ books: [book], note: null }), worlds: () => Promise.resolve([]),
    quota: () => Promise.resolve({ provider: "gemini", models: [], resets_at: "2026-10-08T07:00:00Z" }),
    mcp: () => Promise.resolve({ error: { code: "x", message: "x" } }), entities: () => Promise.resolve({ entities: [] }),
    overview: () => Promise.resolve({ nodes: [], edges: [], truncated: false, depth: 0 }),
    books: () => Promise.resolve({ books: [], gemini: { used_today: 0, limit: 1, answer_reserve: 0 } }),
    syncedPlace: () => Promise.resolve({ linked: false }),
    chapters: () => Promise.resolve({ book_id: "b1", book_title: "Scarlet", chapters: [{ seq: 1, number: 1, heading: null }], matter: [] }),
    chapter: () => Promise.resolve({ book_id: "b1", book_title: "Scarlet", seq: 1, number: 1, heading: null, prev: null, next: null,
      blocks: [{ chunk_id: "b1:1:0", text: "The game is afoot.", scene_break: false }] }),
  },
  isError: (x: unknown) => typeof x === "object" && x !== null && "error" in x,
  streamAsk: async function* (question: string, _s: AbortSignal, _w?: string, _d?: string, _c?: string, _sp?: boolean, context?: unknown) {
    asks.push({ question, context });
    yield { type: "error", t: 0, error: { code: "interrupted", message: "" } };
  },
}));
// A wide screen unless a test says otherwise (`phone`); every other query (dark mode) matches.
let phone = false;
Object.defineProperty(window, "matchMedia", { value: (q: string) => ({ matches: q.includes("max-width") ? phone : true, addEventListener() {}, removeEventListener() {} }) });
beforeEach(() => { phone = false; localStorage.clear(); localStorage.setItem("lore.mode", "explore"); asks.length = 0; Element.prototype.scrollIntoView = vi.fn(); });

const panes = () => document.querySelector(".panes") as HTMLElement;
const select = (el: HTMLElement) => act(() => { document.getSelection()!.selectAllChildren(el); document.dispatchEvent(new Event("selectionchange")); });

test("the mode switch swaps the graph view for the reader and is remembered", async () => {
  const { unmount } = render(<App />);
  expect(panes()).not.toHaveClass("read");
  await userEvent.click(screen.getByRole("button", { name: "Menu" }));
  await userEvent.click(screen.getByRole("button", { name: "Read" }));
  expect(panes()).toHaveClass("read");
  expect(await screen.findByText("The game is afoot.")).toBeInTheDocument();
  expect(localStorage.getItem("lore.mode")).toBe("read");
  unmount();
  render(<App />);
  expect(await screen.findByText("The game is afoot.")).toBeInTheDocument();
});

test("the chat collapses with the button or Ctrl+\\, and stays that way", async () => {
  const { unmount } = render(<App />);
  expect(panes()).not.toHaveClass("chat-closed");
  await userEvent.click(screen.getAllByRole("button", { name: "Chat" })[0]);
  expect(panes()).toHaveClass("chat-closed");
  await userEvent.keyboard("{Control>}\\{/Control}");
  expect(panes()).not.toHaveClass("chat-closed");
  await userEvent.keyboard("{Control>}\\{/Control}");
  expect(localStorage.getItem("lore.chatOpen")).toBe("0");
  unmount();
  render(<App />);
  expect(panes()).toHaveClass("chat-closed");
});

test("in Read the chat starts collapsed, a floating button brings it back, and Esc puts it away", async () => {
  localStorage.setItem("lore.mode", "read");
  render(<App />);
  await screen.findByText("The game is afoot.");
  expect(panes()).toHaveClass("chat-closed");
  await userEvent.click(screen.getByRole("button", { name: "Ask about the book" }));
  expect(panes()).not.toHaveClass("chat-closed");
  expect(screen.queryByRole("button", { name: "Ask about the book" })).toBeNull();
  await userEvent.keyboard("{Escape}");
  expect(panes()).toHaveClass("chat-closed");
  // Explore keeps its own choice
  await userEvent.click(screen.getByRole("button", { name: "Menu" }));   // in Read the navigation is a drawer
  await userEvent.click(screen.getByRole("button", { name: "Explore" }));
  expect(panes()).not.toHaveClass("chat-closed");
});

test("clicking a sentence and choosing Ask about this slides the chat open with the passage attached", async () => {
  localStorage.setItem("lore.mode", "read");
  render(<App />);
  await userEvent.click(await screen.findByText("The game is afoot.", { selector: ".sent" }));
  expect(panes()).toHaveClass("chat-closed");
  await userEvent.click(await screen.findByRole("button", { name: "Ask about this" }));
  expect(panes()).not.toHaveClass("chat-closed");
  expect(screen.getByRole("group", { name: "Attached passage" })).toHaveTextContent("The game is afoot.");
});

test("Ask about this attaches the passage, and the question goes with it as context", async () => {
  localStorage.setItem("lore.mode", "read");
  render(<App />);
  select(await screen.findByText("The game is afoot."));
  await userEvent.click(await screen.findByRole("button", { name: "Ask about this" }));
  const box = await screen.findByPlaceholderText("Ask about this passage…");
  expect(screen.getByRole("group", { name: "Attached passage" })).toHaveTextContent("The game is afoot.");
  await userEvent.type(box, "Who says it?{Enter}");
  await waitFor(() => expect(asks).toHaveLength(1));
  expect(asks[0]).toEqual({ question: "Who says it?", context: { quote: "The game is afoot.", book_id: "b1", chapter: 1, chunk_id: "b1:1:0" } });
  expect(screen.queryByRole("group", { name: "Attached passage" })).toBeNull();
});

test("What is this? asks at once, with the same context", async () => {
  localStorage.setItem("lore.mode", "read");
  render(<App />);
  select(await screen.findByText("The game is afoot."));
  await userEvent.click(await screen.findByRole("button", { name: "What is this?" }));
  await waitFor(() => expect(asks).toHaveLength(1));
  expect(asks[0].question).toBe("What is “The game is afoot.” referring to here?");
  expect(asks[0].context).toMatchObject({ quote: "The game is afoot.", book_id: "b1" });
});

test("on a phone the chat starts closed whatever the desktop saved, and what it does there is not saved", async () => {
  localStorage.setItem("lore.chatOpen", "1");
  phone = true;
  render(<App />);
  expect(panes()).toHaveClass("chat-closed");
  await userEvent.click(screen.getAllByRole("button", { name: "Chat" })[0]);
  expect(panes()).not.toHaveClass("chat-closed");
  expect(localStorage.getItem("lore.chatOpen")).toBe("1");  // the desktop choice stays
});

test("opening the navigation overlays the page: nothing about the content's layout changes", async () => {
  render(<App />);
  const app = document.querySelector(".app") as HTMLElement;
  const before = [app.className, panes().className, panes().getAttribute("style")];
  await userEvent.click(screen.getByRole("button", { name: "Menu" }));
  expect(screen.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
  expect([app.className, panes().className, panes().getAttribute("style")]).toEqual(before);
  expect(document.querySelector(".nav-backdrop")).not.toBeNull();
  expect(app.contains(document.querySelector(".nav"))).toBe(true);   // beside the page in the DOM, over it in the CSS (position: fixed)
});

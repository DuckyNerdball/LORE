import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { scopeMenu, worldSelect, typeInto } from "./testUtils";
import userEvent from "@testing-library/user-event";
import App from "./App";
import { OFFER, ONBOARD, PROVIDERS } from "./messages";
import { WORLD_KEY } from "./worlds";

const quota = vi.fn(() => Promise.resolve({ provider: "gemini", models: [], resets_at: "2026-10-08T07:00:00Z" }));
const overview = vi.fn((_world?: string) => Promise.resolve({ nodes: [{ id: "h", name: "Holmes", kind: "Character", books: [] }], edges: [], truncated: false, depth: 0 }));
vi.mock("./components/GraphCanvas", () => ({ GraphCanvas: () => <div data-testid="graph" /> }));
const library = vi.fn((_world?: string) => Promise.resolve({ books: [], note: null }));
const worlds = [{ id: 1, name: "Alpha Saga", books: [] }, { id: 2, name: "Beta Realm", books: [] }];
const asked: (string | undefined)[] = [];
const chatList = vi.fn(() => Promise.resolve({ error: { code: "unreachable", message: "" } } as object));
const chatCreate = vi.fn((_b: object) => Promise.resolve({ chat: { id: "x" }, created: true }));
const me = vi.fn(() => Promise.resolve({ user: { id: "u", email: "me@example.org", name: null, role: "user" } }));
// The signed-in user's Gemini key (multi-user mode); the key-problem channel is the real one, so tests can fire it.
const keyStatus = vi.fn(() => Promise.resolve({ present: true, last4: "1234", added_at: null, last_ok_at: null, last_error: null } as object));
const keySave = vi.fn((_key: string, _provider?: string) => Promise.resolve({ present: true, last4: "WXYZ", added_at: null, last_ok_at: null, last_error: null, check: "ok" } as object));
const prefs = vi.fn(() => Promise.resolve({ provider: "ready", auto_process: false, asked: true } as object));
const keyListeners = new Set<(p: string) => void>();
const fireKeyProblem = (p: string) => keyListeners.forEach((l) => l(p));
let askError = "interrupted";
let position: Record<string, unknown> = { enabled: false, book_id: null, chapter: 0, read_books: [], books: [] };
const setPosition = vi.fn((_w: string, body: Record<string, unknown>) => { position = { ...position, ...body }; return Promise.resolve({ world: { id: 1, name: "Alpha Saga" }, ...position }); });
// The server's history is unreachable here: these tests exercise the browser cache (history.server.test.tsx covers the server).
vi.mock("./chatsApi", async (importOriginal) => ({ ...(await importOriginal<typeof import("./chatsApi")>()),
  chatsApi: { list: () => chatList(), get: vi.fn(), create: (b: object) => chatCreate(b), rename: vi.fn(),
    remove: () => Promise.resolve({ deleted: true }) } }));
vi.mock("./api", () => ({
  authApi: { me: () => me() },
  keyApi: { get: () => keyStatus(), save: (k: string, p?: string) => keySave(k, p), usage: () => Promise.resolve({ error: { code: "x", message: "" } }),
    remove: () => Promise.resolve({ deleted: true }), providers: () => Promise.resolve({ error: { code: "x", message: "" } }) },
  onKeyProblem: (l: (p: string) => void) => { keyListeners.add(l); return () => { keyListeners.delete(l); }; },
  reportKeyProblem: (c: string) => fireKeyProblem(c),
  api: {
    prefs: () => prefs(),
    readingPosition: (w: string) => Promise.resolve({ world: { id: Number(w), name: "w" }, ...position }),
    setReadingPosition: (w: string, body: Record<string, unknown>) => setPosition(w, body),
    settings: () => Promise.resolve({ show_internals: true }),
    library: (w?: string) => library(w),
    worlds: () => Promise.resolve(worlds),
    quota: () => quota(),
    mcp: () => Promise.resolve({ error: { code: "x", message: "x" } }),
    entities: () => Promise.resolve({ entities: [] }),
    overview: (w?: string) => overview(w),
    books: () => Promise.resolve({ books: [], gemini: { used_today: 0, limit: 1, answer_reserve: 0 } }),
  },
  isError: (x: unknown) => typeof x === "object" && x !== null && "error" in x,
  // The stream drops before any answer (or fails with `askError`).
  streamAsk: async function* (_q: string, _signal: AbortSignal, world?: string) {
    asked.push(world);
    yield { type: "error", t: 0, error: { code: askError, message: "" } };
  },
}));
Object.defineProperty(window, "matchMedia", { value: () => ({ matches: true, addEventListener() {}, removeEventListener() {} }) });

beforeEach(() => {
  localStorage.clear(); localStorage.setItem("lore.mode", "explore"); asked.length = 0; me.mockClear(); keyStatus.mockClear(); keySave.mockClear(); askError = "interrupted";
  setPosition.mockClear();
  position = { enabled: false, book_id: null, chapter: 0, read_books: [], books: [] };
});
afterEach(() => { document.head.innerHTML = ""; });

test("multi-user mode asks who is signed in once, which re-issues a lost CSRF cookie; local mode does not", async () => {
  const { unmount } = render(<App />);
  await screen.findByPlaceholderText("Ask about your books…");
  expect(me).not.toHaveBeenCalled();
  unmount();
  document.head.innerHTML = '<meta name="lore-multi" content="1">';
  render(<App />);
  await screen.findByPlaceholderText("Ask about your books…");
  expect(me).toHaveBeenCalledTimes(1);
});

test("renders the top bar, the ask box and the graph pane", async () => {
  render(<App />);
  expect(screen.getByText("LORE")).toBeInTheDocument();
  expect(await screen.findByPlaceholderText("Ask about your books…")).toBeInTheDocument();
  expect(screen.getByTestId("graph")).toBeInTheDocument();
});

test("an interrupted stream refreshes the quota", async () => {
  render(<App />);
  await waitFor(() => expect(quota).toHaveBeenCalled());
  const before = quota.mock.calls.length;
  await userEvent.type(await screen.findByPlaceholderText("Ask about your books…"), "who?{Enter}");
  expect(await screen.findByText(/connection dropped/)).toBeInTheDocument();
  await waitFor(() => expect(quota.mock.calls.length).toBeGreaterThanOrEqual(before + 2));
});

test("the overview is fetched once and offers example questions in the empty chat", async () => {
  overview.mockClear();
  render(<App />);
  expect(await screen.findByRole("button", { name: "Tell me about Holmes" })).toBeInTheDocument();
  expect(screen.getByText("Library overview · your most-connected characters, places and groups")).toBeInTheDocument();
  expect(overview).toHaveBeenCalledTimes(1);
});

test("the world selector is remembered, refetches the graph and the books, and asks go to that world", async () => {
  overview.mockClear(); library.mockClear();
  const { unmount } = render(<App />);
  const select = await worldSelect();
  await waitFor(() => expect(overview).toHaveBeenCalledWith("all"));
  await userEvent.selectOptions(select, "Beta Realm");
  await waitFor(() => expect(overview).toHaveBeenLastCalledWith("2"));
  expect(library).toHaveBeenLastCalledWith("2");
  expect(localStorage.getItem("lore-world-v1")).toBe("2");
  await userEvent.type(await screen.findByPlaceholderText("Ask about your books…"), "who?{Enter}");
  await waitFor(() => expect(asked).toEqual(["2"]));
  unmount();
  // A new visit starts in the remembered world, without first fetching the others.
  overview.mockClear();
  render(<App />);
  expect(await worldSelect()).toHaveValue("2");
  await waitFor(() => expect(overview).toHaveBeenCalled());
  expect(overview.mock.calls.map((c) => c[0])).toEqual(["2"]);
});

test("a remembered world that no longer exists falls back to all worlds", async () => {
  localStorage.setItem("lore-world-v1", "9");
  overview.mockClear();
  render(<App />);
  await waitFor(async () => expect(await worldSelect()).toHaveValue("all"));
  await waitFor(() => expect(overview).toHaveBeenLastCalledWith("all"));
});

test("replaying a question asked in another world switches the selector to it", async () => {
  localStorage.setItem("lore-world-v1", "1");
  const item = { id: "h1", question: "Who is Yan?", askedAt: "2026-10-29T00:00:00Z", world: "2", events: [
    { type: "parts", t: 0, sub_questions: ["Who is Yan?"] },
    { type: "answer", t: 1, result: { answer: "", mode: "graph", template: null, note: null, model: null, selection_model: null,
      sub_questions: [], claims: [], passages: [], edges: [], seeds: [] } }] };
  localStorage.setItem("lore-history-v1", JSON.stringify([item]));
  render(<App />);
  expect(await worldSelect()).toHaveValue("1");
  await userEvent.click(screen.getByRole("button", { name: "History" })); // the mocked narrow screen keeps history in a drawer
  await userEvent.click(screen.getByRole("button", { name: "Who is Yan?" }));
  await waitFor(async () => expect(await worldSelect()).toHaveValue("2"));
  expect(localStorage.getItem("lore-world-v1")).toBe("2");
  await waitFor(() => expect(overview).toHaveBeenLastCalledWith("2"));
});

// --- each user's own AI provider key (multi-user mode) ---

const multi = () => { document.head.innerHTML = '<meta name="lore-multi" content="1">'; };


test("a signed-in user without a key gets no key screen: the app opens, on Read for a fresh library", async () => {
  multi();
  localStorage.removeItem("lore.mode");
  render(<App />);
  await waitFor(() => expect(document.querySelector(".panes")).toHaveClass("read"));
  expect(screen.queryByRole("heading", { name: PROVIDERS.connectTitle })).toBeNull();
  expect(keyStatus).not.toHaveBeenCalled();
});

test("an ask answered key_required offers to add a key in the answer's place, and opens the two steps", async () => {
  multi();
  askError = "key_required";
  prefs.mockResolvedValue({ provider: "missing", auto_process: false, asked: false });
  render(<App />);
  await userEvent.type(await screen.findByPlaceholderText("Ask about your books…"), "who?{Enter}");
  expect(await screen.findByText(OFFER.askAnyNeedsKey)).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: OFFER.addKey }));
  expect(await screen.findByRole("heading", { name: PROVIDERS.connectTitle })).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: ONBOARD.continue })); // Gemini is chosen to start with
  typeInto(screen.getByLabelText(PROVIDERS.fieldLabel("Gemini")), "AIzaFAKEfakeFAKEfakeFAKEfakeFAKEfake123");
  await userEvent.click(screen.getByRole("button", { name: ONBOARD.check }));
  expect(keySave).toHaveBeenCalledWith("AIzaFAKEfakeFAKEfakeFAKEfakeFAKEfake123", "gemini");
  prefs.mockResolvedValue({ provider: "ready", auto_process: false, asked: false });
  await userEvent.click(await screen.findByRole("button", { name: PROVIDERS.startReading }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull()); // back where they were
  expect(screen.getByText("who?")).toBeInTheDocument();
});

test.each([["key_required", "missing", PROVIDERS.connectTitle], ["key_invalid", "invalid", PROVIDERS.replaceTitle]] as const)(
  "a Continue or a move answered %s opens the set-up dialog", async (code, provider, heading) => {
    multi();
    prefs.mockResolvedValue({ provider, auto_process: false, asked: false });
    render(<App />);
    await screen.findByPlaceholderText("Ask about your books…");
    act(() => fireKeyProblem(code));
    expect(await screen.findByRole("heading", { name: heading })).toBeInTheDocument();
  });

test("local mode: a key problem never opens the dialog", async () => {
  render(<App />);
  await screen.findByPlaceholderText("Ask about your books…");
  act(() => fireKeyProblem("key_required"));
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("changing the reading progress refetches the book list and the graph for that world, once", async () => {
  const book = { id: "b1", title: "Hollow Gate", series: null, series_index: null, chapters: 9, order: "current" };
  position = { enabled: true, book_id: "b1", chapter: 2, read_books: [], books: [{ ...book, state: "reading", progress_chapter: 2 }] };
  setPosition.mockImplementationOnce((_w: string, body: Record<string, unknown>) => {
    const change = body.change as { chapter: number };
    position = { ...position, chapter: change.chapter, books: [{ ...book, state: "reading", progress_chapter: change.chapter }] };
    return Promise.resolve({ world: { id: 1, name: "Alpha Saga" }, ...position });
  });
  localStorage.setItem("lore-world-v1", "1");
  overview.mockClear(); library.mockClear();
  render(<App />);
  await waitFor(() => expect(overview).toHaveBeenCalledWith("1"));
  expect(await screen.findByRole("button", { name: /Ch\. 2$/ })).toBeInTheDocument();
  const before = { overview: overview.mock.calls.length, library: library.mock.calls.length };
  await scopeMenu();
  fireEvent.change(await screen.findByRole("combobox", { name: /Chapter you have reached in Hollow Gate/ }), { target: { value: "5" } });
  await waitFor(() => expect(overview.mock.calls.length).toBe(before.overview + 1));
  expect(library.mock.calls.length).toBe(before.library + 1);
  expect(setPosition).toHaveBeenCalledTimes(1);
  expect(setPosition).toHaveBeenCalledWith("1", { change: { book_id: "b1", state: "reading", chapter: 5 } });
  expect(overview).toHaveBeenLastCalledWith("1");
  expect(await screen.findByRole("button", { name: /Ch\. 5$/ })).toBeInTheDocument();
});

test("browser-only chats are offered for import in a banner; Import posts them and the banner goes", async () => {
  localStorage.setItem("lore-history-v1", JSON.stringify([{ id: "1", question: "old", askedAt: "2026-10-01T00:00:00Z", events: [] }]));
  chatList.mockImplementation(() => Promise.resolve({ chats: [], next_offset: null }));
  try {
    render(<App />);
    expect(await screen.findByText("Import your 1 saved chat from this browser")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Import" }));
    await waitFor(() => expect(chatCreate).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.queryByText(/Import your 1 saved chat/)).toBeNull());
  } finally {
    chatList.mockImplementation(() => Promise.resolve({ error: { code: "unreachable", message: "" } }));
  }
});

test("a scope with nothing set up gets that book's offer in the chat, though other books are ready", async () => {
  const shelf = (id: string, title: string, status: string) => ({ id, title, author: null, status, chunk_count: 1, entity_count: 0 });
  library.mockResolvedValue({ books: [shelf("d", "Dracula", "chunked"), shelf("e", "Emma", "graphed")], note: null } as never);
  worlds[0].books = [{ id: "d", title: "Dracula" }] as never;
  worlds[1].books = [{ id: "e", title: "Emma" }] as never;
  localStorage.setItem(WORLD_KEY, "1");
  try {
    render(<App />);
    expect(await screen.findByText(OFFER.chat("Dracula"))).toBeInTheDocument();
    await userEvent.type(screen.getByPlaceholderText("Ask about your books…"), "who?{Enter}");
    await screen.findByText("who?");
    expect(screen.getByText(OFFER.chat("Dracula"))).toBeInTheDocument();
  } finally {
    worlds[0].books = []; worlds[1].books = [];
    library.mockResolvedValue({ books: [], note: null });
  }
});

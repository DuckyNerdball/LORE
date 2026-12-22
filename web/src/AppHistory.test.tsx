import { render, screen, waitFor, within } from "@testing-library/react";
import { worldSelect, typeInto } from "./testUtils";
import userEvent from "@testing-library/user-event";
import App from "./App";
import { HISTORY, QUICK, UI } from "./messages";

const overview = vi.fn((_w?: string) => Promise.resolve({ nodes: [{ id: "h", name: "Holmes", kind: "Character", books: [] }], edges: [], truncated: false, depth: 0 }));
vi.mock("./components/GraphCanvas", () => ({ GraphCanvas: () => <div data-testid="graph" /> }));
const worlds = [{ id: 1, name: "Alpha Saga", books: [] }, { id: 2, name: "Beta Realm", books: [] }];
// The server's history is unreachable here: these tests exercise the browser cache (history.server.test.tsx covers the server).
vi.mock("./chatsApi", async (importOriginal) => ({ ...(await importOriginal<typeof import("./chatsApi")>()),
  chatsApi: { list: () => Promise.resolve({ error: { code: "unreachable", message: "" } }), get: vi.fn(), create: vi.fn(), rename: vi.fn(),
    remove: () => Promise.resolve({ deleted: true }) } }));
vi.mock("./api", () => ({
  api: {
    settings: () => Promise.resolve({ show_internals: true }), library: () => Promise.resolve({ books: [], note: null }), worlds: () => Promise.resolve(worlds),
    quota: () => Promise.resolve({ provider: "gemini", models: [], resets_at: "2026-10-08T07:00:00Z" }), mcp: () => Promise.resolve({ error: { code: "x", message: "x" } }),
    entities: () => Promise.resolve({ entities: [] }), overview: (w?: string) => overview(w),
    readingPosition: () => Promise.resolve({ error: { code: "x", message: "x" } }),
  },
  isError: (x: unknown) => typeof x === "object" && x !== null && "error" in x,
  onKeyProblem: () => () => {},  // local mode: no Gemini key screen
  streamAsk: async function* () { yield { type: "error", t: 0, error: { code: "interrupted", message: "" } }; },
}));
// Reduced motion is on (replays are instant); the narrow-screen query follows `narrow`.
Object.defineProperty(window, "matchMedia", { value: (q: string) => ({ matches: q.includes("max-width") ? false : true, addEventListener() {}, removeEventListener() {} }) });

const answer = { type: "answer", t: 1, result: { answer: "", mode: "graph", template: null, note: null, model: null, selection_model: null,
  sub_questions: [], claims: [], passages: [], edges: [], seeds: [] } };
const item = (id: string, question: string, world: string) => ({ id, question, askedAt: new Date().toISOString(), world,
  events: [{ type: "parts", t: 0, sub_questions: [question] }, answer] });

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem("lore.mode", "explore");
  localStorage.setItem("lore-history-v1", JSON.stringify([item("h1", "Who is Yan?", "2"), item("h2", "Where is the marsh?", "1")]));
  localStorage.setItem("lore-world-v1", "1");
});

const history = () => screen.queryByRole("region", { name: HISTORY.title });
const openHistory = async () => { await userEvent.click(await screen.findByRole("button", { name: HISTORY.open })); await screen.findByRole("region", { name: HISTORY.title }); };

test("history is a view inside the chat panel, closed at first; the layout never changes", async () => {
  render(<App />);
  await screen.findByPlaceholderText(UI.askPlaceholder);
  expect(history()).toBeNull();
  expect(screen.getAllByRole("button", { name: HISTORY.open })).toHaveLength(1);  // the chat panel's; the top bar has none
  const app = document.querySelector(".app")!, panes = document.querySelector(".panes")!;
  const before = [app.className, panes.className];
  await openHistory();
  expect([app.className, panes.className]).toEqual(before);
  expect(history()!.closest(".pane.chat")).not.toBeNull();
  expect(screen.queryByPlaceholderText(UI.askPlaceholder)).toBeNull();
  expect(screen.getByRole("button", { name: HISTORY.open })).toHaveAttribute("aria-pressed", "true");
  expect(localStorage.getItem("lore-history-open-v1")).toBeNull();
});

test("Back and Escape return to the conversation, with the ask box ready", async () => {
  render(<App />);
  await openHistory();
  expect(within(history()!).getByRole("button", { name: "Who is Yan?" })).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: HISTORY.back }));
  expect(history()).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: HISTORY.open }));
  await userEvent.keyboard("{Escape}");
  expect(history()).toBeNull();
  await waitFor(() => expect(screen.getByPlaceholderText(UI.askPlaceholder)).toHaveFocus());
});

test("picking an entry shows it in the chat", async () => {
  render(<App />);
  await openHistory();
  await userEvent.click(screen.getByRole("button", { name: "Where is the marsh?" }));
  await waitFor(() => expect(history()).toBeNull());
});

test("the navigation's button that manages books reads Library", async () => {
  render(<App />);
  await screen.findByPlaceholderText(UI.askPlaceholder);
  await userEvent.click(screen.getByRole("button", { name: "Menu" }));
  expect(screen.getByRole("button", { name: /^Library$/ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Books$/ })).toBeNull();
});

const quick = () => screen.findByRole("dialog", { name: QUICK.title });

test("Ctrl+K opens the quick switcher, filters, moves with arrows and Enter replays (switching world)", async () => {
  render(<App />);
  expect(await worldSelect()).toHaveValue("1");
  await userEvent.keyboard("{Control>}k{/Control}");
  const box = await quick();
  const input = within(box).getByRole("combobox", { name: QUICK.search });
  expect(input).toHaveFocus();
  expect(within(box).getAllByRole("option")).toHaveLength(2);
  typeInto(input, "who");
  const opts = within(box).getAllByRole("option");
  expect(opts.map((o) => o.textContent)).toEqual([QUICK.ask("who"), "Who is Yan?"]);
  expect(input).toHaveAttribute("aria-activedescendant", opts[0].id);
  await userEvent.keyboard("{ArrowDown}");
  expect(input).toHaveAttribute("aria-activedescendant", opts[1].id);
  expect(opts[1]).toHaveAttribute("aria-selected", "true");
  await userEvent.keyboard("{Enter}");
  await waitFor(() => expect(screen.queryByRole("dialog", { name: QUICK.title })).toBeNull());
  await waitFor(async () => expect(await worldSelect()).toHaveValue("2"));
});

test("Escape closes the quick switcher", async () => {
  render(<App />);
  await screen.findByPlaceholderText(UI.askPlaceholder);
  await userEvent.keyboard("{Control>}k{/Control}");
  await quick();
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("dialog", { name: QUICK.title })).toBeNull();
});

test("Cmd+K works too", async () => {
  render(<App />);
  await screen.findByPlaceholderText(UI.askPlaceholder);
  await userEvent.keyboard("{Meta>}k{/Meta}");
  expect(await quick()).toBeInTheDocument();
});

test("clicking an entry replays it and switches the world when it was asked elsewhere", async () => {
  render(<App />);
  await openHistory();
  expect(await worldSelect()).toHaveValue("1");
  await userEvent.click(screen.getByRole("button", { name: "Who is Yan?" }));
  await waitFor(async () => expect(await worldSelect()).toHaveValue("2"));
  await openHistory();
  expect(screen.getByRole("button", { name: "Who is Yan?" })).toHaveAttribute("aria-current", "true");
  expect(localStorage.getItem("lore-world-v1")).toBe("2");
});

test("New chat clears the answer, returns the graph to the library and focuses the ask box", async () => {
  render(<App />);
  await openHistory();
  await userEvent.click(await screen.findByRole("button", { name: "Where is the marsh?" }));
  expect(await screen.findByRole("group", { name: "Graph view" })).toBeInTheDocument();
  await openHistory(); // an answer: the This answer | Library toggle
  expect(screen.queryByText(UI.emptyIntro)).toBeNull();
  // The chat header's New chat, with History open, is the one way to start afresh from there.
  expect(screen.getAllByRole("button", { name: HISTORY.newQuestion })).toHaveLength(1);
  await userEvent.click(screen.getByRole("button", { name: HISTORY.newQuestion }));
  expect(await screen.findByText(UI.emptyIntro)).toBeInTheDocument();
  expect(screen.queryByRole("group", { name: "Graph view" })).toBeNull(); // nothing asked: the library alone
  expect(screen.getByText(UI.overviewStage)).toBeInTheDocument();
  await waitFor(() => expect(screen.getByRole("textbox", { name: "Question" })).toHaveFocus());
});

test("deleting an entry removes it from the list and from storage; Clear history asks first", async () => {
  render(<App />);
  await openHistory();
  await screen.findByRole("button", { name: "Who is Yan?" });
  await userEvent.click(screen.getByRole("button", { name: HISTORY.delete("Who is Yan?") }));
  expect(screen.queryByRole("button", { name: "Who is Yan?" })).toBeNull();
  await waitFor(() => expect(JSON.parse(localStorage.getItem("lore-history-v1")!).map((h: { id: string }) => h.id)).toEqual(["h2"]));
  await userEvent.click(screen.getByRole("button", { name: HISTORY.clear }));
  expect(screen.getByRole("button", { name: "Where is the marsh?" })).toBeInTheDocument(); // not cleared yet
  await userEvent.click(screen.getByRole("button", { name: HISTORY.clearYes }));
  expect(screen.queryByRole("button", { name: "Where is the marsh?" })).toBeNull();
  expect(screen.getByText(HISTORY.empty)).toBeInTheDocument();
  await waitFor(() => expect(JSON.parse(localStorage.getItem("lore-history-v1")!)).toEqual([]));
});

test("the chat header: a title and spaced icon buttons with names; History turns the title to History and adds a back arrow", async () => {
  render(<App />);
  await screen.findByPlaceholderText(UI.askPlaceholder);
  const bar = document.querySelector(".chat-bar") as HTMLElement;
  expect(within(bar).getByRole("heading", { name: "Chat" })).toBeInTheDocument();
  const hist = within(bar).getByRole("button", { name: HISTORY.open });
  expect(hist).toHaveAttribute("title", HISTORY.open);
  expect(hist).toHaveAttribute("aria-pressed", "false");
  expect(within(bar).getByRole("button", { name: "Close chat" })).toHaveAttribute("title", "Close chat");
  expect(within(bar).queryByRole("button", { name: HISTORY.back })).toBeNull();
  await userEvent.click(hist);
  expect(within(bar).getByRole("heading", { name: HISTORY.title })).toBeInTheDocument();
  expect(hist).toHaveAttribute("aria-pressed", "true");
  await userEvent.click(within(bar).getByRole("button", { name: HISTORY.back }));
  expect(within(bar).getByRole("heading", { name: "Chat" })).toBeInTheDocument();
  expect(hist).toHaveAttribute("aria-pressed", "false");
});

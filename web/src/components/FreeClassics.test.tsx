import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AddBookDialog } from "./AddBookDialog";
import { CLASSICS, UPLOAD } from "../messages";
import { worldForTitle } from "./FreeClassics";

const worlds = [{ id: 1, name: "Alpha Saga", books: [] }];
const status = { enabled: true, state: "ready", books: 3, languages: [{ code: "en", count: 2 }, { code: "fr", count: 1 }] };
const frank = { id: 84, title: "Frankenstein; Or, The Modern Prometheus", authors: ["Mary Wollstonecraft Shelley"],
  languages: ["en"], url: "https://www.gutenberg.org/ebooks/84" };
const added = { book_id: "bk84", title: frank.title, world: { id: 9, name: "Frankenstein" }, filename: "pg84.epub",
  processing: { state: "queued", job: 3, big_book: { parts: 1200, days: 2, finish_at: new Date(Date.now() + 2 * 86400000).toISOString(), rough: true, sample: false } },
  gutenberg: { id: 84, url: frank.url } };

type Reply = { status?: number; body: unknown };
let routes: Record<string, (url: string, init?: RequestInit) => Reply>;
const calls: { url: string; init?: RequestInit }[] = [];
beforeEach(() => {
  calls.length = 0;
  routes = {
    "/api/classics": () => ({ body: status }),
    "/api/classics/search": () => ({ body: { state: "ready", results: [frank] } }),
    "/api/classics/add": () => ({ status: 202, body: added }),
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const path = url.split("?")[0];
    const r = routes[path]?.(url, init) ?? { status: 404, body: { error: { code: "not_found", message: "" } } };
    return new Response(JSON.stringify(r.body), { status: r.status ?? 200, headers: { "Content-Type": "application/json" } });
  }));
  document.cookie = "lore_csrf=tok123";
});
afterEach(() => { vi.unstubAllGlobals(); });

const open = async (extra = {}) => {
  const props = { onClose: vi.fn(), onUploaded: vi.fn(), onOpenBook: vi.fn(), ...extra };
  render(<AddBookDialog open worlds={worlds} {...props} />);
  await screen.findByRole("tab", { name: CLASSICS.tabClassics });
  return props;
};
const toClassics = async () => {
  await userEvent.click(screen.getByRole("tab", { name: CLASSICS.tabClassics }));
  return screen.getByRole("searchbox", { name: CLASSICS.searchLabel });
};

test("the tab appears only when the server offers free classics", async () => {
  routes["/api/classics"] = () => ({ status: 404, body: { error: { code: "not_found", message: "" } } });
  render(<AddBookDialog open worlds={worlds} onClose={vi.fn()} />);
  await waitFor(() => expect(calls.some((c) => c.url === "/api/classics")).toBe(true));
  expect(screen.queryByRole("tab")).toBeNull();
  expect(screen.getByRole("button", { name: /Drop an EPUB or PDF/ })).toBeInTheDocument();
});

test("the tabs work from the keyboard", async () => {
  await open();
  const file = screen.getByRole("tab", { name: CLASSICS.tabFile });
  expect(file).toHaveAttribute("aria-selected", "true");
  file.focus();
  await userEvent.keyboard("{ArrowRight}");
  const classics = screen.getByRole("tab", { name: CLASSICS.tabClassics });
  expect(classics).toHaveAttribute("aria-selected", "true");
  expect(classics).toHaveFocus();
  expect(screen.getByRole("tabpanel")).toContainElement(screen.getByRole("searchbox"));
});

test("a search lists title, author and language with the Project Gutenberg link", async () => {
  await open();
  await userEvent.type(await toClassics(), "frank");
  const item = await screen.findByText(frank.title);
  expect(screen.getByText("Mary Wollstonecraft Shelley · English")).toBeInTheDocument();
  const link = screen.getByRole("link", { name: CLASSICS.sourceLabel(frank.title) });
  expect(link).toHaveAttribute("href", "https://www.gutenberg.org/ebooks/84");
  expect(link).toHaveTextContent(CLASSICS.source);
  expect(item).toBeInTheDocument();
  const search = calls.filter((c) => c.url.startsWith("/api/classics/search"));
  expect(search.at(-1)!.url).toMatch(/q=frank/);
});

test("the language filter goes with the search", async () => {
  await open();
  await toClassics();
  await userEvent.selectOptions(screen.getByRole("combobox", { name: CLASSICS.languageLabel }), "fr");
  await userEvent.type(screen.getByRole("searchbox"), "hugo{Enter}");
  await waitFor(() => expect(calls.some((c) => /q=hugo&lang=fr/.test(c.url))).toBe(true));
  expect(screen.getByRole("option", { name: "French" })).toBeInTheDocument();
});

test("Add fetches the book with its world, shows progress, then the upload's done state with the big-book note", async () => {
  let release: (() => void) | null = null;
  routes["/api/classics/add"] = () => ({ status: 202, body: added });
  const props = await open();
  await userEvent.type(await toClassics(), "frank");
  const add = await screen.findByRole("button", { name: CLASSICS.addLabel(frank.title) });
  const realFetch = globalThis.fetch as unknown as (u: string, i?: RequestInit) => Promise<Response>;
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => url === "/api/classics/add"
    ? new Promise<Response>((resolve) => { release = () => resolve(realFetch(url, init)); })
    : realFetch(url, init)));
  await userEvent.click(add);
  expect(add).toHaveTextContent(CLASSICS.adding);
  expect(screen.getByText(CLASSICS.fetching(frank.title))).toBeInTheDocument();
  await act(async () => { release!(); });
  expect(await screen.findByText(UPLOAD.started)).toBeInTheDocument();
  const sent = calls.find((c) => c.url === "/api/classics/add")!;
  expect(JSON.parse(String(sent.init!.body))).toEqual({ id: 84, world: "Frankenstein" });
  expect((sent.init!.headers as Record<string, string>)["X-CSRF-Token"]).toBe("tok123");
  expect(props.onUploaded).toHaveBeenCalledWith(expect.objectContaining({ book_id: "bk84" }));
  expect(screen.getByRole("note")).toHaveTextContent(/This is a big book/);
  expect(screen.getByRole("link", { name: CLASSICS.sourceLabel(frank.title) })).toHaveAttribute("href", frank.url);
});

test("an existing world is sent by id; a refusal reads clearly next to the book", async () => {
  routes["/api/classics/add"] = () => ({ status: 409, body: { error: { code: "already_added", message: "" }, book_id: "bk84" } });
  const props = await open();
  await toClassics();
  await userEvent.selectOptions(screen.getByRole("combobox", { name: CLASSICS.worldLabel }), "1");
  await userEvent.type(screen.getByRole("searchbox"), "frank");
  await userEvent.click(await screen.findByRole("button", { name: CLASSICS.addLabel(frank.title) }));
  expect(await screen.findByRole("alert")).toHaveTextContent("That book is already in your library.");
  expect(JSON.parse(String(calls.find((c) => c.url === "/api/classics/add")!.init!.body))).toEqual({ id: 84, world: "1" });
  await userEvent.click(screen.getByRole("button", { name: UPLOAD.openLibrary }));
  expect(props.onOpenBook).toHaveBeenCalledWith("bk84");
});

test("the mirror being down has its own message", async () => {
  routes["/api/classics/add"] = () => ({ status: 502, body: { error: { code: "mirror_unavailable", message: "" } } });
  await open();
  await userEvent.type(await toClassics(), "frank");
  await userEvent.click(await screen.findByRole("button", { name: CLASSICS.addLabel(frank.title) }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Project Gutenberg's mirror didn't answer");
});

test("a catalogue still being prepared says so", async () => {
  routes["/api/classics/search"] = () => ({ body: { state: "preparing", results: [] } });
  await open();
  await userEvent.type(await toClassics(), "frank");
  expect(await screen.findByText(CLASSICS.preparing)).toBeInTheDocument();
});

test("no results, and a title's subtitle stays out of the new world's name", async () => {
  routes["/api/classics/search"] = () => ({ body: { state: "ready", results: [] } });
  await open();
  await userEvent.type(await toClassics(), "zzzz");
  expect(await screen.findByText(CLASSICS.noResults)).toBeInTheDocument();
  expect(worldForTitle("Frankenstein; Or, The Modern Prometheus")).toBe("Frankenstein");
  expect(worldForTitle("The Iliad")).toBe("The Iliad");
});

test("a book not fetched yet shows the bytes received while the server fetches it, then is added", async () => {
  const states = [
    { id: 84, state: "fetching", received: 1048576, total: 4194304 },
    { id: 84, state: "ready" },
  ];
  let posts = 0;
  routes["/api/classics/add"] = () => (++posts === 1
    ? { status: 202, body: { fetching: { id: 84, received: 0, total: null } } }
    : { status: 202, body: added });
  routes["/api/classics/fetch/84"] = () => ({ body: states.shift() ?? { id: 84, state: "ready" } });
  const props = await open();
  await userEvent.type(await toClassics(), "frank");
  await userEvent.click(await screen.findByRole("button", { name: CLASSICS.addLabel(frank.title) }));
  expect(await screen.findByText("1.0 MB of 4.0 MB received", {}, { timeout: 3000 })).toBeInTheDocument();
  expect(screen.getByRole("progressbar", { name: CLASSICS.fetchLabel })).toHaveAttribute("aria-valuenow", "25");
  expect(await screen.findByText(UPLOAD.started, {}, { timeout: 4000 })).toBeInTheDocument();
  expect(posts).toBe(2);
  expect(props.onUploaded).toHaveBeenCalledWith(expect.objectContaining({ book_id: "bk84" }));
}, 10000);

test("a fetch that fails says why", async () => {
  routes["/api/classics/add"] = () => ({ status: 202, body: { fetching: { id: 84, received: 0, total: null } } });
  routes["/api/classics/fetch/84"] = () => ({ body: { id: 84, state: "failed", error: { code: "not_on_mirror", message: "" } } });
  await open();
  await userEvent.type(await toClassics(), "frank");
  await userEvent.click(await screen.findByRole("button", { name: CLASSICS.addLabel(frank.title) }));
  expect(await screen.findByRole("alert", {}, { timeout: 3000 })).toHaveTextContent("That book has no EPUB edition to add.");
  expect(screen.getByRole("button", { name: CLASSICS.addLabel(frank.title) })).toBeEnabled();
}, 10000);

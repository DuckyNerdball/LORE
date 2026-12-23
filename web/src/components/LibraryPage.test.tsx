import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { LibraryPage } from "./LibraryPage";
import { LIBRARY, STAGE_LABEL } from "../messages";
import { typeInto } from "../testUtils";

const gemini = { used_today: 120, limit: 500, answer_reserve: 50 };
const job = (o: object) => ({ stage: "extract", state: "running", done: 3, total: 10, stopped_reason: null, resumable_at: null,
  can_continue: false, continue_reason: "", ...o });
const book = (id: string, j: object | null, status = "graphed", world: string | null = "Alpha Saga", series: string | null = null, series_index: number | null = null) =>
  ({ id, title: `Book ${id}`, author: null, status, world, series, series_index, job: j });
const worldRow = (id: number, name: string, books: object[] = []) => ({ id, name, books });
let status: { books: object[]; gemini: object; usage?: object; sample?: boolean };
let worlds: object[];
let positions: Record<string, object[]>;
let posts: string[];
let sent: { url: string; method: string; body: unknown }[];
let postReply: (url: string) => { status: number; body: object };

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "Date"] });
  vi.setSystemTime(new Date("2026-10-28T10:00:00Z"));
  window.history.replaceState(null, "", "/?view=library");
  localStorage.clear();
  posts = [];
  sent = [];
  positions = {};
  worlds = [worldRow(1, "Alpha Saga"), worldRow(2, "Beta Realm")];
  postReply = () => ({ status: 202, body: { started: true } });
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: { method?: string; body?: string }) => {
    if (init?.method && init.method !== "GET") {
      if (init.method === "POST") posts.push(url);
      sent.push({ url, method: init.method, body: init.body ? JSON.parse(init.body) : undefined });
      const r = postReply(url);
      return { status: r.status, ok: r.status < 400, json: async () => r.body };
    }
    const progress = /^\/api\/reading-position\?world=(\d+)/.exec(url);
    const body = url === "/api/worlds" ? worlds
      : progress ? { world: { id: Number(progress[1]), name: "" }, enabled: false, book_id: null, chapter: 0, read_books: [], books: positions[progress[1]] ?? [] }
      : url === "/api/classics" ? { enabled: false }
      : status;
    return { status: 200, ok: true, json: async () => body };
  }));
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

const noop = { onRead() {}, onAsk() {}, onGraph() {} };
const show = async (props: object = {}) => { render(<LibraryPage showInternals={false} {...noop} {...props} />); await act(async () => {}); };
const open = () => show();
const tick = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const click = async (el: HTMLElement) => { await act(async () => { el.click(); }); };
// A book's ⋯ menu: open it and choose an item.
const choose = async (title: string, item: string) => {
  await click(screen.getByRole("button", { name: `Actions for ${title}` }));
  await click(screen.getByRole("menuitem", { name: item }));
};
const books = () => within(screen.getByRole("list", { name: "Your books" }));
const titles = () => books().getAllByRole("listitem").map((li) => li.querySelector(".book-title")?.textContent);

test("paused: Continue is disabled until the time passes, then the timer enables it", async () => {
  status = { gemini, books: [book("a", job({ state: "waiting_quota", stopped_reason: "Daily limit reached", resumable_at: "2026-10-28T10:20:00Z", can_continue: false }))] };
  await open();
  expect(screen.getByText("Daily limit reached")).toBeInTheDocument();
  expect(screen.getByText(/Continues after \d\d:\d\d \(your time\) — in 0h 20m/)).toBeInTheDocument();
  const btn = screen.getByRole("button", { name: "Continue Book a" });
  expect(btn).toBeDisabled();
  await tick(30000 * 41);
  expect(screen.getByRole("button", { name: "Continue Book a" })).toBeEnabled();
});

test("paused for the daily reset on a server that resumes it: says LORE continues by itself", async () => {
  status = { gemini, books: [book("a", job({ state: "waiting_quota", auto_resume: true, can_continue: false,
    stopped_reason: "Paused: Gemini's free-tier daily limit is used up.", resumable_at: "2026-10-28T18:00:00Z" }))] };
  await open();
  expect(screen.getByText(/^LORE will continue automatically after \d\d:\d\d \(your time\) — in 8h 0m\.$/)).toBeInTheDocument();
  expect(screen.queryByText(/Continues after/)).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Continue Book a" })).toBeDisabled();
  vi.clearAllTimers();
});

test("a short pause (provider unreachable): continues by itself soon, and Continue works now", async () => {
  status = { gemini, books: [book("a", job({ state: "waiting_quota", auto_resume: true, can_continue: true,
    stopped_reason: "Paused: LORE couldn't reach Gemini; it will retry in about 2 minutes.", resumable_at: "2026-10-28T10:02:00Z" }))] };
  await open();
  expect(screen.getByText("LORE will continue automatically in 0h 2m, or press Continue to try now.")).toBeInTheDocument();
  await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).click(screen.getByRole("button", { name: "Continue Book a" }));
  expect(posts).toEqual(["/api/books/a/continue"]);
  vi.clearAllTimers();
});

test("footer, Gemini free tier: today's requests (as before)", async () => {
  status = { gemini, usage: { mode: "free", provider: "gemini" }, books: [book("a", null)] };
  await open();
  expect(screen.getByText(/Question allowance today: 120 of 500 used · 50 kept/)).toBeInTheDocument();
  vi.clearAllTimers();
});

test("footer, Claude: today's tokens, the estimated cost and the cap; no Gemini allowance", async () => {
  status = { gemini, books: [book("a", null)],
    usage: { mode: "metered", provider: "anthropic", tokens_today: 1234567, cost_usd: 4.2, daily_token_cap: 5000000 } };
  await open();
  expect(screen.getByText("Claude · today: 1,234,567 tokens (about $4.20) · daily cap 5,000,000")).toBeInTheDocument();
  expect(screen.queryByText(/allowance/)).toBeNull();
  vi.clearAllTimers();
});

test("footer, Gemini paid or OpenAI: tokens, and no cost where no price is known", async () => {
  status = { gemini, books: [book("a", null)],
    usage: { mode: "metered", provider: "openai", tokens_today: 900, cost_usd: null, daily_token_cap: null } };
  await open();
  expect(screen.getByText("OpenAI · today: 900 tokens")).toBeInTheDocument();
  vi.clearAllTimers();
});

test("footer, local mode on a billed provider: no token count kept", async () => {
  status = { gemini, books: [book("a", null)],
    usage: { mode: "metered", provider: "gemini", tokens_today: null, cost_usd: null, daily_token_cap: null } };
  await open();
  expect(screen.getByText("Gemini · billed to your own account")).toBeInTheDocument();
  vi.clearAllTimers();
});

test("a running step with no real count shows an indeterminate bar, not a frozen 0 / 1", async () => {
  status = { gemini, books: [book("a", job({ stage: "load", done: 0, total: 1 }), "ingested")] };
  await open();
  expect(screen.getByText("Building the graph")).toBeInTheDocument();
  const bar = screen.getByRole("progressbar");
  expect(bar).toHaveClass("indeterminate");
  expect(bar).not.toHaveAttribute("aria-valuenow");
  expect(screen.getByText(LIBRARY.slowStep)).toBeInTheDocument();
  expect(screen.queryByText("0 / 1")).toBeNull();
  vi.clearAllTimers();
});

test("the load's real counts show as a bar and a grouped count", async () => {
  status = { gemini, books: [book("a", job({ stage: "load", done: 340, total: 2900 }), "ingested")] };
  await open();
  expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "340");
  expect(screen.getByText("340 / 2,900")).toBeInTheDocument();
  vi.clearAllTimers();
});

const plan = {
  step: 4, of: 6, seconds_left: 3000, unknown_left: false,
  steps: [
    { stage: "extract", state: "done", seconds_left: 0 }, { stage: "load", state: "done", seconds_left: 0 },
    { stage: "beats", state: "done", seconds_left: 0 },
    { stage: "codex", state: "current", done: 120, total: 2400, seconds_left: 2700 },
    { stage: "disambiguate", state: "upcoming", seconds_left: 300 },
    { stage: "ready", state: "upcoming", seconds_left: null },
  ],
};

test("a running book shows where it is in the whole pipeline, collapsed, with time left", async () => {
  status = { gemini, books: [book("a", job({ stage: "codex", done: 120, total: 2400, plan }), "ingested")] };
  await open();
  const summary = screen.getByText("Step 4 of 6 · Writing entity profiles · ~50 min left");
  const details = summary.closest("details")!;
  expect(details).not.toHaveAttribute("open");
  await userEvent.click(summary);
  expect(details).toHaveAttribute("open");
  const items = within(screen.getByRole("list", { name: LIBRARY.stepsLabel })).getAllByRole("listitem");
  expect(items.map((li) => li.className)).toEqual(["step done", "step done", "step done", "step current", "step upcoming", "step upcoming"]);
  expect(items[3]).toHaveAttribute("aria-current", "step");
  expect(within(items[3]).getByText("120 / 2,400")).toBeInTheDocument();
  expect(within(items[3]).getByText("~45 min")).toBeInTheDocument();
  expect(within(items[0]).getByText(LIBRARY.stepDone)).toBeInTheDocument();
  expect(within(items[4]).getByText("~5 min")).toBeInTheDocument();
  expect(within(items[5]).getByText("a few minutes")).toBeInTheDocument();  // nothing measured: no invented precision
  vi.clearAllTimers();
});

test("a step with no model configured shows as skipped, with its note", async () => {
  const note = "skipped: no model configured for story beats";
  const skipping = { ...plan, step: 2, of: 4, steps: [
    { stage: "extract", state: "done", seconds_left: 0 },
    { stage: "load", state: "current", done: 1, total: 4, seconds_left: 60 },
    { stage: "beats", state: "skipped", note, seconds_left: 0 },
    { stage: "codex", state: "skipped", seconds_left: 0 },
  ] };
  status = { gemini, books: [book("a", job({ stage: "load", done: 1, total: 4, plan: skipping }), "ingested")] };
  await open();
  await userEvent.click(screen.getByText(/^Step 2 of 4/));
  const items = within(screen.getByRole("list", { name: LIBRARY.stepsLabel })).getAllByRole("listitem");
  expect(items.map((li) => li.className)).toEqual(["step done", "step current", "step skipped", "step skipped"]);
  expect(within(items[2]).getByText(note)).toBeInTheDocument();
  expect(within(items[3]).getByText(LIBRARY.stepSkipped)).toBeInTheDocument();
  vi.clearAllTimers();
});

test("the total says when some step has no estimate, and no list without a plan", async () => {
  status = { gemini, books: [
    book("a", job({ plan: { ...plan, seconds_left: 5400, unknown_left: true } }), "ingested"),
    book("b", job({}), "ingested")] };
  await open();
  expect(screen.getByText("Step 4 of 6 · Writing entity profiles · ~1.5 h left (plus a few minutes)")).toBeInTheDocument();
  expect(screen.getAllByText(/^Step \d of \d/)).toHaveLength(1);
  vi.clearAllTimers();
});

test("durations are rounded to friendly values", () => {
  expect(LIBRARY.duration(null)).toBe("a few minutes");
  expect(LIBRARY.duration(20)).toBe("under a minute");
  expect(LIBRARY.duration(70)).toBe("~1 min");
  expect(LIBRARY.duration(7 * 60 + 20)).toBe("~7 min");
  expect(LIBRARY.duration(23 * 60)).toBe("~25 min");
  expect(LIBRARY.duration(58 * 60)).toBe("~1 h");
  expect(LIBRARY.duration(100 * 60)).toBe("~1.5 h");
  expect(LIBRARY.left(null, true)).toBeNull();
});

test("a running job names the provider it runs on", async () => {
  status = { gemini, books: [book("a", job({ provider: "anthropic" }), "ingested")] };
  await open();
  expect(screen.getByText("Reading passages · Claude")).toBeInTheDocument();
  vi.clearAllTimers();
});

test("processing shows the stage and an accessible progress bar", async () => {
  status = { gemini, books: [book("a", job({}), "ingested")] };
  await open();
  expect(screen.getByText("Reading passages")).toBeInTheDocument();
  const bar = screen.getByRole("progressbar");
  expect(bar).toHaveAttribute("aria-valuenow", "3");
  expect(bar).toHaveAttribute("aria-valuemax", "10");
  expect(screen.getByText("3 / 10")).toBeInTheDocument();
  expect(screen.getByText(/Question allowance today: 120 of 500 used · 50 kept/)).toBeInTheDocument();
  vi.clearAllTimers();
});

test("failed book shows the error and Retry", async () => {
  status = { gemini, books: [book("a", job({ state: "failed", stopped_reason: "Disk full" }), "ingested")] };
  await open();
  expect(screen.getByText("Disk full")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Retry Book a" })).toBeEnabled();
});

test("an unprocessed book shows Process; a graphed one is Ready", async () => {
  status = { gemini, books: [book("a", null, "ingested"), book("b", null)] };
  await open();
  expect(screen.getByRole("button", { name: "Process Book a" })).toBeInTheDocument();
  expect(books().getByText("Ready")).toBeInTheDocument();
});

test("Continue POSTs, then polls every 3s until no job is running", async () => {
  status = { gemini, books: [book("a", job({ state: "waiting_quota", can_continue: true }))] };
  await open();
  const gets = () => (fetch as ReturnType<typeof vi.fn>).mock.calls.filter((c) => c[0] === "/api/books").length;
  status = { gemini, books: [book("a", job({}))] };
  await act(async () => { screen.getByRole("button", { name: "Continue Book a" }).click(); });
  expect(posts).toEqual(["/api/books/a/continue"]);
  const after = gets();
  await tick(3000);
  expect(gets()).toBe(after + 1);
  status = { gemini, books: [book("a", job({ state: "done" }))] };
  await tick(3000);
  const settled = gets();
  await tick(9000);
  expect(gets()).toBe(settled);
  expect(books().getByText("Ready")).toBeInTheDocument();
});

test("a 409 message is shown", async () => {
  status = { gemini, books: [book("a", job({ state: "failed", stopped_reason: "x" }))] };
  postReply = () => ({ status: 409, body: { error: { code: "quota", message: "The daily limit is not reset yet." } } });
  await open();
  await act(async () => { screen.getByRole("button", { name: "Retry Book a" }).click(); });
  expect(screen.getByText("The daily limit is not reset yet.")).toBeInTheDocument();
});

test("after Continue, polling continues even if the first GET still shows paused", async () => {
  const paused = job({ state: "waiting_quota", can_continue: true });
  status = { gemini, books: [book("a", paused)] };
  await open();
  const gets = () => (fetch as ReturnType<typeof vi.fn>).mock.calls.filter((c) => c[0] === "/api/books").length;
  await act(async () => { screen.getByRole("button", { name: "Continue Book a" }).click(); });
  const after = gets();
  await tick(3000); // still paused: the worker has not written yet
  expect(gets()).toBe(after + 1);
  await tick(3000);
  expect(gets()).toBe(after + 2);
  status = { gemini, books: [book("a", job({}))] };
  await tick(3000);
  status = { gemini, books: [book("a", job({ state: "done" }))] };
  await tick(3000);
  const settled = gets();
  await tick(9000);
  expect(gets()).toBe(settled);
});

test("the forced polling gives up after about ten cycles", async () => {
  status = { gemini, books: [book("a", job({ state: "waiting_quota", can_continue: true }))] };
  await open();
  const gets = () => (fetch as ReturnType<typeof vi.fn>).mock.calls.filter((c) => c[0] === "/api/books").length;
  await act(async () => { screen.getByRole("button", { name: "Continue Book a" }).click(); });
  await tick(3000 * 12);
  const settled = gets();
  await tick(9000);
  expect(gets()).toBe(settled);
});


test("an interrupted move offers Continue with the move's stage names", async () => {
  status = { gemini, books: [book("a", job({ stage: "reassign", state: "idle", can_continue: true, stopped_reason: "interrupted" }))] };
  await open();
  expect(screen.getByRole("button", { name: "Continue Book a" })).toBeEnabled();
  await click(screen.getByRole("button", { name: "Continue Book a" }));
  expect(posts).toEqual(["/api/books/a/continue"]);
});

test("the codex stage has its own label and progress bar, beside remove and reassign", async () => {
  status = { gemini, books: [book("a", job({ stage: "codex", done: 4, total: 9 }), "ingested")] };
  await open();
  expect(screen.getByText("Writing entity profiles")).toBeInTheDocument();
  expect(screen.getByRole("progressbar", { name: "Writing entity profiles progress" })).toHaveAttribute("aria-valuenow", "4");
  expect(STAGE_LABEL.codex).toBe("Writing entity profiles");
  expect(STAGE_LABEL.remove).toBe("Taking it out of the graph");
  expect(STAGE_LABEL.reassign).toBe("Changing its world");
  vi.clearAllTimers();
});

test("paused for the Gemini key: the reason shows and Continue is enabled at once", async () => {
  status = { gemini, books: [book("a", job({ state: "waiting_key", stopped_reason: "Paused: Gemini refused your API key. Replace it in Account settings, then this book continues.",
    can_continue: true }))] };
  await open();
  expect(screen.getByText(/Gemini refused your API key/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Continue Book a" })).toBeEnabled();
});

test("opened at a book just uploaded: that book is marked and the page keeps polling until it runs", async () => {
  status = { gemini, books: [book("a", null, "graphed"), book("new1", null, "chunked")] };
  window.history.replaceState(null, "", "/?view=library&focus=new1");
  await show();
  const rows = books().getAllByRole("listitem");
  const marked = rows.filter((r) => r.getAttribute("aria-current") === "true");
  expect(marked).toHaveLength(1);
  expect(within(marked[0]).getByRole("button", { name: "Read Book new1" })).toBeInTheDocument();
  const gets = () => (fetch as unknown as { mock: { calls: [string, { method?: string }?][] } }).mock.calls
    .filter(([url, init]) => url === "/api/books" && !init?.method).length;
  const before = gets();
  status = { gemini, books: [book("a", null, "graphed"), book("new1", job({ stage: "chunk", done: 0, total: 1 }), "chunked")] };
  await tick(3000);
  expect(gets()).toBeGreaterThan(before);
  expect(screen.getByText("Splitting into passages")).toBeInTheDocument();
  vi.clearAllTimers();
});

test("an empty library on a server with the sample offers it; one click adds it and tells the page", async () => {
  status = { gemini, books: [], sample: true };
  worlds = [];
  const changed = vi.fn();
  postReply = (url) => {
    if (url === "/api/library/sample") status = { gemini, books: [book("s", null, "graphed", "Sherlock Holmes")], sample: false };
    return { status: 201, body: { added: true, book: { id: "s", title: "Book s", world: "Sherlock Holmes" } } };
  };
  await show({ onChange: changed });
  expect(screen.getByText(LIBRARY.sampleLead)).toBeInTheDocument();
  await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).click(screen.getByRole("button", { name: LIBRARY.addSample }));
  await act(async () => {});
  expect(posts).toContain("/api/library/sample");
  expect(screen.getByRole("button", { name: "Read Book s" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: LIBRARY.addSample })).toBeNull();
  expect(changed).toHaveBeenCalled();
});

test("the sample is not offered when the server has none, or the library holds it", async () => {
  status = { gemini, books: [], sample: false };
  worlds = [];
  await open();
  expect(screen.queryByRole("button", { name: LIBRARY.addSample })).toBeNull();
});

test("a refused sample shows why and keeps the library as it was", async () => {
  status = { gemini, books: [], sample: true };
  worlds = [];
  postReply = () => ({ status: 409, body: { error: { code: "busy", message: "a book is being added or processed" } } });
  await open();
  await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).click(screen.getByRole("button", { name: LIBRARY.addSample }));
  await act(async () => {});
  expect(screen.getByRole("alert")).toHaveTextContent("a book is being added or processed");
});

test("the sample book carries a Sample tag; other books don't", async () => {
  status = { gemini, books: [{ ...book("s", null), is_sample: true }, book("a", null)] };
  await open();
  const tags = screen.getAllByText(LIBRARY.sampleTag);
  expect(tags).toHaveLength(1);
  expect(tags[0].closest("li")?.textContent).toContain("Book s");
  expect(tags[0]).toHaveAttribute("title", LIBRARY.sampleTagHint);
});

test("a free classic links to its page on Project Gutenberg; other books don't", async () => {
  status = { gemini, books: [{ ...book("g", null), gutenberg: { id: 84, url: "https://www.gutenberg.org/ebooks/84" } }, book("a", null)] };
  await open();
  const links = screen.getAllByRole("link", { name: /on Project Gutenberg/ });
  expect(links).toHaveLength(1);
  expect(links[0]).toHaveAttribute("href", "https://www.gutenberg.org/ebooks/84");
  expect(links[0]).toHaveTextContent(LIBRARY.gutenbergSource);
  expect(links[0]).toHaveAccessibleName(LIBRARY.gutenbergSourceLabel("Book g"));
});


test("a book past today's free requests says when it should finish; one that fits keeps the plain step line", async () => {
  const plan = (free_tier?: object) => ({ steps: [{ stage: "extract", state: "current", done: 50, total: 1050, seconds_left: 7200 }],
    step: 1, of: 2, seconds_left: 7200, unknown_left: false, ...(free_tier ? { free_tier } : {}) });
  status = { gemini, books: [book("a", job({ total: 1050, done: 50, plan: plan({ requests_left: 1100, today_left: 600, per_day: 950,
    days: 1, finish_at: "2026-10-29T17:00:00Z", runs_out_at_part: 650, rough: false }) }), "chunked"),
    book("b", job({ plan: plan() }), "chunked")] };
  await open();
  expect(screen.getByText(/^About 2 h of work\. Gemini’s free daily limit runs out about 650 parts in, so it should finish tomorrow around \d\d:00 \(your time\)\. LORE continues automatically\.$/)).toBeInTheDocument();
  expect(screen.getAllByText(/free daily limit/)).toHaveLength(1);
  vi.clearAllTimers();
});

test("with KOReader sync set up, each book says whether it is linked", async () => {
  const { KOSYNC } = await import("../messages");
  const sync = (s: string) => ({ status: s, percentage: null, device: null, checked_at: null, synced_at: null });
  status = { gemini, books: [{ ...book("a", null), sync: sync("linked") }, { ...book("b", null), sync: sync("not_found") },
    { ...book("c", null), sync: sync("unhashable") }, book("d", null)] };
  await open();
  expect(screen.getByText(KOSYNC.libraryTag.linked!)).toBeInTheDocument();
  expect(screen.getByText(KOSYNC.libraryTag.not_found!)).toHaveAttribute("title", KOSYNC.statusHints.not_found);
  expect(screen.getByText(KOSYNC.libraryTag.unhashable!)).toBeInTheDocument();
  expect(screen.getAllByText(/KOReader:/)).toHaveLength(3);  // none for a library without sync
});

// --- the page: worlds, filters, sort, layout, books and bulk actions ----------------------------------------

const search = () => new URLSearchParams(window.location.search);
const listed = (id: string, extra: object = {}) => ({ ...book(id, null), ...extra });

test("the world column lists each world with its count; choosing one filters the books and the address", async () => {
  status = { gemini, books: [book("a1", null), book("a2", null), book("b1", null, "graphed", "Beta Realm")] };
  await open();
  expect(titles()).toEqual(["Book a1", "Book a2", "Book b1"].sort());
  const worldsList = within(screen.getByRole("list", { name: "Filter by world" }));
  expect(worldsList.getByRole("button", { name: /All worlds/ })).toHaveTextContent("3");
  expect(worldsList.getByRole("button", { name: /^Alpha Saga/ })).toHaveTextContent("2");
  await click(worldsList.getByRole("button", { name: /^Beta Realm/ }));
  expect(titles()).toEqual(["Book b1"]);
  expect(search().get("world")).toBe("2");
  expect(screen.getByText("1 of 3 books")).toBeInTheDocument();
  expect(worldsList.getByRole("button", { name: /^Beta Realm/ })).toHaveAttribute("aria-pressed", "true");
});

test("the address keeps the filters: opening a link with them applies them, and the world tag hides in a single world", async () => {
  status = { gemini, books: [book("a1", null), book("b1", null, "graphed", "Beta Realm")] };
  window.history.replaceState(null, "", "/?view=library&world=2&sort=title");
  await open();
  expect(titles()).toEqual(["Book b1"]);
  expect(screen.getByRole("combobox", { name: "Sort by" })).toHaveValue("title");
  expect(books().queryByText("Beta Realm")).toBeNull(); // the world is the filter: no tag on each book
});

test("a book shows its series, its world and where the reader is; the server's progress is the source", async () => {
  worlds = [worldRow(1, "Alpha Saga")];
  positions["1"] = [{ id: "a", title: "Book a", series: "S", series_index: 2, chapters: 20, state: "reading", progress_chapter: 7, order: "current",
    sections: Array.from({ length: 20 }, (_, i) => ({ seq: i + 1, number: i + 1, heading: null })) },
    { id: "b", title: "Book b", series: null, series_index: null, chapters: 5, state: "finished", progress_chapter: 0, order: "unknown", marked_finished: true },
    { id: "c", title: "Book c", series: null, series_index: null, chapters: 5, state: "not_started", progress_chapter: 0, order: "unknown" }];
  status = { gemini, books: [book("a", null, "graphed", "Alpha Saga", "The Series", 2), book("b", null), book("c", null)] };
  await open();
  const a = books().getAllByRole("listitem").find((li) => li.textContent?.includes("Book a"))!;
  expect(within(a).getByText("The Series #2")).toBeInTheDocument();
  expect(within(a).getByText("Alpha Saga")).toBeInTheDocument();
  expect(within(a).getByText("Ch. 7 · 35%")).toBeInTheDocument();
  expect(books().getByText("Finished")).toBeInTheDocument();
  expect(books().getByText("Not started")).toBeInTheDocument();
  await click(screen.getByRole("checkbox", { name: "Reading" }));
  expect(titles()).toEqual(["Book a"]);
  expect(search().get("reading")).toBe("reading");
});

test("search matches the title, author and series, the result count follows, and Clear filters resets everything", async () => {
  status = { gemini, books: [listed("a", { title: "Dune", author: "Frank Herbert" }), listed("b", { title: "Emma", author: "Jane Austen", series: "Austen Novels" }),
    listed("c", { title: "Persuasion", author: "Jane Austen" })] };
  await open();
  expect(screen.getByText("3 books")).toBeInTheDocument();
  typeInto(screen.getByRole("searchbox", { name: "Search books" }), "austen");
  expect(titles()).toEqual(["Emma", "Persuasion"]);
  expect(screen.getByText("2 of 3 books")).toBeInTheDocument();
  expect(search().get("q")).toBe("austen");
  typeInto(screen.getByRole("searchbox", { name: "Search books" }), " novels");
  expect(titles()).toEqual(["Emma"]);
  await click(screen.getAllByRole("button", { name: "Clear filters" })[0]);
  expect(titles()).toEqual(["Dune", "Emma", "Persuasion"]);
  expect(search().get("q")).toBeNull();
});

test("no match: says so and offers to clear the filters; the world column still works", async () => {
  status = { gemini, books: [book("a", null)] };
  await open();
  typeInto(screen.getByRole("searchbox", { name: "Search books" }), "zzz");
  expect(screen.getByRole("heading", { name: "No books match" })).toBeInTheDocument();
  expect(screen.queryByRole("list", { name: "Your books" })).toBeNull();
  await click(screen.getAllByRole("button", { name: "Clear filters" }).at(-1)!);
  expect(titles()).toEqual(["Book a"]);
});

test("processing filter: needs attention is paused or failed; sort changes the order", async () => {
  status = { gemini, books: [listed("a", { title: "Zed", job: job({ state: "failed" }) }), listed("b", { title: "Alf", job: job({ state: "done" }) }),
    listed("c", { title: "Mid", job: job({ state: "waiting_quota", can_continue: true }) })] };
  await open();
  await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).selectOptions(screen.getByRole("combobox", { name: "Sort by" }), "Title");
  expect(titles()).toEqual(["Alf", "Mid", "Zed"]);
  await click(screen.getByRole("checkbox", { name: "Needs attention" }));
  expect(titles()).toEqual(["Mid", "Zed"]);
  expect(search().get("processing")).toBe("attention");
  expect(search().get("sort")).toBe("title");
});

test("grid and list are one book component; the choice is remembered", async () => {
  status = { gemini, books: [book("a", null)] };
  await open();
  expect(books().getAllByRole("listitem")[0]).toHaveClass("grid");
  await click(screen.getByRole("button", { name: "List" }));
  expect(books().getAllByRole("listitem")[0]).toHaveClass("list");
  expect(screen.getByRole("button", { name: "List" })).toHaveAttribute("aria-pressed", "true");
  expect(localStorage.getItem("lore.library.layout")).toBe("list");
});

test("a phone gets the list, and the filters open in a sheet", async () => {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: q.includes("max-width: 640px"), media: q, addEventListener() {}, removeEventListener() {} }));
  status = { gemini, books: [book("a", null), book("b", null, "graphed", "Beta Realm")] };
  await open();
  expect(books().getAllByRole("listitem")[0]).toHaveClass("list");
  expect(screen.queryByRole("complementary")).toBeNull();
  expect(screen.queryByRole("combobox", { name: "Sort by" })).toBeNull(); // on a phone the sort lives in the sheet
  await click(screen.getByRole("button", { name: "Filters" }));
  const sheet = screen.getByRole("dialog", { name: "Filter books" });
  expect(sheet).toHaveClass("sheet");
  expect(within(sheet).getByRole("combobox", { name: "Sort by" })).toBeInTheDocument();
  await click(within(sheet).getByRole("button", { name: /^Beta Realm/ }));
  expect(screen.getByRole("button", { name: "Filters (1)", hidden: true })).toBeTruthy();
  await click(within(sheet).getByRole("button", { name: /^Show results \(1\)/ }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(titles()).toEqual(["Book b"]);
  vi.unstubAllGlobals();
});

test("the sheet closes on Escape and gives focus back to the button that opened it", async () => {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: q.includes("max-width: 640px"), media: q, addEventListener() {}, removeEventListener() {} }));
  status = { gemini, books: [book("a", null)] };
  await open();
  const opener = screen.getByRole("button", { name: "Filters" });
  await act(async () => opener.focus());
  await click(opener);
  expect(screen.getByRole("dialog", { name: "Filter books" })).toBeInTheDocument();
  await act(async () => { document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })); });
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(opener).toHaveFocus();
  vi.unstubAllGlobals();
});

// --- the ⋯ menu ----------------------------------------------------------------------------------------------

test("the menu offers Read, Ask, Show in graph, Move and Delete, and each reports the book", async () => {
  status = { gemini, books: [book("a", job({ state: "done" }))] };
  const [onRead, onAsk, onGraph] = [vi.fn(), vi.fn(), vi.fn()];
  await show({ onRead, onAsk, onGraph });
  await click(screen.getByRole("button", { name: "Actions for Book a" }));
  expect(screen.getAllByRole("menuitem").map((i) => i.textContent)).toEqual(["Read", "Ask about this book", "Show in graph", "Move to world…", "Delete…"]);
  await click(screen.getByRole("menuitem", { name: "Read" }));
  expect(onRead).toHaveBeenCalledWith(expect.objectContaining({ id: "a" }));
  await choose("Book a", "Ask about this book");
  expect(onAsk).toHaveBeenCalledWith(expect.objectContaining({ id: "a" }));
  await choose("Book a", "Show in graph");
  expect(onGraph).toHaveBeenCalledWith(expect.objectContaining({ id: "a" }));
});

test("the menu works from the keyboard: arrows move, Escape closes and returns focus, Ask waits for a ready book", async () => {
  status = { gemini, books: [book("a", null, "chunked")] };
  const onAsk = vi.fn();
  await show({ onAsk });
  const trigger = screen.getByRole("button", { name: "Actions for Book a" });
  await click(trigger);
  const items = screen.getAllByRole("menuitem");
  expect(items[0]).toHaveFocus();
  const press = (key: string) => act(async () => { document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true })); });
  await press("ArrowDown");
  expect(items[1]).toHaveFocus();
  expect(items[1]).toHaveAttribute("aria-disabled", "true");
  await click(items[1]);
  expect(onAsk).not.toHaveBeenCalled();
  await press("End");
  expect(items.at(-1)).toHaveFocus();
  await press("Home");
  expect(items[0]).toHaveFocus();
  await press("ArrowUp");
  expect(items.at(-1)).toHaveFocus();
  await press("Escape");
  expect(screen.queryByRole("menu")).toBeNull();
  expect(trigger).toHaveFocus();
});

test("Move to world: pick an existing world, confirm, POST, then poll like Continue", async () => {
  status = { gemini, books: [book("a", null)] };
  await open();
  const gets = () => (fetch as ReturnType<typeof vi.fn>).mock.calls.filter((c) => c[0] === "/api/books").length;
  await choose("Book a", "Move to world…");
  const dialog = screen.getByRole("dialog", { name: "Move “Book a”" });
  const pick = within(dialog).getByRole("combobox", { name: "World to move Book a to" });
  expect(within(pick).queryByRole("option", { name: "Alpha Saga" })).toBeNull(); // its own world is not offered
  await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).selectOptions(pick, "Beta Realm");
  expect(within(dialog).getByText(/Move “Book a” to the world “Beta Realm”\?/)).toBeInTheDocument();
  expect(posts).toEqual([]);                       // nothing happens before the confirmation
  status = { gemini, books: [book("a", job({ stage: "remove", total: 1, done: 0 }))] };
  postReply = () => ({ status: 202, body: { started: true, world: { id: 2, name: "Beta Realm" } } });
  await click(within(dialog).getByRole("button", { name: "Confirm move" }));
  expect(sent.at(-1)).toEqual({ url: "/api/books/a/move", method: "POST", body: { world: 2, create: false } });
  const after = gets();
  expect(screen.getByText("Taking it out of the graph")).toBeInTheDocument();
  await tick(3000);
  expect(gets()).toBe(after + 1);
  status = { gemini, books: [book("a", job({ state: "done" }), "graphed", "Beta Realm")] };
  await tick(3000);
  const settled = gets();
  await tick(9000);
  expect(gets()).toBe(settled);
});

test("Move to world: a new world is created by the same request; Cancel sends nothing", async () => {
  status = { gemini, books: [book("a", null)] };
  await open();
  await choose("Book a", "Move to world…");
  await click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(sent).toEqual([]);
  await choose("Book a", "Move to world…");
  await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).selectOptions(screen.getByRole("combobox", { name: "World to move Book a to" }), "New world…");
  expect(screen.getByRole("button", { name: "Confirm move" })).toBeDisabled();       // a name is needed
  typeInto(screen.getByRole("textbox", { name: "New world name" }), "  Gamma Isles ");
  expect(screen.getByText(/to a new world named “Gamma Isles”\?/)).toBeInTheDocument();
  postReply = () => ({ status: 202, body: { started: true, world: { id: 3, name: "Gamma Isles" } } });
  await click(screen.getByRole("button", { name: "Confirm move" }));
  expect(sent.at(-1)).toEqual({ url: "/api/books/a/move", method: "POST", body: { world: "Gamma Isles", create: true } });
});

test("a refused move shows the server's message on the book; a book being processed cannot be moved or deleted", async () => {
  status = { gemini, books: [book("a", null), book("r", job({}), "ingested")] };
  postReply = () => ({ status: 409, body: { error: { code: "busy", message: "another book is being processed" } } });
  await open();
  await choose("Book a", "Move to world…");
  await click(screen.getByRole("button", { name: "Confirm move" }));
  expect(screen.getByText("another book is being processed")).toBeInTheDocument();
  await click(screen.getByRole("button", { name: "Actions for Book r" }));
  expect(screen.getByRole("menuitem", { name: "Move to world…" })).toHaveAttribute("aria-disabled", "true");
  expect(screen.getByRole("menuitem", { name: "Delete…" })).toHaveAttribute("aria-disabled", "true");
  expect(screen.getByRole("menuitem", { name: "Delete…" })).toHaveAttribute("title", LIBRARY.deleteBookBusy);
  vi.clearAllTimers();
});

test("a book is deleted only after a confirmation that names it and says it can't be undone", async () => {
  status = { gemini, books: [book("a", job({ state: "done" })), book("b", null)] };
  const changed = vi.fn();
  await show({ onChange: changed });
  await choose("Book a", "Delete…");
  expect(screen.getByRole("alertdialog")).toHaveTextContent(LIBRARY.deleteBookConfirm("Book a"));
  expect(sent).toEqual([]);
  await click(screen.getByRole("button", { name: "Cancel" }));
  expect(sent).toEqual([]);
  await choose("Book a", "Delete…");
  postReply = () => ({ status: 200, body: { deleted: true, book: { id: "a", title: "Book a" }, world: "Alpha Saga", world_removed: false } });
  status = { gemini, books: [book("b", null)] };
  await click(screen.getByRole("button", { name: LIBRARY.deleteBookConfirmButton }));
  expect(sent.at(-1)).toEqual({ url: "/api/books/a", method: "DELETE", body: undefined });
  expect(titles()).toEqual(["Book b"]);
  expect(changed).toHaveBeenCalledTimes(1);
});

test("a refused delete shows the reason on the book and keeps it", async () => {
  status = { gemini, books: [book("a", job({ state: "done" }))] };
  const changed = vi.fn();
  await show({ onChange: changed });
  postReply = () => ({ status: 409, body: { error: { code: "busy", message: "a book is being added or processed in your library; try again when it is done" } } });
  await choose("Book a", "Delete…");
  await click(screen.getByRole("button", { name: LIBRARY.deleteBookConfirmButton }));
  expect(screen.getByRole("alert")).toHaveTextContent("a book is being added or processed");
  expect(titles()).toEqual(["Book a"]);
  expect(changed).not.toHaveBeenCalled();
});

// --- worlds, managed in the column -----------------------------------------------------------------------------

test("create a world from the column", async () => {
  status = { gemini, books: [book("a", null)] };
  await open();
  await click(screen.getByRole("button", { name: "New world" }));
  postReply = () => ({ status: 201, body: { id: 5, name: "Gamma" } });
  typeInto(screen.getByRole("textbox", { name: "Name for the new world" }), "Gamma");
  await click(screen.getByRole("button", { name: "Create" }));
  expect(sent.at(-1)).toEqual({ url: "/api/worlds", method: "POST", body: { name: "Gamma" } });
  expect(screen.queryByRole("textbox", { name: "Name for the new world" })).toBeNull();
});

test("rename a world; a refusal keeps the form open and shows why", async () => {
  status = { gemini, books: [book("a", null)] };
  await open();
  await click(screen.getByRole("button", { name: "Manage world Alpha Saga" }));
  await click(screen.getByRole("menuitem", { name: "Rename" }));
  const input = screen.getByRole("textbox", { name: "New name for world Alpha Saga" });
  expect(input).toHaveValue("Alpha Saga");
  await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).clear(input);
  typeInto(input, "Beta Realm");
  postReply = () => ({ status: 409, body: { error: { code: "exists", message: "a world named 'Beta Realm' already exists" } } });
  await click(screen.getByRole("button", { name: "Save" }));
  expect(screen.getByText("a world named 'Beta Realm' already exists")).toBeInTheDocument();
  expect(input).toBeInTheDocument();
  fireEvent.change(input, { target: { value: "Alpha Lands" } });
  postReply = () => ({ status: 200, body: { id: 1, name: "Alpha Lands" } });
  await click(screen.getByRole("button", { name: "Save" }));
  expect(sent.at(-1)).toEqual({ url: "/api/worlds/1", method: "PATCH", body: { name: "Alpha Lands" } });
  expect(screen.queryByRole("textbox", { name: "New name for world Alpha Saga" })).toBeNull();
});

test("only an empty world can be deleted, after a confirmation, and the page is told", async () => {
  worlds = [worldRow(1, "Alpha Saga"), worldRow(3, "Empty Isle")];
  status = { gemini, books: [book("a", null)] };
  const changed = vi.fn();
  await show({ onChange: changed });
  await click(screen.getByRole("button", { name: "Manage world Alpha Saga" }));
  expect(screen.getByRole("menuitem", { name: "Delete…" })).toHaveAttribute("aria-disabled", "true");
  await click(screen.getByRole("menuitem", { name: "Rename" }));
  await click(screen.getByRole("button", { name: "Cancel" }));
  await click(screen.getByRole("button", { name: "Manage world Empty Isle" }));
  await click(screen.getByRole("menuitem", { name: "Delete…" }));
  expect(screen.getByRole("alertdialog")).toHaveTextContent("Delete the empty world “Empty Isle”?");
  expect(sent).toEqual([]);
  postReply = () => ({ status: 200, body: { deleted: true } });
  await click(screen.getByRole("button", { name: "Delete world" }));
  expect(sent.at(-1)).toEqual({ url: "/api/worlds/3", method: "DELETE", body: undefined });
  expect(changed).toHaveBeenCalledTimes(1);
});

// --- several books at once -------------------------------------------------------------------------------------

const selectMode = () => click(screen.getByRole("button", { name: "Select" }));

test("select mode: checkboxes pick books, the bar counts them, and Select all picks what is shown", async () => {
  status = { gemini, books: [book("a", null), book("b", null), book("c", null)] };
  await open();
  expect(screen.queryByRole("checkbox", { name: "Select Book a" })).toBeNull();
  await selectMode();
  await click(screen.getByRole("checkbox", { name: "Select Book a" }));
  expect(screen.getByRole("toolbar", { name: "Actions for the selected books" })).toHaveTextContent("1 book selected");
  await click(screen.getByRole("button", { name: "Select all" }));
  expect(screen.getByText("3 books selected")).toBeInTheDocument();
  await click(screen.getByRole("button", { name: "Select none" }));
  expect(screen.getByText("0 books selected")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Delete…" })).toBeDisabled();
});

test("bulk move: one confirmation for the set; the first book makes a new world and the others follow it", async () => {
  status = { gemini, books: [book("a", null), book("b", null)] };
  await open();
  await selectMode();
  await click(screen.getByRole("button", { name: "Select all" }));
  await click(screen.getByRole("button", { name: "Move to world…" }));
  const dialog = screen.getByRole("dialog", { name: "Move 2 books" });
  await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).selectOptions(within(dialog).getByRole("combobox"), "New world…");
  typeInto(within(dialog).getByRole("textbox", { name: "New world name" }), "Gamma");
  expect(within(dialog).getByText(/Move 2 books to a new world named “Gamma”\?/)).toBeInTheDocument();
  postReply = () => ({ status: 202, body: { started: true, world: { id: 9, name: "Gamma" } } });
  await click(within(dialog).getByRole("button", { name: "Confirm move" }));
  expect(sent.filter((s) => s.url.endsWith("/move")).map((s) => [s.url, s.body])).toEqual([
    ["/api/books/a/move", { world: "Gamma", create: true }], ["/api/books/b/move", { world: 9, create: false }]]);
  expect(screen.getByText("Moving 2 books.")).toBeInTheDocument();
  vi.clearAllTimers();
});

test("bulk delete: confirms with the count, skips a book being processed, and reports what it did", async () => {
  status = { gemini, books: [book("a", job({ state: "done" })), book("b", null), book("r", job({}), "ingested")] };
  const changed = vi.fn();
  await show({ onChange: changed });
  await selectMode();
  await click(screen.getByRole("button", { name: "Select all" }));
  await click(screen.getByRole("button", { name: "Delete…" }));
  const dialog = screen.getByRole("alertdialog", { name: "Delete 2 books?" });
  expect(dialog).toHaveTextContent("This can’t be undone. To have them back, you’d upload and process them again.");
  expect(dialog).toHaveTextContent("1 book is being processed and can’t be deleted yet.");
  expect(sent).toEqual([]);
  postReply = () => ({ status: 200, body: { deleted: true } });
  status = { gemini, books: [book("r", job({}), "ingested")] };
  await click(within(dialog).getByRole("button", { name: "Delete 2 books" }));
  expect(sent.map((s) => [s.method, s.url])).toEqual([["DELETE", "/api/books/a"], ["DELETE", "/api/books/b"]]);
  expect(screen.getByText("Deleted 2 books.")).toBeInTheDocument();
  expect(changed).toHaveBeenCalledTimes(1);
  vi.clearAllTimers();
});

test("bulk process starts the books one after another, the next when nothing is running", async () => {
  status = { gemini, books: [book("a", null, "chunked"), book("b", null, "chunked")] };
  await open();
  await selectMode();
  await click(screen.getByRole("button", { name: "Select all" }));
  status = { gemini, books: [book("a", job({}), "chunked"), book("b", null, "chunked")] };
  await click(screen.getByRole("button", { name: "Process" }));
  await act(async () => {});
  expect(posts).toEqual(["/api/books/a/continue"]);
  expect(screen.getByText("Waiting for the book before it")).toBeInTheDocument();
  status = { gemini, books: [book("a", job({ state: "done" })), book("b", null, "chunked")] };
  await tick(3000);
  await tick(3000);
  expect(posts).toEqual(["/api/books/a/continue", "/api/books/b/continue"]);
  vi.clearAllTimers();
});

// --- empty states ------------------------------------------------------------------------------------------------

test("no books: says so and offers Add book, which asks for the dialog; free classics when the server has them", async () => {
  status = { gemini, books: [] };
  worlds = [];
  const asked = vi.fn();
  window.addEventListener("lore-add-book", asked);
  await open();
  expect(screen.getByRole("heading", { name: "Your library is empty" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Browse free classics" })).toBeNull();
  await click(screen.getAllByRole("button", { name: "Add book" }).at(-1)!);
  expect(asked).toHaveBeenCalledTimes(1);
  window.removeEventListener("lore-add-book", asked);
});

test("no books, and the server offers free classics: an entry that opens the dialog on that tab", async () => {
  status = { gemini, books: [] };
  worlds = [];
  const f = fetch as unknown as ReturnType<typeof vi.fn>;
  const base = f.getMockImplementation()!;
  f.mockImplementation(async (url: string, init?: object) => (url === "/api/classics" ? { status: 200, ok: true, json: async () => ({ enabled: true }) } : base(url, init)));
  const asked = vi.fn((e: Event) => (e as CustomEvent).detail);
  window.addEventListener("lore-add-book", asked);
  await open();
  await click(screen.getByRole("button", { name: "Browse free classics" }));
  expect(asked.mock.results[0].value).toEqual({ tab: "classics" });
  window.removeEventListener("lore-add-book", asked);
});

test("the top Add book button asks for the dialog", async () => {
  status = { gemini, books: [book("a", null)] };
  const asked = vi.fn();
  window.addEventListener("lore-add-book", asked);
  await open();
  await click(screen.getByRole("button", { name: "Add book" }));
  expect(asked).toHaveBeenCalledTimes(1);
  window.removeEventListener("lore-add-book", asked);
});

test("a library with books of its own still offers the sample", async () => {
  status = { gemini, books: [book("a", null)], sample: true };
  await open();
  expect(screen.getByRole("button", { name: LIBRARY.addSample })).toBeInTheDocument();
});

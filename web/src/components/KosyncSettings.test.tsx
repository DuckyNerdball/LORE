import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { KOSYNC, KOSYNC_GUIDE } from "../messages";
import { KosyncSettings } from "./KosyncSettings";
import { typeInto } from "../testUtils";

// A fake server for /api/kosync (GET, PUT, DELETE), /api/kosync/test and /api/kosync/sync.
const empty = { configured: false, hosted: false, settings: null, last_sync_at: null, last_error: null, books: [] };
type Call = { url: string; method: string; body?: Record<string, unknown> };
function serve(opts: { test?: unknown; sync?: unknown; start?: unknown } = {}) {
  const calls: Call[] = [];
  let state = (opts.start ?? empty) as Record<string, unknown>;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    const body = init.body ? JSON.parse(init.body as string) : undefined;
    calls.push({ url, method, body });
    const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status });
    if (url === "/api/kosync/test") return json(opts.test ?? { ok: true });
    if (url === "/api/kosync/sync") return json(opts.sync ?? state);
    if (url === "/api/kosync" && method === "PUT") {
      state = { ...empty, configured: true, settings: { base_url: body.base_url, username: body.username, mode: body.mode,
        hash_method: body.hash_method, has_password: true },
        books: [{ id: "b1", title: "The Hound", world: "Holmes", status: "unchecked", percentage: null, device: null,
          checked_at: null, synced_at: null }] };
      return json(state);
    }
    if (url === "/api/kosync" && method === "DELETE") { state = empty; return json(state); }
    if (url === "/api/kosync") return json(state);
    return json({ error: { code: "not_found", message: "" } }, 404);
  }));
  return calls;
}
afterEach(() => { vi.unstubAllGlobals(); });

async function fill() {
  render(<KosyncSettings />);
  typeInto(await screen.findByLabelText(KOSYNC.addressLabel), "http://nas.lan:7200");
  typeInto(screen.getByLabelText(KOSYNC.userLabel), "ann");
  typeInto(screen.getByLabelText(KOSYNC.passwordLabel), "pw");
}

test("explains the same-file rule and that LORE only reads progress", async () => {
  serve();
  render(<KosyncSettings />);
  expect(await screen.findByText(KOSYNC.sameFile)).toBeInTheDocument();
  expect(screen.getByText(KOSYNC.lead)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: KOSYNC.syncNow })).toBeNull();  // not set up yet
});

test("tests the connection, then saves the settings", async () => {
  const calls = serve();
  await fill();
  await userEvent.selectOptions(screen.getByLabelText(KOSYNC.modeLabel), "cwa");
  await userEvent.click(screen.getByRole("button", { name: KOSYNC.test }));
  expect(await screen.findByText(KOSYNC.testOk)).toBeInTheDocument();
  expect(calls.find((c) => c.url === "/api/kosync/test")?.body).toEqual(
    { base_url: "http://nas.lan:7200", username: "ann", password: "pw", mode: "cwa", hash_method: "binary" });
  await userEvent.click(screen.getByRole("button", { name: KOSYNC.save }));
  expect(await screen.findByText(KOSYNC.saved)).toBeInTheDocument();
  expect(screen.getByLabelText(KOSYNC.passwordLabel)).toHaveValue("");  // never kept on the page
  expect(screen.getByText(KOSYNC.passwordKept)).toBeInTheDocument();
  expect(screen.getByText(KOSYNC.statuses.unchecked)).toBeInTheDocument();
});

test("a failed test says why in plain words", async () => {
  serve({ test: { ok: false, message: "The sync server refused the user name or password." } });
  await fill();
  await userEvent.click(screen.getByRole("button", { name: KOSYNC.test }));
  expect(await screen.findByRole("alert")).toHaveTextContent("refused the user name or password");
});

test("sync now shows what moved, when it last synced and each book's link", async () => {
  const now = new Date(Date.now() - 3 * 60 * 1000).toISOString();
  const start = { ...empty, configured: true, last_sync_at: null,
    settings: { base_url: "http://nas.lan:7200", username: "ann", mode: "standard", hash_method: "binary", has_password: true },
    books: [] };
  const synced = { ...start, last_sync_at: now, sync_error: null, moved: [{ id: "b1", title: "The Hound", state: "reading", chapter: 3 }],
    books: [
      { id: "b1", title: "The Hound", world: "Holmes", status: "linked", percentage: 0.42, device: "Kobo", checked_at: now, synced_at: now },
      { id: "b2", title: "Lost", world: "Holmes", status: "unhashable", percentage: null, device: null, checked_at: null, synced_at: null },
    ] };
  serve({ start, sync: synced });
  const onSynced = vi.fn();
  render(<KosyncSettings onSynced={onSynced} />);
  expect(await screen.findByText(KOSYNC.never)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: KOSYNC.syncNow }));
  expect(await screen.findByText(KOSYNC.moved(["The Hound"]))).toBeInTheDocument();
  expect(screen.getByTestId("kosync-last")).toHaveTextContent(/Last synced 3 minutes ago/);
  expect(screen.getByText(KOSYNC.statuses.linked)).toBeInTheDocument();
  expect(screen.getByText(KOSYNC.synced("42%", "Kobo").trim())).toBeInTheDocument();
  expect(screen.getByText(KOSYNC.statusHints.unhashable!)).toBeInTheDocument();
  expect(onSynced).toHaveBeenCalled();
});

test("the last sync's error is shown", async () => {
  serve({ start: { ...empty, configured: true, last_error: "Couldn't reach the sync server.",
    settings: { base_url: "https://s", username: "ann", mode: "standard", hash_method: "binary", has_password: true } } });
  render(<KosyncSettings />);
  expect(await screen.findByRole("alert")).toHaveTextContent(KOSYNC.lastError("Couldn't reach the sync server."));
});

test("a first-timer gets the KOReader steps open, and one click fills in KOReader's free server", async () => {
  serve();
  render(<KosyncSettings />);
  const guide = (await screen.findByText(KOSYNC_GUIDE.toggle)).closest("details")!;
  expect(guide.open).toBe(true);
  const steps = screen.getByRole("list", { name: KOSYNC_GUIDE.stepsLabel });
  expect(steps.querySelectorAll("li")).toHaveLength(6);
  expect(screen.getByText(KOSYNC_GUIDE.register)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /The full guide/ })).toHaveAttribute("href", KOSYNC_GUIDE.fullUrl);
  await userEvent.click(screen.getByRole("button", { name: KOSYNC.useDefault }));
  expect(screen.getByLabelText(KOSYNC.addressLabel)).toHaveValue("https://sync.koreader.rocks");
  expect(screen.queryByRole("button", { name: KOSYNC.useDefault })).not.toBeInTheDocument();
});

test("once sync is set up, the guide is folded away", async () => {
  serve({ start: { ...empty, configured: true, settings: { base_url: "https://sync.koreader.rocks", username: "ann",
    mode: "standard", hash_method: "binary", has_password: true } } });
  render(<KosyncSettings />);
  const guide = (await screen.findByText(KOSYNC_GUIDE.toggle)).closest("details")!;
  expect(guide.open).toBe(false);
});

test("the niche options wait behind a fold, which opens by itself for a saved non-default setup", async () => {
  serve();
  const { unmount } = render(<KosyncSettings />);
  const fold = (await screen.findByText(KOSYNC.advanced)).closest("details")!;
  expect(fold.open).toBe(false);
  expect(fold).toContainElement(screen.getByLabelText(KOSYNC.modeLabel));
  unmount();
  serve({ start: { ...empty, configured: true, settings: { base_url: "https://cwa.example.com/kosync", username: "ann",
    mode: "cwa", hash_method: "binary", has_password: true } } });
  render(<KosyncSettings />);
  expect((await screen.findByText(KOSYNC.advanced)).closest("details")!.open).toBe(true);
});

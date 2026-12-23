import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { OFFER, LOCAL_MODEL, ONBOARD } from "../messages";
import { DUE_PAGES, dismissOffer, offerDue, recordOpen, recordPage, resetOpened, SetUpContext, type OfferBook } from "../offer";
import type { LibraryBook } from "../types";
import { ProcessFlow } from "./ProcessFlow";
import { ProcessOffer, type OfferContextName } from "./ProcessOffer";
import { ReaderOffer } from "./ReaderOffer";

const book: OfferBook = { id: "b1", title: "Dracula" };
const unstarted: LibraryBook = { id: "b1", title: "Dracula", author: null, status: "chunked", world: "Dracula",
  series: null, series_index: null, job: null };

beforeEach(() => { localStorage.clear(); resetOpened(); });
afterEach(() => vi.unstubAllGlobals());

const offer = (context: OfferContextName, about: OfferBook | null = book) => {
  const setUp = vi.fn();
  render(<SetUpContext.Provider value={setUp}><ProcessOffer context={context} book={about} /></SetUpContext.Provider>);
  return setUp;
};

test.each([["read", OFFER.read], ["explore", OFFER.explore], ["chat", OFFER.chat("Dracula")], ["select", OFFER.select]] as const)(
  "the %s offer says what setting up gives and opens the flow for the book", async (context, text) => {
    const setUp = offer(context);
    expect(screen.getByText(text)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: OFFER.setUp }));
    expect(setUp).toHaveBeenCalledWith(book);
    // Only the card under the reader's bar can be put away.
    expect(screen.queryByRole("button", { name: OFFER.notNow }) !== null).toBe(context === "read");
  });

test("the explore offer shows an example graph; the Library's is the card's Process button", async () => {
  offer("explore");
  expect(screen.getByRole("img", { name: OFFER.exampleGraph })).toBeInTheDocument();
  const setUp = offer("library");
  await userEvent.click(screen.getByRole("button", { name: `${OFFER.process} Dracula` }));
  expect(setUp).toHaveBeenCalledWith(book);
});

test("a book already set up, or none, only asks for a key", () => {
  offer("chat", { ...book, processed: true });
  expect(screen.getByText(OFFER.askNeedsKey)).toBeInTheDocument();
  offer("chat", null);
  expect(screen.getByText(OFFER.askAnyNeedsKey)).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: OFFER.addKey })).toHaveLength(2);
});

test("the card is never due on the first opening: a second one, or enough pages read, brings it", () => {
  recordOpen("b1");
  recordOpen("b1"); // the same visit
  expect(offerDue("b1")).toBe(false);
  resetOpened();
  recordOpen("b1");
  expect(offerDue("b1")).toBe(true);
  recordOpen("b2");
  for (let i = 1; i < DUE_PAGES; i++) recordPage("b2");
  expect(offerDue("b2")).toBe(false);
  recordPage("b2");
  expect(offerDue("b2")).toBe(true);
});

test("Not now puts the card away for a week; Don't suggest, for good", () => {
  for (const id of ["a", "b"]) for (let i = 0; i < DUE_PAGES; i++) recordPage(id);
  dismissOffer("a", false);
  dismissOffer("b", true);
  const week = 7 * 24 * 60 * 60 * 1000;
  expect(offerDue("a", Date.now() + week - 60_000)).toBe(false);
  expect(offerDue("a", Date.now() + week + 60_000)).toBe(true);
  expect(offerDue("b", Date.now() + 100 * week)).toBe(false);
});

test("under the reader's bar: nothing at first, the card after enough turns, gone once put away", async () => {
  const { rerender } = render(<ReaderOffer book={unstarted} page={0} />);
  expect(screen.queryByText(OFFER.read)).toBeNull();
  for (let page = 1; page <= DUE_PAGES; page++) rerender(<ReaderOffer book={unstarted} page={page} />);
  expect(screen.getByText(OFFER.read)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: OFFER.never }));
  expect(screen.queryByText(OFFER.read)).toBeNull();
});

test("under the reader's bar a book being set up shows how far it is, and a refused key asks to check it", () => {
  const job = { stage: "extract", state: "running" as const, done: 2, total: 4, stopped_reason: null, resumable_at: null,
    can_continue: false, continue_reason: "" };
  const { rerender } = render(<ReaderOffer book={{ ...unstarted, job }} page={0} />);
  expect(screen.getByRole("status")).toHaveTextContent("50%");
  rerender(<ReaderOffer book={{ ...unstarted, job: { ...job, state: "waiting_key" } }} page={0} />);
  expect(screen.getByRole("status")).toHaveTextContent("Paused: check your AI key");
});

// The flow: provider (when there is none), the estimate, Start.
function serve(prefs: object[]) {
  const calls: [string, string, string?][] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    calls.push([url, method, init.body as string | undefined]);
    const reply = (body: object, status = 200) => new Response(JSON.stringify(body), { status });
    if (url === "/api/prefs") return reply(method === "GET" && prefs.length > 1 ? prefs.shift()! : prefs[0]);
    if (url === "/api/books/b1/estimate") return reply({ requests: 120, seconds: 480, per_day: 1000, mode: "free", provider: "gemini",
      estimated_cost_usd: null, needs_confirm: false, is_estimate: true });
    if (url === "/api/books/b1/continue") return reply({ started: true }, 202);
    if (url === "/api/me/key") return reply({ present: true, last4: "e123", check: "ok", last_error: null });
    return reply({});
  }));
  return calls;
}

test("with a model already there the flow goes to the estimate; Start starts and asks once about later books", async () => {
  const calls = serve([{ provider: "ready", auto_process: false, asked: false }]);
  const onClose = vi.fn(), onStarted = vi.fn();
  render(<ProcessFlow book={book} onClose={onClose} onStarted={onStarted} />);
  expect(await screen.findByText(/About 120 requests: roughly .*Gemini's free tier \(1,000 a day\)/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("checkbox", { name: OFFER.future }));
  await userEvent.click(screen.getByRole("button", { name: OFFER.start }));
  await waitFor(() => expect(onClose).toHaveBeenCalled());
  expect(onStarted).toHaveBeenCalledWith(book);
  expect(calls.find((c) => c[1] === "PUT")).toEqual(["/api/prefs", "PUT", JSON.stringify({ auto_process: true })]);
  expect(calls.some((c) => c[0] === "/api/books/b1/continue")).toBe(true);
});

test("a reader who has chosen is not asked again", async () => {
  const calls = serve([{ provider: "ready", auto_process: false, asked: true }]);
  const onClose = vi.fn();
  render(<ProcessFlow book={book} onClose={onClose} onStarted={() => {}} />);
  await screen.findByText(/About 120 requests/);
  expect(screen.queryByRole("checkbox")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: OFFER.start }));
  await waitFor(() => expect(onClose).toHaveBeenCalled());
  expect(calls.some((c) => c[1] === "PUT")).toBe(false);
});

test("with no provider the two steps come first, then the estimate; nothing starts by itself", async () => {
  document.head.innerHTML = '<meta name="lore-multi" content="1">';
  const calls = serve([{ provider: "missing", auto_process: false, asked: false }, { provider: "ready", auto_process: false, asked: false }]);
  render(<ProcessFlow book={book} onClose={() => {}} onStarted={() => {}} />);
  await userEvent.click(await screen.findByRole("button", { name: "Continue" }));
  await userEvent.type(screen.getByLabelText(/API key$/), "AIzaFAKEfakeFAKEfakeFAKEfakeFAKEfake123");
  await userEvent.click(screen.getByRole("button", { name: "Check and continue" }));
  await userEvent.click(await screen.findByRole("button", { name: "Continue" }));
  expect(await screen.findByRole("button", { name: OFFER.start })).toBeInTheDocument();
  expect(calls.some((c) => c[0] === "/api/books/b1/continue")).toBe(false);
  document.head.innerHTML = "";
});

test("a local server that does not answer gets the provider step and says where, not an estimate", async () => {
  const calls = serve([{ provider: "unreachable", server: "ollama", address: "http://localhost:11434", auto_process: false, asked: false }]);
  render(<ProcessFlow book={book} onClose={() => {}} onStarted={() => {}} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Ollama isn\u2019t running at http://localhost:11434: start it, or choose another provider.");
  expect(screen.queryByRole("button", { name: OFFER.start })).toBeNull();
  expect(calls.some((c) => c[0] === "/api/books/b1/estimate")).toBe(false);
  expect(screen.getByRole("button", { name: LOCAL_MODEL.tryAgain })).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: ONBOARD.anotherProvider }));
  expect(screen.getAllByRole("radio")).toHaveLength(4);
});

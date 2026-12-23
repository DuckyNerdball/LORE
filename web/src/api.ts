import type { ClassicFetchState, ClassicFetching, ClassicsResults, ClassicsStatus, UploadError, UploadResult, NewPerson, PasswordLink, ServerProvider, ServerProviderId, SignedIn, AdminEvent, LocalModelList, LocalModelState, LocalModelTest, SampleAdded, AdminReport, AdminUser, ApiError, TraceRecord, AskEvent, AuthProviders, KeySaved, KeyStatus, Me, ProcessEstimate, Prefs, ProviderId, ProvidersState, UsageSummary, NewInvite, UsageToday, WaitlistEntry, Depth, Book, EdgeDetail, EntityCardData, KosyncBody, KosyncState,
  AskContext, BookChapters, SyncedPlace, BookDeleted, ChapterText, EntityIntro, EntityKind, EntityProfile, LibraryStatus, McpInfo, McpCheck, McpConnection, McpHosted, McpToken, McpTokenMade, ConsentInfo, DeviceSession, MoveResult, PassageText, PathResult, Quota, ReadingPositionBody, ReadingPositionData, Relations,
  SearchHit, SubgraphData, Timeline, World, WorldRef } from "./types";

export function parseSse(buffer: string): { events: AskEvent[]; rest: string } {
  const events: AskEvent[] = [];
  const normalized = buffer.replace(/\r\n?/g, "\n");
  const blocks = normalized.split("\n\n");
  const rest = blocks.pop() ?? "";
  for (const block of blocks) {
    let type = "message";
    let data = "";
    for (const line of block.split("\n")) {
      if (line.startsWith("event: ")) type = line.slice(7);
      else if (line.startsWith("data: ")) data += line.slice(6);
    }
    if (data) events.push({ type, ...JSON.parse(data) } as AskEvent);
  }
  return { events, rest };
}

export { CSRF_COOKIE, csrfHeaders } from "./csrf";
import { csrfHeaders } from "./csrf";

const errorEvent = (code: string, message: string): AskEvent => ({ type: "error", t: 0, error: { code, message } });

export { onKeyProblem, reportKeyProblem, type KeyProblem } from "./keyProblem";
import { reportKeyProblem } from "./keyProblem";

// `world`: a world id as a string, or "all" (the same value the graph calls take).
// `depth`: auto, deep or focused; left out of the body when not given.
// `chatId`: the chat this question follows up; the server loads that chat's earlier turns itself (never sent from here).
// `spoilers`: this one question ignores the reading progress (`?spoilers=1`), as the ask box's override asks.
// `context`: a passage the reader selected (the quote and where it is); the server puts it in front of the question.
export async function* streamAsk(question: string, signal: AbortSignal, world?: string, depth?: Depth, chatId?: string, spoilers?: boolean, context?: AskContext): AsyncGenerator<AskEvent> {
  let response: Response;
  try {
    response = await fetch(spoilers ? "/api/ask?spoilers=1" : "/api/ask", {
      method: "POST", signal,
      headers: { "Content-Type": "application/json", Accept: "text/event-stream", ...csrfHeaders() },
      body: JSON.stringify({ question, ...(world ? { world } : {}), ...(depth ? { depth } : {}), ...(chatId ? { chat_id: chatId } : {}), ...(context ? { context } : {}) }),
    });
  } catch {
    if (signal.aborted) return;
    yield errorEvent("unreachable", "");
    return;
  }
  if (!response.ok || !response.body) {
    if (signedOut(response)) { yield errorEvent("unauthorized", ""); return; }
    let message = "";
    let code = response.status === 403 ? "forbidden" : "bad_request";
    let requestId: string | undefined;
    try {
      const body = await response.json();
      message = body.detail ?? "";
      requestId = body.error?.request_id;
      if (response.status === 404 && body.error?.code === "not_found") code = "chat_not_found";  // the chat followed up is gone
      // A limit (429: rate_limited, or busy while another question runs) says so in its own words.
      else if (response.status === 429 && body.error?.code) { code = body.error.code; message = body.error.message ?? ""; }
    } catch { /* not JSON */ }
    const event = errorEvent(code, String(message));
    if (requestId && event.type === "error") event.error.request_id = requestId;
    yield event;
    return;
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  let finished = false;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      const parsed = parseSse(buffer + value);
      buffer = parsed.rest;
      for (const e of parsed.events) {
        if (e.type === "answer" || e.type === "error" || e.type === "stopped") finished = true;
        yield e;
      }
    }
  } catch {
    if (signal.aborted) return;
  }
  if (!finished && !signal.aborted) yield errorEvent("interrupted", "");
}

// Stop: asks the server to cancel the question (no further model calls), as well as the page aborting its stream,
// because a proxy (Cloudflare Tunnel) may not tell the server the stream was dropped. Best effort: a question already
// over (or not this user's) is a 404, and nothing here waits on it.
export async function cancelAsk(requestId: string): Promise<boolean> {
  try {
    const r = await fetch(`/api/ask/${encodeURIComponent(requestId)}/cancel`, {
      method: "POST", keepalive: true, headers: { Accept: "application/json", ...csrfHeaders() } });
    return r.ok;
  } catch {
    return false;
  }
}

// Where the browser goes when the server says the session is over (multi-user mode only). A seam for tests.
export const nav = { to: (path: string) => window.location.assign(path) };
const multiUser = () => document.querySelector('meta[name="lore-multi"]')?.getAttribute("content") === "1";
// A 401 means the session ended: go and sign in again. Local mode never sees one.
function signedOut(r: Response): boolean {
  if (r.status !== 401 || !multiUser()) return false;
  nav.to("/signin");
  return true;
}

// `strict` (the sign-in and admin calls): any non-2xx answer without an {error} body becomes {error: {code: "http_<status>"}},
// so a bare 403 {"detail": ...} from the server is an error here, never mistaken for data.
async function readJson<T>(r: Response, strict: boolean): Promise<T | { error: ApiError }> {
  if (signedOut(r)) return { error: { code: "unauthorized", message: "" } };
  let body: unknown;
  try { body = await r.json(); } catch { if (strict && !r.ok) return { error: { code: `http_${r.status}`, message: "" } }; throw new Error("not JSON"); }
  if (strict && !r.ok && !isError(body)) {
    const detail = (body as { detail?: unknown } | null)?.detail;
    return { error: { code: `http_${r.status}`, message: typeof detail === "string" ? detail : "" } };
  }
  return body as T | { error: ApiError };
}

export async function getJson<T>(path: string, strict = false): Promise<T | { error: ApiError }> {
  try {
    return await readJson<T>(await fetch(path, { headers: { Accept: "application/json" } }), strict);
  } catch {
    return { error: { code: "unreachable", message: "" } };
  }
}

export const isError = (x: unknown): x is { error: ApiError } =>
  typeof x === "object" && x !== null && "error" in x;

// Starts or resumes a book's processing. 202 gives {started: true}; 409 gives {error: {code, message}}.
export async function postContinue(id: string): Promise<{ started: true } | { error: ApiError }> {
  try {
    const r = await fetch(`/api/books/${encodeURIComponent(id)}/continue`, { method: "POST", headers: { Accept: "application/json", ...csrfHeaders() } });
    if (r.status === 404) return { error: { code: "not_found", message: "" } };
    if (signedOut(r)) return { error: { code: "unauthorized", message: "" } };
    const body = (await r.json()) as { started: true } | { error: ApiError };
    if (isError(body)) reportKeyProblem(body.error.code);
    return body;
  } catch {
    return { error: { code: "unreachable", message: "" } };
  }
}

const withWorld = (path: string, world?: string) =>
  world ? `${path}${path.includes("?") ? "&" : "?"}world=${encodeURIComponent(world)}` : path;

async function sendJson<T>(method: string, path: string, body?: object, strict = false, keepalive = false): Promise<T | { error: ApiError }> {
  try {
    const r = await fetch(path, { method, headers: { Accept: "application/json", ...(body ? { "Content-Type": "application/json" } : {}), ...(method === "GET" ? {} : csrfHeaders()) },
      body: body ? JSON.stringify(body) : undefined, keepalive });
    const out = await readJson<T>(r, strict);
    // A move answers key_required too; the key routes themselves do not route (their screen is already open).
    if (isError(out) && !path.startsWith("/api/me/key")) reportKeyProblem(out.error.code);
    return out;
  } catch {
    return { error: { code: "unreachable", message: "" } };
  }
}

export const api = {
  books: () => getJson<LibraryStatus>("/api/books"),
  // What adding a book does (auto-process), and whether there is a model to process and ask with.
  prefs: () => getJson<Prefs>("/api/prefs", true),
  setAutoProcess: (on: boolean) => sendJson<Prefs>("PUT", "/api/prefs", { auto_process: on }, true),
  // The requests and time processing a book should take, before it is started.
  estimate: (bookId: string) => getJson<ProcessEstimate>(`/api/books/${encodeURIComponent(bookId)}/estimate`, true),
  continueBook: postContinue,
  // The reader's shelf: every book, those not started marked (they stay out of answers and the graph).
  library: (world?: string) => getJson<{ books: Book[]; note: string | null }>(withWorld("/api/library?unread=true", world)),
  entity: (id: string, world?: string) => getJson<EntityCardData>(withWorld(`/api/entity?id=${encodeURIComponent(id)}`, world)),
  entities: (ids: string[], world?: string) => getJson<{ entities: EntityKind[] }>(withWorld(`/api/entities?ids=${encodeURIComponent(ids.join(","))}`, world)),
  subgraph: (id: string, world?: string) => getJson<SubgraphData>(withWorld(`/api/subgraph?id=${encodeURIComponent(id)}&depth=1`, world)),
  overview: (world?: string) => getJson<SubgraphData>(withWorld("/api/overview?limit=40", world)),
  worlds: () => getJson<World[]>("/api/worlds"),
  // The graph explorer's reads: stored data only, no model calls.
  profile: (id: string, world?: string) => getJson<EntityProfile>(withWorld(`/api/entity/${encodeURIComponent(id)}/profile`, world)),
  // The one explorer read that may spend a request: the spoiler-safe intro under a reading position (cached).
  intro: (id: string, world?: string) => getJson<EntityIntro>(withWorld(`/api/entity/${encodeURIComponent(id)}/intro`, world)),
  timeline: (id: string, world?: string) => getJson<Timeline>(withWorld(`/api/entity/${encodeURIComponent(id)}/timeline`, world)),
  relations: (id: string, world?: string) => getJson<Relations>(withWorld(`/api/entity/${encodeURIComponent(id)}/relations`, world)),
  edge: (a: string, b: string, world?: string) =>
    getJson<EdgeDetail>(withWorld(`/api/edge?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`, world)),
  search: (q: string, world?: string, limit = 8) =>
    getJson<{ results: SearchHit[] }>(withWorld(`/api/search?q=${encodeURIComponent(q)}&limit=${limit}`, world)),
  path: (a: string, b: string, world?: string) =>
    getJson<PathResult>(withWorld(`/api/path?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}&max=4`, world)),
  // The reader: a book's story chapters, and one chapter's text (by its raw section number) in reading order.
  chapters: (bookId: string) => getJson<BookChapters>(`/api/books/${encodeURIComponent(bookId)}/chapters`),
  // KOReader sync: the place on the server (the pull runs on the server first), and the reader's place to push.
  syncedPlace: (bookId: string) => getJson<SyncedPlace>(`/api/books/${encodeURIComponent(bookId)}/kosync`),
  // `keepalive`: the push of a reader who is leaving the page is still sent. `timestamp`: the sync server's clock for it.
  pushPlace: (bookId: string, seq: number, frac: number, keepalive = false) =>
    sendJson<{ linked: boolean; pushed?: boolean; timestamp?: number }>("PUT", `/api/books/${encodeURIComponent(bookId)}/kosync`, { seq, frac }, false, keepalive),
  chapter: (bookId: string, seq: number) => getJson<ChapterText>(`/api/books/${encodeURIComponent(bookId)}/chapters/${seq}`),
  passage: (chunkId: string, world?: string) => getJson<PassageText>(withWorld(`/api/passage/${encodeURIComponent(chunkId)}`, world)),
  // A world given by name with `create` is made first; 202 starts the move job, 200 {started:false} means already there.
  moveBook: (id: string, world: string | number, create = false) =>
    sendJson<MoveResult>("POST", `/api/books/${encodeURIComponent(id)}/move`, { world, create }),
  // Free classics: the catalogue's state and languages, a search, and adding one (an upload's reply, or its refusal).
  classics: () => getJson<ClassicsStatus>("/api/classics"),
  searchClassics: (q: string, lang = "") =>
    getJson<ClassicsResults>(`/api/classics/search?q=${encodeURIComponent(q)}${lang ? `&lang=${encodeURIComponent(lang)}` : ""}`),
  addClassic: (id: number, world: string) =>
    sendJson<UploadResult>("POST", "/api/classics/add", { id, ...(world ? { world } : {}) }) as Promise<UploadResult | UploadError | ClassicFetching>,
  classicFetch: (id: number) => getJson<ClassicFetchState>(`/api/classics/fetch/${id}`),
  // An empty library only: copies the server's ready-made sample book in (201), or 409 once it has a book.
  addSample: () => sendJson<SampleAdded>("POST", "/api/library/sample"),
  createWorld: (name: string) => sendJson<WorldRef>("POST", "/api/worlds", { name }),
  renameWorld: (id: number, name: string) => sendJson<WorldRef>("PATCH", `/api/worlds/${id}`, { name }),
  deleteWorld: (id: number) => sendJson<{ deleted: true }>("DELETE", `/api/worlds/${id}`),
  // The book and everything built from it; 409 while it is processed (or another book is being processed or added).
  deleteBook: (id: string) => sendJson<BookDeleted>("DELETE", `/api/books/${encodeURIComponent(id)}`),
  // The world's reading position (stored on the server); every read above and every question applies it by default.
  readingPosition: (world: string) => getJson<ReadingPositionData>(withWorld("/api/reading-position", world)),
  setReadingPosition: (world: string, body: ReadingPositionBody) =>
    sendJson<ReadingPositionData>("PUT", withWorld("/api/reading-position", world), body),
  quota: () => getJson<Quota>("/api/quota"),
  mcp: () => getJson<McpInfo>("/api/mcp"),
  // Local mode: builds the MCP server as `lore mcp` would and lists its tools; multi mode: the hosted server's tools.
  mcpCheck: () => getJson<McpCheck>("/api/mcp/check"),
  // Multi mode: the hosted endpoint's address, and the user's MCP access tokens (session only; shown once when made).
  mcpHosted: () => getJson<McpHosted>("/api/mcp", true),
  mcpTokens: () => getJson<{ tokens: McpToken[]; max_tokens: number }>("/api/me/mcp-tokens", true),
  createMcpToken: (name: string) => sendJson<McpTokenMade>("POST", "/api/me/mcp-tokens", { name }, true),
  revokeMcpToken: (id: string) => sendJson<{ revoked: true }>("DELETE", `/api/me/mcp-tokens/${encodeURIComponent(id)}`, undefined, true),
  // Apps connected through OAuth (claude.ai custom connectors and the like); disconnecting ends every token they hold.
  mcpConnections: () => getJson<{ connections: McpConnection[] }>("/api/me/mcp-connections", true),
  disconnectMcp: (id: string) => sendJson<{ revoked: true }>("DELETE", `/api/me/mcp-connections/${encodeURIComponent(id)}`, undefined, true),
  // The consent page: what the request asks for, and the reader's answer ({redirect}: where to send the browser).
  consent: (req: string) => getJson<ConsentInfo>(`/api/oauth/consent?req=${encodeURIComponent(req)}`, true),
  decideConsent: (req: string, approve: boolean) => sendJson<{ redirect: string }>("POST", "/api/oauth/consent", { req, approve }, true),
  settings: () => getJson<{ show_internals: boolean }>("/api/settings"),
};

// Sign-in, the waitlist and the admin page (multi-user mode). The server answers a failed call with
// {error: {code, message}}; `isError` tells them apart.
export const authApi = {
  providers: () => getJson<AuthProviders>("/auth/providers", true),
  // Always 202 {sent: true} for a well-formed address, whether or not it has an account.
  requestLink: (email: string, invite?: string) =>
    sendJson<{ sent: true }>("POST", "/auth/email", { email, ...(invite ? { invite } : {}) }, true),
  logout: () => sendJson<{ ok: true }>("POST", "/auth/logout", {}, true),
  me: () => getJson<Me>("/api/me", true),
  // Always 202. `website` is the honeypot: the form leaves it empty.
  joinWaitlist: (email: string, reading: string, consent: boolean, website = "") =>
    sendJson<{ ok: true }>("POST", "/api/waitlist", { email, reading, consent, website }, true),
  // Deletes the account and everything in it; `confirm` is the user's own email, typed.
  deleteMe: (confirm: string) => sendJson<{ deleted: true }>("POST", "/api/me/delete", { confirm }, true),
  // Signed-in devices: this user's live sessions; revoke one (never this device: that is Sign out), or all the others.
  sessions: () => getJson<{ sessions: DeviceSession[] }>("/api/me/sessions", true),
  revokeSession: (id: string) => sendJson<{ revoked: number }>("DELETE", `/api/me/sessions/${encodeURIComponent(id)}`, undefined, true),
  signOutOthers: () => sendJson<{ revoked: number }>("POST", "/api/me/sessions/sign-out-others", {}, true),
  // Download my data: a zip of this user's chats and their books' metadata (never keys).
  exportData: exportData,
};

async function exportData(): Promise<{ blob: Blob; filename: string } | { error: ApiError }> {
  try {
    const r = await fetch("/api/me/export", { method: "POST", headers: { Accept: "application/zip", ...csrfHeaders() } });
    if (!r.ok) {
      if (signedOut(r)) return { error: { code: "unauthorized", message: "" } };
      return { error: { code: `http_${r.status}`, message: "" } };
    }
    const named = /filename="([^"]+)"/.exec(r.headers.get("content-disposition") ?? "");
    return { blob: await r.blob(), filename: named?.[1] ?? "lore-data.zip" };
  } catch {
    return { error: { code: "unreachable", message: "" } };
  }
}

// The signed-in user's own model-provider keys (multi-user mode): Gemini, Claude (anthropic) or OpenAI. `get` is the
// active provider's key. The server never sends a key back, only its last four characters.
export const keyApi = {
  get: () => getJson<KeyStatus>("/api/me/key", true),
  save: (key: string, provider?: ProviderId) =>
    sendJson<KeySaved>("PUT", "/api/me/key", provider ? { provider, key } : { key }, true),
  remove: (provider?: ProviderId) =>
    sendJson<{ deleted: boolean }>("DELETE", provider ? `/api/me/key?provider=${provider}` : "/api/me/key", undefined, true),
  usage: () => getJson<UsageToday>("/api/me/usage", true),
  providers: () => getJson<ProvidersState>("/api/me/providers", true),
  // Switch the active provider, and/or its model (and an optional cheaper model for the short steps).
  choose: (provider: ProviderId, model?: string | null, fastModel?: string | null) =>
    sendJson<ProvidersState>("PUT", "/api/me/provider",
      { provider, ...(model ? { model } : {}), ...(fastModel !== undefined ? { fast_model: fastModel ?? "" } : {}) }, true),
  // "I'm on a paid Gemini plan": on the user's Gemini key; never switches the active provider.
  setGeminiPaid: (paid: boolean) => sendJson<ProvidersState>("PUT", "/api/me/provider", { gemini_paid: paid }, true),
  setTokenCap: (cap: number | null) => sendJson<UsageSummary>("PUT", "/api/me/token-cap", { cap }, true),
};

/** Where keys are connected and models picked: the signed-in user's account, or this computer in local mode. */
export type KeyStore = Pick<typeof keyApi, "save" | "providers" | "choose">;

// Local mode only: Gemini, Claude or OpenAI (lore/web/local_providers.py). An empty key: use the one already there.
export const localKeyApi: KeyStore = {
  save: (key: string, provider?: ProviderId) =>
    sendJson<KeySaved>("PUT", "/api/local-providers/key", { provider, ...(key ? { key } : {}) }, true),
  providers: () => getJson<ProvidersState>("/api/local-providers", true),
  choose: (provider: ProviderId, model?: string | null, fastModel?: string | null) =>
    sendJson<ProvidersState>("PUT", "/api/local-providers/model",
      { provider, ...(model ? { model } : {}), ...(fastModel !== undefined ? { fast_model: fastModel ?? "" } : {}) }, true),
};

// Reading progress sync from KOReader (lore/web/kosync.py): the sync server's settings (never the password back),
// Test connection, and Sync now. Pull only.
export const kosyncApi = {
  get: () => getJson<KosyncState>("/api/kosync", true),
  save: (body: KosyncBody) => sendJson<KosyncState>("PUT", "/api/kosync", body, true),
  remove: () => sendJson<KosyncState>("DELETE", "/api/kosync", undefined, true),
  test: (body: KosyncBody) => sendJson<{ ok: boolean; message?: string }>("POST", "/api/kosync/test", body, true),
  sync: () => sendJson<KosyncState>("POST", "/api/kosync/sync", {}, true),
};

// Local mode only: a self-hosted model chosen in Settings (lore/web/local_model.py).
export const localModelApi = {
  get: () => getJson<LocalModelState>("/api/local-model", true),
  models: (body: { base_url: string; key?: string }) => sendJson<LocalModelList>("POST", "/api/local-model/models", body, true),
  test: (body: { base_url: string; model: string; key?: string; reasoning?: string }) =>
    sendJson<LocalModelTest>("POST", "/api/local-model/test", body, true),
  save: (body: { base_url: string; model: string; key?: string; clear_key?: boolean; reasoning?: string }) =>
    sendJson<LocalModelState>("PUT", "/api/local-model", body, true),
  remove: () => sendJson<LocalModelState>("DELETE", "/api/local-model", undefined, true),
};

export const adminApi = {
  waitlist: () => getJson<{ entries: WaitlistEntry[] }>("/api/admin/waitlist", true),
  approve: (id: number) => sendJson<{ invited: true; entry: WaitlistEntry }>("POST", `/api/admin/waitlist/${id}/approve`, {}, true),
  decline: (id: number) => sendJson<{ declined: true; entry: WaitlistEntry }>("POST", `/api/admin/waitlist/${id}/decline`, {}, true),
  createInvite: (days: number) => sendJson<NewInvite>("POST", "/api/admin/invites", { days }, true),
  users: () => getJson<{ users: AdminUser[] }>("/api/admin/users", true),
  reports: () => getJson<{ reports: AdminReport[] }>("/api/admin/reports", true),
  resolveReport: (id: number) => sendJson<{ report: AdminReport }>("POST", `/api/admin/reports/${id}/resolve`, {}, true),
  trace: (requestId: string) => getJson<TraceRecord>(`/api/admin/traces/${encodeURIComponent(requestId)}`, true),
  disable: (id: string) => sendJson<{ user: { status: string } }>("POST", `/api/admin/users/${encodeURIComponent(id)}/disable`, {}, true),
  enable: (id: string) => sendJson<{ user: { status: string } }>("POST", `/api/admin/users/${encodeURIComponent(id)}/enable`, {}, true),
  revokeSessions: (id: string) => sendJson<{ revoked: number }>("POST", `/api/admin/users/${encodeURIComponent(id)}/revoke-sessions`, {}, true),
  deleteUser: (id: string) => sendJson<{ deleted: true }>("DELETE", `/api/admin/users/${encodeURIComponent(id)}`, undefined, true),
  events: () => getJson<{ events: AdminEvent[] }>("/api/admin/events", true),
};

// Self-host mode (lore/auth/selfhost.py): first-run setup, password sign-in, set-password links, my password, and
// the admin's people and provider for everyone.
export const selfhostApi = {
  setupNeeded: () => getJson<{ needed: boolean }>("/api/setup", true),
  setup: (body: { code: string; email: string; password: string; confirm: string; name?: string }) =>
    sendJson<SignedIn>("POST", "/api/setup", body, true),
  signIn: (email: string, password: string) => sendJson<SignedIn>("POST", "/auth/password", { email, password }, true),
  linkEmail: (code: string) => getJson<{ email: string }>(`/auth/password/link?code=${encodeURIComponent(code)}`, true),
  useLink: (code: string, password: string) => sendJson<SignedIn>("POST", "/auth/password/link", { code, password }, true),
  changePassword: (current: string, password: string) =>
    sendJson<{ ok: true }>("POST", "/api/me/password", { current, password }, true),
  addPerson: (body: { email: string; name?: string; password?: string }) =>
    sendJson<NewPerson>("POST", "/api/admin/users", body, true),
  resetPassword: (id: string, password?: string) =>
    sendJson<{ user: AdminUser; link?: PasswordLink }>("POST", `/api/admin/users/${encodeURIComponent(id)}/password`,
      password ? { password } : {}, true),
  provider: () => getJson<{ provider: ServerProvider | null }>("/api/admin/provider", true),
  models: (body: { base_url: string; key?: string }) => sendJson<LocalModelList>("POST", "/api/admin/provider/models", body, true),
  saveProvider: (body: { provider: ServerProviderId; key?: string; model?: string; fast_model?: string; base_url?: string; reasoning?: string }) =>
    sendJson<{ provider: ServerProvider }>("PUT", "/api/admin/provider", body, true),
  removeProvider: () => sendJson<{ provider: null; removed: boolean }>("DELETE", "/api/admin/provider", undefined, true),
  testProvider: (body: { reasoning?: string; base_url: string; model: string; key?: string }) =>
    sendJson<LocalModelTest>("POST", "/api/admin/provider/test", body, true),
};

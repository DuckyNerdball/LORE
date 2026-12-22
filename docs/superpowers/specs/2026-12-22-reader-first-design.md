# Reader-first LORE: read without a key, process on request

Status: proposed 2026-12-22. Build after #71 (ui-reader) and the Library page are merged.

## Why

LORE used to need an AI key before anything else, because asking was the whole product. LORE now has a real reader (Pages/Scroll, phone page turns, KOSync) and a Library page, so reading is a reason to come by itself. The key, and the cost and time of processing, should be something a reader chooses once they see what it buys. Four users have separately asked for "import without processing, process on demand" (IDEAS: folder import), which is the same mechanism.

## What exists today (the facts this builds on)

- **The key gate.** In multi mode, `needs_key` (lore/web/app.py) answers 409 `key_required` for an upload, a Continue, and a move that would create a world. App.tsx shows `KeyOnboarding` as a full-screen gate whenever the key state is not ok.
- **Upload.** `POST /api/books/upload` (lore/web/upload.py) checks the user and the quotas, streams and validates the file, then `ingest_book` parses, chunks and classifies it in a sandbox (no model calls). Then `deps.start` starts processing at once.
- **Upload quotas (multi mode).** `per_hour` attempts, `per_day` added books, `max_books` (default 30, `LORE_MAX_BOOKS`) and `max_file_bytes`.
- **The sample book.** A pre-processed template copied into an EMPTY library (`POST /api/library/sample`, multi mode only).
- **The Library page** already shows a "Not processed" state with a Process button. The reader works on any registered book: it reads the stored EPUB, not the graph.

## The design

### 1. A book has two states that matter to the user

- **Readable:** registered, parsed and chunked. It appears in the Library and opens in Read. KOSync works. No model has been used.
- **Processed:** a knowledge graph exists. Ask, Explore, timelines, codex and ask-on-select all work.

Processing is the existing job (`KIND_PROCESS`), so nothing about it changes. Only *when* it starts changes.

### 2. First visit

- There is no key screen. A new account (hosted) or a fresh local library lands on **Read**, with the empty state:
  - **Add a book** (upload);
  - **Free classics** (Project Gutenberg);
  - **Try the sample book** (hosted only, while the library is empty).
- `KeyOnboarding` stops being a gate. It becomes the second half of the "Process" flow (section 4), and stays reachable from Settings → AI provider.

### 3. Upload no longer starts processing by default

- After `ingest_book`, the server starts processing only if the user has auto-process on (section 6) AND a usable provider. Otherwise the book stays Readable, and the response says `processing: false, reason: "not_requested" | "no_key"`.
- `needs_key` moves off upload and off world creation. It stays on everything that calls a model: process/Continue, ask, interpret, and the other model endpoints.
- After an upload, the client opens the book in Read straight away.

### 4. The offer: "Turn this book into a knowledge graph"

There is ONE component, `ProcessOffer`, with a few placements. Each placement passes a `context`, which only changes the wording.

| Where | When | Form |
|---|---|---|
| Read | the book is not processed, and the reader has turned about 10 pages or opened it a second time; never on first open | a slim, dismissible card under the bar: "Ask questions about this book and see who's who, never past your page. **Set it up**" |
| Explore | the scope has no processed books | the empty state is the offer, with an example graph image |
| Chat / Ask | a question while the scoped books aren't processed | the answer slot holds the offer instead of an error |
| Select text → Ask | the book isn't processed | the same offer in the popover |
| Library | the book isn't processed | the card's **Process** button (already there) opens the same flow |

**Dismissal:** "Not now" hides the Read card for that book for 7 days. "Don't suggest for this book" hides it for good, for that book only. Explore, Chat and Library always show the offer, because there it's the content, not a nag.

**The flow after clicking:**
1. If the user has no usable provider: provider setup, which is today's two-step onboarding (Gemini free tier recommended, other providers, Ollama on self-host).
2. The estimate: "About N requests: roughly X min on Gemini's free tier (1,000 a day). Big books may continue tomorrow; LORE resumes by itself."
   - N comes from the chunk count times the measured requests per chunk. There's already a per-book step plan (`StepPlan`); expose its request estimate.
3. **Start**, which enqueues `KIND_PROCESS`. The user goes back to where they were, and the book shows a progress chip.
4. When it finishes: a toast on the next page turn, "Ready: ask about *Title*", and the Explore/Ask offers turn into the real thing.

### 5. The hosted sample book

- It stays pre-processed. That's the point: a new user can open Explore on it and see the graph before deciding anything.
- Asking about the sample still needs the user's key. LORE's hosted server does not pay for questions: cost and abuse risk. The Ask offer on the sample says so plainly.
- **Change:** the sample can be added alongside other books, as long as the library doesn't already hold it. Today it's refused once the library has any book. It stays in its own world, "Sample", so it never merges with the user's books.

### 6. Users who already have a key

- **New setting:** Settings → Books → "Process new books automatically". It defaults to ON for anyone who already has a key when this ships, and OFF for new accounts until they add a key, at which point the flow in section 4 asks once ("Also process books you add from now on?").
- Nothing changes for existing users: their books are processed, and uploads behave as before.

### 7. Hosted limits (storage, now that reading is free)

Reading-only accounts cost storage and parse CPU, not model calls. The existing quotas already bound this, but they were tuned for key holders.

- **Books per account:** `max_books` stays (30). Add `LORE_MAX_BOOKS_NO_KEY` (default 10) for accounts without a key, so a key-less account can't fill the disk. The refusal tells them how to raise it: add a key, or self-host.
- **Bytes per account:** add `LORE_MAX_LIBRARY_BYTES` (default 500 MB), counted from the stored files at upload time. A user with many large PDFs hits this before the book count.
- **Daily uploads, the hourly rate and the file size:** unchanged.
- **Invites:** the hosted site stays invite-only, so the total is bounded by invited accounts.
- **Self-host and local mode:** none of these caps apply, as today (the quotas are multi-mode only).

### 8. Edge cases

- **An invalid or expired key** during processing: the existing `key_invalid` handling, plus the book's chip saying "Paused: check your AI key".
- **Ollama/self-host with a local model:** "Set it up" skips the key step when a provider is configured, and shows the estimate in time, not in requests.
- **KOSync** works on Readable books. Positions are stored per book and don't need a graph.
- **The reading position and spoiler limit** are unchanged. A Readable book simply has no graph to limit.
- **Deleting a Readable book** works as today.
- **Folder import (IDEAS)** builds on this: registering a folder's books as Readable is the same path as upload without processing.

## Out of scope

- Server-paid questions (the sample or otherwise).
- Cover-based shelves and bulk "process all": bulk Process already exists on the Library page.

## Testing

- **pytest:**
  - an upload with no key registers a Readable book (multi mode, no 409);
  - processing does not start when auto-process is off;
  - `needs_key` still guards process, ask and interpret;
  - the key-less book cap and the byte cap;
  - the sample can be added to a non-empty library in its own world;
  - the request estimate endpoint.
- **vitest:**
  - `ProcessOffer` in each context;
  - the dismissal rules;
  - the first-visit landing on Read;
  - an upload opening the book in Read;
  - the flow from offer → provider setup → estimate → start.
- **Playwright:** a new hosted account in a local multi-mode server goes through sign in → Read empty state → upload → read → the card → set up key → processing → ask. Run it at 1440 and 390.
- **Answers:** this changes no answer path, so no eval run is needed.

## Rollout

- One release, with release notes aimed at readers: "LORE is now an ebook reader first. Add a key when you want answers."
- The hosted homepage copy changes to match. Update the README and docs/guide.md ("Reading without a key").

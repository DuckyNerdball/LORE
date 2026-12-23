import type { ApiError, Depth, EmptyReason, StepName } from "./types";

// `settings`: a Settings tab that fixes it (a link to `#settings/<tab>` is shown under the message).
export interface Msg { text: string; retry?: boolean; command?: string; settings?: "providers" | "usage" }
export const OLLAMA_START = "CUDA_VISIBLE_DEVICES=-1 OLLAMA_VULKAN=0 ~/.local/ollama/bin/ollama serve";

export const STEP_LABEL: Record<StepName, string> = {
  split: "Splitting the question", seeds: "Finding starting entities", search: "Searching the graph",
  rank: "Ranking passages", write: "Writing the answer", compose: "Writing the answer in prose", check: "Checking claims against passages",
};

export const STAGE_LABEL: Record<string, string> = {
  chunk: "Splitting into passages", extract: "Reading passages", load: "Building the graph",
  remove: "Taking it out of the graph", reassign: "Changing its world",
  disambiguate: "Merging duplicate entities", beats: "Finding story beats", codex: "Writing entity profiles", ready: "Finishing up",
};

// Deep answers: the Deep dive toggle, the sectioned answer and its steps.
export const DEEP = {
  toggleLabel: "Deep dive",
  options: { auto: "Auto", deep: "On", focused: "Off" } as Record<Depth, string>,
  toggleHint: {
    auto: "LORE decides whether a question needs a long, sectioned answer.",
    deep: "Every question gets a long, sectioned answer.",
    focused: "Every question gets a short answer.",
  } as Record<Depth, string>,
  costNote: "A deep answer can take a few dozen requests to your AI provider.",
  contents: "Contents",
  writing: "Writing…",
  claimsOnly: "Showing the checked facts; the written section didn't pass verification.",
  // An interpretive answer's short answer: the block at the top, one sentence per interpretive part.
  shortAnswer: "Short answer",
  // The one muted line that ends an answer with sections that failed or found nothing (they are not shown).
  unwritten: (n: number) => `${n} ${n === 1 ? "section" : "sections"} couldn't be written`,
  skipped: { budget: "Not written: the request limit for one answer was reached.",
    reserve: "Not written: the rest of today's allowance is kept for answering other questions.",
    stopped: "Not written: you stopped the answer." },
  requests: "Requests used",
  requestCount: (n: number) => `${n} ${n === 1 ? "request" : "requests"}`,
};

export const STEPS_DEEP = {
  plan: "Planning the sections",
  // A recap: the story's span gathered in order (its chapters and story beats) before its sections are written.
  recap: "Gathering the story so far, in order",
  // A story-map answer: every story beat the reader has read, read once, before its sections are planned.
  storymap: "Reading the story so far",
  section: (n: number, heading: string | null) => heading ? `Section ${n}: ${heading}` : `Section ${n}`,
  group: (question: string) => question,
  // The steps panel once the answer has landed: one line that opens it.
  summary: (parts: number, sections: number, seconds: number) =>
    ["How this was found", `${parts} ${parts === 1 ? "part" : "parts"}`,
      ...(sections > 0 ? [`${sections} ${sections === 1 ? "section" : "sections"}`] : []), `${seconds} s`].join(" \u00b7 "),
  // The list of the question's parts and, for an interpretive part, the lenses it was looked at through.
  splitLabel: "Question split into",
  split: (parts: number) => `Question split into \u00b7 ${parts} ${parts === 1 ? "part" : "parts"}`,
  lensLabel: "looked at:",
  // The mark of a section that could not be written, or was not written (budget, or nothing found).
  failed: "couldn't be written",
  skipped: "not written",
  lensDetail: (entities: number, relationships: number) =>
    `${entities} ${entities === 1 ? "entity" : "entities"} \u00b7 ${relationships} relationships`,
  partsLabel: "Parts of the question",
};

// "A, B and C".
const listOf = (items: string[]) =>
  items.length <= 2 ? items.join(" and ") : `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;

// The reading progress: the header control, its list of books, the line under it and the note an answer carries.
// Books still being processed: not searchable until processing reaches the load stage. The ask box warns before a
// question (from the Library's book status), and an answer that found nothing says which book, how far it got and
// when it continues, from the answer's `processing` list (lore/query/processing.py).
export const PROCESSING = {
  // The server's empty answer in a scope that also has ready books starts with `readyEmptyServer` (READY_EMPTY in
  // lore/query/processing.py, character for character); the chat then leads with `readyEmpty`.
  readyEmptyServer: "The books that are ready don't contain enough to answer that.",
  readyEmpty: "The books that are ready don\u2019t contain enough to answer that.",
  // "(969 of 1,051 parts read)": the reading stage; any other stage is named with its count.
  partsRead: (done: number, total: number) => `${done.toLocaleString("en")} of ${total.toLocaleString("en")} parts read`,
  stageCount: (label: string, done: number, total: number) =>
    `${label}, ${done.toLocaleString("en")} of ${total.toLocaleString("en")}`,
  stillBeing: (progress: string | null) =>
    `is still being processed${progress ? ` (${progress})` : ""}, so it can\u2019t be searched yet.`,
  notStarted: "hasn\u2019t been processed yet, so it can\u2019t be searched.",
  running: "It is processing now.",
  // The same wording as the Library's paused row (LIBRARY.resumesAfter).
  resumesAfter: (time: string, left: string) => `LORE will continue automatically after ${time} (your time) \u2014 in ${left}.`,
  resumingSoon: "LORE will continue it shortly.",
  pausedKey: "It is paused until your AI provider\u2019s key is fixed in Settings.",
  failed: "Its processing stopped with an error: press Retry in the Library.",
  paused: "It is paused: press Continue in the Library.",
  askAgain: (n: number) => (n === 1 ? "Ask again when it\u2019s ready." : "Ask again when they\u2019re ready."),
  // Under an answer the ready books gave: the unready ones were not searched.
  leftOut: "is still being processed, so this answer leaves it out.",
  noteLabel: "Books still being processed",
  // The ask box, before a question: "Les Misérables is still being processed, so questions about it will work once
  // it's ready (969/1,051)."
  askOne: (progress: string | null) =>
    `is still being processed, so questions about it will work once it\u2019s ready${progress ? ` (${progress})` : ""}.`,
  askOneNotStarted: "hasn\u2019t been processed yet, so questions about it will work once it is.",
  askMany: (n: number) => `${n} books are still being processed, so questions about them will work once they\u2019re ready:`,
  askCount: (done: number, total: number) => `${done.toLocaleString("en")}/${total.toLocaleString("en")}`,
};

// A question naming a book whose title is also a name in the story: the other reading, one click away.
export const ALTERNATE = {
  noteLabel: "Another reading of this question",
  separator: " \u00b7 ",
};

export const POSITION = {
  label: "Reading progress",
  heading: (world: string) => `Your progress \u00b7 ${world}`,
  allWorlds: "All worlds",
  states: { finished: "Finished", reading: "Reading", not_started: "Not started" } as Record<"finished" | "reading" | "not_started", string>,
  // A book's place in its series, under its title (the series is not named again when the world bears its name).
  seriesTag: (series: string, index: number, sameAsWorld: boolean) => (sameAsWorld ? `Book ${index}` : `${series} · book ${index}`),
  chapterLabel: "Chapter",
  chapterLabelFor: (title: string) => `Chapter you have reached in ${title}`,
  chapterOption: (n: number, heading?: string | null) => (n === 0 ? "Before chapter 1" : heading ? `${n} \u00b7 ${heading}` : `${n}`),
  forced: "Later in the series than the book you\u2019re reading.",
  filled: (parts: { title: string; state: "finished" | "reading" | "not_started" }[]) => {
    const by = (s: "finished" | "not_started") => parts.filter((p) => p.state === s).map((p) => p.title);
    const said = [by("finished").length ? `${listOf(by("finished"))} as finished` : "",
      by("not_started").length ? `${listOf(by("not_started"))} as not started` : ""].filter(Boolean);
    return `Following the series order, also marked ${said.join("; ")}.`;
  },
  // The line under the list: what LORE uses.
  lead: "LORE only uses what you\u2019ve read.",
  stopAt: (places: { chapter: number; title: string }[]) =>
    `Answers, graph and profiles stop at ${listOf(places.map((p) => (p.chapter === 0 ? `the start of ${p.title}` : `chapter ${p.chapter} of ${p.title}`)))}.`,
  leaveOut: (titles: string[]) => `Answers, graph and profiles leave out ${listOf(titles)}.`,
  usesAll: "LORE uses all of these books.",
  usesNone: "Nothing is used until you start a book.",
  // The top-bar control.
  chapterBadge: (n: number, title: string) => (n === 0 ? `Start \u00b7 ${title}` : `Ch. ${n} \u00b7 ${title}`),
  more: (k: number) => `+${k}`,
  allRead: "All read",
  someRead: (finished: number, total: number) => `${finished} of ${total} read`,
  buttonLabel: (summary: string) => `Reading progress: ${summary}`,
  chapterName: (n: number, heading: string | null) => (heading ? `Ch. ${n} \u00b7 ${heading}` : `Ch. ${n}`),
  // The ask box: one question with everything.
  spoilerToggle: "Show spoilers for this question",
  // An empty answer the reading position held back: the books further on answer it.
  ahead: "You haven\u2019t reached the part of the book that answers this yet. Tick \u201cShow spoilers for this question\u201d to see it anyway.",
  spoilerOn: "This question uses every book, past your progress. It goes back to your progress after.",
  noteLabel: "Reading position note",
  summaryHidden: "The summary covers the whole story, so it is hidden while a reading position is on. These are the statements from what you have read.",
  loading: "Loading\u2026",
  failed: "Your progress could not be saved.",
  loadFailed: "Your progress could not be loaded.",
  noBooks: "This world has no books yet.",
};

export const WORLDS = {
  selectLabel: "World", all: "All worlds",
  legendLabel: "Worlds",
  nodeLabel: (name: string, world: string) => `${name} \u00b7 ${world}`,
  newWorld: "New world\u2026", newWorldName: "New world name", newWorldAuto: "Named from the book",
  addWorldLabel: "World for this book",
  addWorldHint: "Books in one world share characters and places; books in different worlds never mix.",
 
  noBooksInWorld: "No books in this world yet.",
  ungrouped: "No world",
  series: (names: string[]) => `Series: ${names.join(", ")}`,
  groupLabel: (name: string) => `World ${name}`,
  moveOpen: "Move to world\u2026",
  moveOpenLabel: (title: string) => `Move ${title} to another world`,
  moveTargetLabel: (title: string) => `World to move ${title} to`,
  moveConfirm: (title: string, world: string, isNew: boolean) =>
    `Move \u201c${title}\u201d to ${isNew ? "a new world named " : "the world "}\u201c${world}\u201d? It is taken out of the graph and loaded into that world from the saved reading, which costs no new extraction. While it moves, questions can't use this book.`,
  moveConfirmButton: "Confirm move", moveCancel: "Cancel",
  moveSame: "That book is already in this world.",
  moveFailed: "Couldn't start the move.",
  rename: "Rename", renameLabel: (name: string) => `Rename world ${name}`,
  renameInput: (name: string) => `New name for world ${name}`,
  save: "Save", cancel: "Cancel",
  delete: "Delete", deleteLabel: (name: string) => `Delete world ${name}`,
  deleteConfirm: (name: string) => `Delete the empty world \u201c${name}\u201d?`,
  deleteOnlyEmpty: "Only an empty world can be deleted. Move its books out first.",
  deleteConfirmButton: "Delete world", deleteFailed: "Couldn't delete the world.",
  changeFailed: "That change didn't go through.",
};

// A step's time estimate, rounded on purpose ("~5 min", "~1 h"). null: nothing measured yet, so no invented precision.
function duration(seconds: number | null): string {
  if (seconds == null) return "a few minutes";
  if (seconds < 60) return "under a minute";
  const min = seconds / 60;
  if (min < 10) return `~${Math.max(1, Math.round(min))} min`;
  if (min < 55) return `~${Math.round(min / 5) * 5} min`;
  const h = Math.round((seconds / 3600) * 2) / 2;
  return `~${h % 1 ? h.toFixed(1) : h.toFixed(0)} h`;
}

export const LIBRARY = {
  open: "Books", manage: "Manage library\u2026", title: "Library", close: "Close", loading: "Loading the library…", empty: "No books yet.",
  unreachable: "LORE isn't reachable. Check that `lore ui` is still running.",
  ready: "Ready", paused: "Paused", failed: "Failed", unprocessed: "Not processed yet",
  stage: (stage: string) => STAGE_LABEL[stage] ?? stage,
  // A running job's stage and the provider it runs on: "Reading passages · Claude".
  stageOn: (stage: string, provider: string) => `${STAGE_LABEL[stage] ?? stage} · ${provider}`,
  progress: (done: number, total: number) => `${done.toLocaleString("en")} / ${total.toLocaleString("en")}`,
  // A step that can't count its work yet (moving a book out of the graph, a load before it knows its mentions).
  slowStep: "This step can take a while on CPU.",
  // The step list under a running book: "Step 4 of 6 · Writing entity profiles · ~50 min left".
  stepOf: (step: number, of: number, label: string, left: string | null) =>
    `Step ${step} of ${of} \u00b7 ${label}${left ? ` \u00b7 ${left}` : ""}`,
  stepsLabel: "All steps",
  stepDone: "done",
  stepSkipped: "skipped",
  stepCount: (done: number, total: number) => `${done.toLocaleString("en")} / ${total.toLocaleString("en")}`,
  duration,
  // The whole: the known part, and "plus a few minutes" when some step has no estimate. null: nothing known.
  left: (seconds: number | null, unknown: boolean) =>
    seconds == null ? null : `${duration(seconds)} left${unknown ? " (plus a few minutes)" : ""}`,
  progressLabel: (stage: string) => `${STAGE_LABEL[stage] ?? stage} progress`,
  continuesAfter: (time: string, left: string) => `Continues after ${time} (your time) \u2014 in ${left}`,
  // The server resumes the book by itself: the reader need not come back to press Continue.
  resumesAfter: (time: string, left: string) =>
    `LORE will continue automatically after ${time} (your time) \u2014 in ${left}.`,
  // A short pause (the provider could not be reached, or a per-minute limit): Continue may go now.
  resumesSoon: (left: string) => `LORE will continue automatically in ${left}, or press Continue to try now.`,
  inHM: (mins: number) => `${Math.floor(mins / 60)}h ${mins % 60}m`,
  // Gemini's free tier, when today's requests won't cover the book: "About 2 h of work. Gemini's free daily limit runs
  // out about 600 parts in, so it should finish tomorrow around 10:00 (your time). LORE continues automatically."
  freeTier: (work: string | null, runsOutAt: number | null, finish: string) =>
    `${work ? `About ${work.replace(/^~/, "")} of work. ` : ""}Gemini\u2019s free daily limit runs out `
    + `${runsOutAt !== null ? `about ${runsOutAt.toLocaleString("en")} parts in` : "before it\u2019s done"}, `
    + `so it should finish ${finish}. LORE continues automatically.`,
  finishTomorrowAt: (time: string) => `tomorrow around ${time} (your time)`,
  finishTomorrow: (part: "morning" | "afternoon" | "evening") => `tomorrow ${part}`,
  finishToday: (time: string) => `around ${time} (your time)`,
  finishInDays: (days: number) => `in about ${days} days`,
  roughGuess: " (a rough guess)",
  // A server with the sample book: one click adds it, already processed, in a world of its own.
  sampleLead: "Not sure where to start? Try a sample book, already set up to explore.",
  addSample: "Try the sample book", addingSample: "Adding\u2026",
  sampleFailed: "Couldn't add the sample book.",
  // The sample book, tagged in the Library so it is clear whose it is.
  sampleTag: "Sample",
  sampleTagHint: "A sample book to explore LORE with. Your own books sit alongside it.",
  chipKey: "Paused: check your AI key",
  // A free classic's origin, linked to its page on gutenberg.org.
  gutenbergSource: "Source: Project Gutenberg",
  gutenbergSourceLabel: (title: string) => `\u201c${title}\u201d on Project Gutenberg (opens in a new tab)`,
  continue: "Continue", retry: "Retry", process: "Process",
  action: (verb: string, title: string) => `${verb} ${title}`,
  pausedDefault: "Paused until the daily allowance resets.",
  pausedKey: "Paused: your AI provider's key needs attention.",
  failedDefault: "Processing failed.",
  startFailed: "Couldn't start processing.",
  // Deleting a book: confirmed first, refused while it is processed.
  deleteBook: "Delete book",
  deleteBookLabel: (title: string) => `Delete ${title}`,
  deleteBookConfirm: (title: string) =>
    `Delete \u201c${title}\u201d? This can't be undone. To have it back, you'd upload it and process it again.`,
  deleteBookConfirmButton: "Delete book", deleteBookCancel: "Cancel", deletingBook: "Deleting\u2026",
  deleteBookBusy: "Can't delete it while it's being processed.",
  deleteBookFailed: "Couldn't delete the book.",
  gemini: (used: number, limit: number, reserve: number, internals: boolean) =>
    `${internals ? "Gemini requests" : "Question allowance"} today: ${used} of ${limit} used \u00b7 ${reserve} kept for answering questions`,
  // Claude, OpenAI or a paid Gemini plan: tokens instead of the free tier's requests. `tokens` null: not counted (local).
  metered: (provider: string, tokens: number | null, usd: number | null, cap: number | null) =>
    tokens == null ? `${provider} \u00b7 billed to your own account`
      : `${provider} \u00b7 today: ${tokens.toLocaleString("en")} tokens`
        + (usd != null ? ` (about $${usd > 0 && usd < 0.01 ? "0.01" : usd.toFixed(2)})` : "")
        + (cap ? ` \u00b7 daily cap ${cap.toLocaleString("en")}` : ""),
};

// The Library page: a full view with search, filters, grid and list, and actions on one book or several.
export const LIBPAGE = {
  title: "Library", region: "Your books",
  search: "Search books", searchPlaceholder: "Search title, author or series",
  add: "Add book",
  layout: "Layout", grid: "Grid", list: "List",
  filters: "Filters", filtersShow: (n: number) => (n ? `Filters (${n})` : "Filters"), filtersTitle: "Filter books", done: "Show results",
  clear: "Clear filters",
  count: (shown: number, total: number) => (shown === total ? (total === 1 ? "1 book" : `${total} books`) : `${shown} of ${total} books`),
  world: "World", allWorlds: "All worlds", noWorld: "No world",
  reading: "Reading", processingHeading: "Processing", series: "Series", author: "Author", any: "Any",
  readingStates: { not_started: "Not started", reading: "Reading", finished: "Finished" } as Record<string, string>,
  processingStates: { ready: "Ready", processing: "Processing", attention: "Needs attention", not_processed: "Not processed" } as Record<string, string>,
  sort: "Sort by",
  sorts: { recent: "Recently read", added: "Recently added", title: "Title", author: "Author", series: "Series order" } as Record<string, string>,
  // One book.
  seriesTag: (series: string, index: number | null) => (index != null ? `${series} #${index}` : series),
  chapter: (n: number, pct: number | null) => (pct != null ? `Ch. ${n} \u00b7 ${pct}%` : `Ch. ${n}`),
  readingStart: "Not started",
  finished: "Finished",
  coverLabel: (title: string) => `Cover of ${title}`,
  select: (title: string) => `Select ${title}`,
  menu: (title: string) => `Actions for ${title}`,
  read: "Read", ask: "Ask about this book", graph: "Show in graph", move: "Move to world\u2026", delete: "Delete\u2026",
  queued: "Waiting for the book before it", processingNow: "Being processed",
  // Worlds, in the side column.
  worlds: "Worlds", worldList: "Filter by world", newWorld: "New world", newWorldName: "Name for the new world", create: "Create",
  worldMenu: (name: string) => `Manage world ${name}`,
  worldRefused: "Couldn't change the world.",
  // Choosing several.
  selectMode: "Select", selectDone: "Done", selectAll: "Select all", selectNone: "Select none",
  selected: (n: number) => (n === 1 ? "1 book selected" : `${n} books selected`),
  bulk: "Actions for the selected books",
  moveSelected: "Move to world\u2026", processSelected: "Process", deleteSelected: "Delete\u2026",
  // The move form (one book or several).
  moveTitle: (n: number, title: string) => (n === 1 ? `Move \u201c${title}\u201d` : `Move ${n} books`),
  moveConfirm: (n: number, title: string, world: string, isNew: boolean) =>
    `${n === 1 ? `Move \u201c${title}\u201d` : `Move ${n} books`} to ${isNew ? "a new world named " : "the world "}\u201c${world}\u201d? `
    + `${n === 1 ? "It is" : "They are"} taken out of the graph and loaded into that world from the saved reading, which costs no new extraction. `
    + `While ${n === 1 ? "it moves" : "they move"}, questions about ${n === 1 ? "it" : "them"} wait.`,
  moveCount: (n: number) => (n === 1 ? "1 book" : `${n} books`),
  // Deleting.
  deleteTitle: (n: number) => (n === 1 ? "Delete this book?" : `Delete ${n} books?`),
  deleteMany: "This can\u2019t be undone. To have them back, you\u2019d upload and process them again.",
  deleteSkipped: (n: number) => `${n === 1 ? "1 book is" : `${n} books are`} being processed and can\u2019t be deleted yet.`,
  deleteButton: (n: number) => (n === 1 ? "Delete book" : `Delete ${n} books`),
  deleting: "Deleting\u2026", cancel: "Cancel",
  // What happened to a set of books.
  moved: (n: number) => (n === 1 ? "Moving 1 book." : `Moving ${n} books.`),
  processed: (n: number) => (n === 1 ? "Processing 1 book." : `Processing ${n} books, one after another.`),
  deletedMany: (n: number) => (n === 1 ? "Deleted 1 book." : `Deleted ${n} books.`),
  someFailed: (n: number) => (n === 1 ? "1 book was refused:" : `${n} books were refused:`),
  // Empty states.
  emptyTitle: "Your library is empty", emptyLead: "Add a book to read it here, ask about it and explore its graph.",
  emptyFreeButton: "Browse free classics",
  noMatchTitle: "No books match", noMatchLead: "Try a different search, or clear the filters.",
  worldEmpty: "No books in this world yet.",
  // Page chrome.
  loading: "Loading the library\u2026",
  sheetClose: "Close filters",
};

// A graph link's label (graphView.ts): each relationship with its count, the rest as "+k", and both directions.
export const EDGE_LABEL = {
  one: (name: string, n: number) => (n > 1 ? `${name} ×${n}` : name),
  top: (named: string, rest: number) => named + (rest > 0 ? ` +${rest}` : ""),
  mutual: (name: string, there: number, back: number) => `${name} ×${there} · ×${back}`,
  ways: (there: string, back: string) => `${there} / ${back}`,
};

// Why an answer came back empty (the answer's `empty_reason`): one plain sentence, ending in the command that shows more.
const DIAGNOSE = "Run `lore diagnose \"<question>\"` for details.";
export function emptyReasonText(r: EmptyReason): string {
  const score = (n?: number | null) => (n == null ? "?" : n.toFixed(2));
  const why: Record<string, string> = {
    below_floor: `Nothing in your books scored above LORE\u2019s relevance cut-off (best ${score(r.best)}, cut-off ${score(r.floor)}).`,
    no_passages: "No passages are indexed for the books in scope, so there was nothing to search.",
    no_entities: "The books in scope have no entities in the graph, so there was nowhere to start from. The extraction model may have produced nothing.",
    not_linked: "Passages were found, but none of them link to a character, place or thing in the graph.",
    reading_position: "Everything near your question is past your reading position.",
    no_claims: `Passages were found, but the model${r.model ? ` (${r.model})` : ""} wrote no answer from them.`,
  };
  return `${why[r.kind] ?? UI.refusal} ${DIAGNOSE}`;
}

export const UI = {
  askPlaceholder: "Ask about your books…",
  ask: "Ask",
  // While an answer streams the Ask button is Stop (Esc in the ask box does the same).
  stop: "Stop",
  stopHint: "Stop this answer (Esc)",
  // The answer has all arrived but is still being drawn: nothing left to stop, so the button shows it whole.
  showAnswer: "Show answer",
  showAnswerHint: "The answer is ready: show it all now (Esc)",
  stopped: "Stopped",
  stoppedNote: "You stopped this answer. Ask again to continue.",
  noBooks: "Pick at least one book to see its part of the graph.",
  refusal: "The books don't contain enough to answer that. The graph shows where LORE looked.",
  evidence: (n: number) => `Evidence (${n} ${n === 1 ? "claim" : "claims"})`,
  unanswered: "The passages found don't answer:",
  readingNote: "A reading of the cited facts, not a direct statement from the book.",
  counterNote: "The strongest case for the other side, drawn from the cited facts: an interpretation, not a statement from the book.",
  limitNote: "What the passages found can't settle.",
  // The label above a run of interpretive sentences (readings, the other side, and what the books leave open).
  kindLabel: { reading: "LORE's reading", counter: "The other side", limit: "What the books don't settle" },
  proseFallback: "Showing the checked facts; the written answer didn't pass verification.",
  partial: (parts: string[]) => `Not found in the books: ${parts.join("; ")}`,
  showingEdges: (shown: number, total: number) => `Showing ${shown} of ${total} relationships`,
  graphIdle: "Evidence graph",
  overviewStage: "Library overview · your most-connected characters, places and groups",
  overviewHint: "Ask a question to see the part of the graph LORE searched.",
  emptyIntro: "Ask a question about your books. LORE answers with quotes from the text and shows the graph it searched.",
  examplesLabel: "Try one of these",
  legendStart: "Starting entity",
  legendPart: (n: number) => `Part ${n}`,
  legendKinds: [["--k-character", "Character"], ["--k-place", "Place"], ["--k-faction", "Group"], ["--k-object", "Object"],
    ["--k-concept", "Concept"], ["--k-event", "Event"], ["--k-other", "Other"]] as const,
  legendCited: "Cited",
  fitGraph: "Fit to view",
  answeredIn: (seconds: number) => `Answered in ${seconds.toFixed(1)}s · cited relationships glow`,
  ingestHint: "Run this in a terminal on the machine running LORE:",
  ingestWorldNote: "The command asks you to confirm before it creates a new world.",
  mcpNotRunning: "HTTP server not running",
  mcpRunning: "HTTP server running",
  wrongFileType: (name: string) => `${name} is not an EPUB or PDF. Choose a .epub or .pdf file.`,
};

// Adding a book in the browser (AddBookDialog, web/src/upload.ts).
// How to get a Gemini key: a collapsed guide wherever a Gemini key is asked for (onboarding, Settings, self-host admin).
export const GEMINI_GUIDE = {
  toggle: "How do I get a free Gemini key?",
  url: "https://aistudio.google.com/apikey",
  stepsLabel: "Getting a Gemini key",
  open: "Open Google AI Studio\u2019s API keys page",
  openRest: " and sign in with any Google account.",
  newTab: "(opens in a new tab)",
  create: "Click Create API key. If it asks, choose Create API key in new project.",
  copy: "Copy the key (it starts with AIza).",
  paste: "Paste it here and save.",
  reassure: "The free tier needs no credit card. Your key is stored encrypted, and LORE only ever shows its last four"
    + " characters. The free tier allows about 1,000 requests a day, enough to process roughly a novel a day; LORE pauses"
    + " and continues on its own.",
  // A pasted value that doesn't look like one; a hint only, never a block.
  notAGeminiKey: "That doesn\u2019t look like a Gemini key: they start with \u201cAIza\u201d. Check you copied the whole key.",
};

/** The hint for a pasted value that doesn't look like a Gemini key, or null. */
export const geminiKeyHint = (value: string): string | null =>
  value.trim() !== "" && !value.trim().startsWith("AIza") ? GEMINI_GUIDE.notAGeminiKey : null;

export const UPLOAD = {
  title: "Add a book",
  drop: "Drop an EPUB or PDF here", dropOr: "or click to choose a file",
  limits: "EPUB or PDF, up to 50 MB. Add only books you own.",
  chosen: (name: string, bytes: number) => `${name} \u00b7 ${formatSize(bytes)}`,
  upload: "Upload", uploading: "Uploading\u2026", checking: "Checking the book\u2026",
  cancel: "Cancel", close: "Close", another: "Add another book",
  progressLabel: "Upload progress",
  progress: (loaded: number, total: number) => `${formatSize(loaded)} of ${formatSize(total)}`,
  intro: "You can read it straight away. LORE can also map its characters, places and relationships, so you can ask about it.",
  started: "Processing started",
  waitingTitle: "Book added",
  readNow: "Read it now",
  next: {
    processing: "LORE is reading the book now. Its progress shows in the Library.",
    queued: "The book is in the queue and starts shortly. Its progress shows in the Library.",
    busy: "Another book is being processed. When it is done, press Continue on this one in the Library.",
    waiting: (time: string) => `Today's allowance is used up, so the book waits. Press Continue in the Library after ${time} (your time).`,
    waitingCap: (time: string) => `Your daily token cap is reached, so the book waits. Press Continue in the Library after ${time} (your time).`,
  },
  // A book today's free Gemini requests won't cover: its size, and when it should be ready.
  bigBook: (parts: number, when: string, sample: boolean) =>
    `This is a big book (about ${parts.toLocaleString("en")} parts). On Gemini\u2019s free tier it should be ready ${when};`
    + ` LORE keeps going on its own${sample ? ", and you can explore the sample book meanwhile" : ""}.`,
  addedTo: (title: string, world: string | null) => world ? `\u201c${title}\u201d is in the world \u201c${world}\u201d.` : `\u201c${title}\u201d is in your library.`,
  openLibrary: "Open it in the Library",
  startFailed: "Processing couldn't start. Press Continue on the book in the Library.",
  terminal: "Or add it from the terminal",
  tooBig: (name: string) => `${name} is larger than 50 MB.`,
};

// The Add book dialog's "Free classics" tab: public-domain books from Project Gutenberg (lore.gutenberg).
export const CLASSICS = {
  tabsLabel: "Where the book comes from",
  tabFile: "Your file", tabClassics: "Free classics",
  intro: "Public-domain books from Project Gutenberg, free to read and to add.",
  searchLabel: "Search free classics by title or author",
  searchPlaceholder: "Title or author, e.g. Frankenstein",
  search: "Search", searching: "Searching\u2026",
  languageLabel: "Language", anyLanguage: "Any language",
  worldLabel: "World for the book you add",
  worldPerBook: "A new world named after the book",
  results: (n: number) => n === 1 ? "1 book found" : `${n} books found`,
  noResults: "No free classics match that. Try fewer words or another spelling.",
  preparing: "The free classics catalogue is being prepared. Try again in a minute or two.",
  unavailable: "Project Gutenberg's catalogue can't be reached right now. Try again later.",
  failed: "The search didn't go through. Try again.",
  add: "Add", adding: "Adding\u2026",
  addLabel: (title: string) => `Add \u201c${title}\u201d to your library`,
  fetching: (title: string) => `Fetching \u201c${title}\u201d from Project Gutenberg and checking it\u2026`,
  // A slow mirror can take minutes: the bytes so far, of the total when the mirror says it.
  received: (received: string, total: string | null) =>
    total ? `${received} of ${total} received` : `${received} received`,
  fetchLabel: "Download progress",
  checking: "Downloaded. Checking the book\u2026",
  source: "Source: Project Gutenberg",
  sourceLabel: (title: string) => `\u201c${title}\u201d on Project Gutenberg (opens in a new tab)`,
  byline: (authors: string[], language: string) => [authors.join(", "), language].filter(Boolean).join(" \u00b7 "),
  unknownAuthor: "Unknown author",
  note: "LORE keeps the book exactly as Project Gutenberg publishes it, its licence included.",
};

const UPLOAD_ERRORS: Record<string, string> = {
  too_large: "That file is larger than 50 MB.",
  not_a_book: "That file isn't a readable EPUB or PDF. A scanned PDF with no text can't be read either.",
  unsafe_file: "That file's structure looks unsafe, so it was refused. Try a fresh copy of the book.",
  encrypted: "That book is locked (DRM or a password). Add a copy without protection.",
  too_complex: "That book is too large or complex to read safely. Try a different copy.",
  too_many_pages: "That PDF has too many pages to process.",
  too_many_books: "Your library is full. Remove a book before adding another.",
  too_many_books_no_key: "Your library is full. Add an AI key in Settings to hold more books, or self-host LORE.",
  library_full: "Your library's storage is full. Remove a book before adding another, or self-host LORE.",
  daily_limit: "You've added as many books as you can today. Try again tomorrow.",
  rate_limited: "Too many uploads in a short time. Wait an hour and try again.",
  already_added: "That book is already in your library.",
  busy: "Another upload is still in progress. Wait for it to finish.",
  key_invalid: "Your AI provider refused your API key. Replace it to carry on.",
  bad_upload: "The upload didn't arrive whole. Try again.",
  unknown_world: "That world no longer exists. Choose another.",
  invalid_world: "That world name can't be used. Choose another.",
  unreachable: "LORE isn't reachable. Check your connection and try again.",
  forbidden: "This page isn't allowed to upload. Reload it and try again.",
  unauthorized: "Your session has ended. Sign in again.",
  aborted: "The upload was cancelled.",
  // Free classics (POST /api/classics/add).
  not_in_catalogue: "That book isn't in the free classics catalogue.",
  not_on_mirror: "That book has no EPUB edition to add. Try another edition.",
  mirror_unavailable: "Project Gutenberg's mirror didn't answer. Try again in a while.",
  catalogue_preparing: "The free classics catalogue is still being prepared. Try again in a minute or two.",
};

export function uploadError(error: ApiError): string {
  return UPLOAD_ERRORS[error.code] ?? "The upload didn't go through. Try again.";
}

function formatSize(bytes: number): string {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

// Example questions for the empty chat, filled with the library's most-connected entities (see examples.ts).
export const EXAMPLES = {
  connected: (a: string, b: string) => `How is ${a} connected to ${b}?`,
  about: (a: string) => `Tell me about ${a}`,
  place: (p: string) => `What happens in ${p}?`,
  group: (g: string) => `What part does ${g} play in the story?`,
};

// The graph explorer: the graph pane's modes, the entity and edge panels, search, paths and filters.
const nth = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
const pretty = (p: string) => p.toLowerCase().replace(/_/g, " ");
/** The predicate a reader sees: an "uncategorized" edge shows its own extracted verb ("resembles"). */
export const shownPredicate = (predicate: string, raw?: string | null) =>
  predicate === "UNCATEGORIZED" && raw ? raw : predicate;
export const EXPLORE = {
  modeLabel: "Graph view", modeAnswer: "This answer", modeLibrary: "Library",
  panelLabel: "Entity", edgeLabel: "Relationship", close: "Close", back: "Back",
  expand: "Expand neighbours", expanding: "Expanding\u2026", expandFailed: "Couldn't load the neighbours.",
  loading: "Loading\u2026", failed: "Couldn't load that.",
  tabsLabel: "Entity details",
  tabs: { profile: "Profile", timeline: "Timeline", relations: "Relationships", ask: "Ask" },
  startingEntity: "starting entity",
  // Profile
  noProfile: "No profile yet for this entity.",
  noProfileHint: "Showing the facts found in the graph instead.",
  rawFactsTitle: "Facts in the graph",
  noFacts: "No facts found for this entity.",
  counts: (c: { beats: number; relations: number; chapters: number }) =>
    [nth(c.beats, "event", "events"), nth(c.relations, "connection", "connections"), nth(c.chapters, "chapter", "chapters")].join(" \u00b7 "),
  aspect: (name: string) => name.charAt(0).toUpperCase() + name.slice(1).replace(/_/g, " "),
  // Passages (quote chips)
  chip: (book: string, chapter: number | null) => (chapter == null ? book : `${book} ch.${chapter}`),
  chipLabel: (book: string, chapter: number | null) => `Open the passage from ${book}${chapter == null ? "" : `, chapter ${chapter}`}`,
  passageLoading: "Loading the passage\u2026", passageFailed: "Couldn't load the passage.",
  passageSource: (title: string | null, chapter: number | null) => `${title ?? "Book"}${chapter == null ? "" : ` \u00b7 chapter ${chapter}`}`,
  // Timeline
  noBeats: "No story events recorded for this entity.",
  chapter: (n: number) => `Chapter ${n}`,
  beatKind: (kind: string) => kind.charAt(0).toUpperCase() + kind.slice(1).replace(/_/g, " "),
  withOthers: "With",
  openEntity: (name: string) => `Open ${name}`,
  // Relationships
  noRelations: "No relationships recorded for this entity.",
  predicateLabel: (p: { predicate: string; count: number; direction: "out" | "in" }) =>
    `${p.direction === "in" ? "\u2190 " : ""}${pretty(p.predicate)}${p.count > 1 ? ` \u00d7${p.count}` : ""}${p.direction === "out" ? " \u2192" : ""}`,
  chapterSpan: (a: string, b: string) => (a === b ? a : `${a} \u2013 ${b}`),
  showEdge: (a: string, b: string) => `Show how ${a} and ${b} are connected`,
  // Ask
  askIntro: "Ask LORE about this entity. Each question is answered from the books.",
  askCost: "Uses your AI provider: requests from Gemini's free allowance, or tokens on a paid plan.",
  askCostDeep: "Uses your AI provider: a deep answer can take a few dozen requests.",
  askBusy: "LORE is still answering the previous question.",
  deepDive: (name: string) => `Deep dive on ${name}`,
  change: (name: string) => `How does ${name} change across the story?`,
  role: (name: string) => `What role does ${name} play?`,
  relationship: (a: string, b: string) => `How does the relationship between ${a} and ${b} develop?`,
  // Edge view
  edgeBetween: (a: string, b: string) => `${a} and ${b}`,
  noEdges: "No relationships recorded between these two.",
  edgeStatement: (subject: string, predicate: string, object: string, raw?: string | null) =>
    `${subject} ${pretty(shownPredicate(predicate, raw))} ${object}`,
  // Search
  searchLabel: "Find an entity", searchPlaceholder: "Find an entity\u2026", searchResults: "Matching entities",
  noMatches: "No entity matches that.", searching: "Searching\u2026",
  matchedAlias: (alias: string) => `also called ${alias}`,
  // Connect
  connect: "Connect to\u2026", connectLabel: "Connect this entity to another", connectPick: "Find the second entity",
  connectCancel: "Cancel", connecting: "Looking for a connection\u2026",
  pathTitle: (from: string, to: string) => `${from} to ${to}`,
  pathHops: (n: number) => nth(n, "step", "steps"),
  pathNone: (from: string, to: string) => `No connection found between ${from} and ${to} within 4 steps.`,
  pathTimedOut: "The search took too long. Try a closer pair.",
  pathFailed: "Couldn't look for a connection.",
  pathSame: "That is the same entity.",
  clearPath: "Clear path", pathLabel: "Connection",
  hop: (n: number) => `Step ${n}`,
  // Filters
  filters: "Filters", filtersLabel: "Graph filters", kindsLabel: "Show kinds", booksLabel: "Show books",
  filtersActive: (n: number) => `Filters (${n} hidden)`,
  resetFilters: "Show everything",
  kindLabel: { Character: "Character", Place: "Place", Faction: "Group", Object: "Object", Concept: "Concept", Event: "Event" } as Record<string, string>,
  filteredOut: (nodes: number) => `${nth(nodes, "entity", "entities")} hidden by filters`,
  // The "uncategorized" relationships (the extractor's catch-all), hidden unless this chip is pressed.
  linksLabel: "Show links", uncategorized: "Uncategorized",
  uncategorizedHint: (n: number) => `${nth(n, "relationship", "relationships")} the extractor could not name`,
  // A big answer's graph: focused on what the answer cites, or everything its search found.
  focusLabel: "Graph detail",
  focused: "Focused",
  showAll: (total: number) => `Show all ${total}`,
  focusAgain: (shown: number) => `Focus (${shown})`,
  focusedHint: (shown: number, total: number) => `Showing the ${shown} entities the answer rests on, of ${total}`,
  fullHint: "Showing everything the search found",
  // A section picked in the answer's contents (or scrolled to): its part of the graph stands out.
  sectionShown: (heading: string) => `Section: ${heading}`,
};

// The history sidebar: earlier questions, grouped by when they were asked.
export const HISTORY = {
  title: "History", open: "History", back: "Back to chat",
  newQuestion: "New chat", newQuestionHint: "Start a new conversation: clear the answer, show the library and focus the ask box.",
  search: "Search history", searchPlaceholder: "Search questions\u2026",
  groups: { today: "Today", yesterday: "Yesterday", week: "This week", earlier: "Earlier" },
  empty: "Questions you ask will be listed here.",
  noMatch: (q: string) => `No question matches \u201c${q}\u201d.`,
  yesterday: "Yesterday",
  deep: "Deep answer",
  quickHint: (mac: boolean) => (mac ? "\u2318K" : "Ctrl K"), quickHintLabel: (mac: boolean) => `Quick switcher: press ${mac ? "Command K" : "Control K"} anywhere`,
  allWorlds: "All worlds",
  delete: (q: string) => `Delete: ${q}`, deleteShort: "\u00d7",
  clear: "Clear history",
  clearConfirm: (n: number) => `Clear all ${n} saved ${n === 1 ? "question" : "questions"}? This can't be undone.`,
  clearConfirmLabel: "Confirm clearing history", clearYes: "Clear", clearNo: "Keep",
  entries: "Earlier questions",
  // Server-side history (release step 4): the one-time import of chats saved only in this browser.
  importOffer: (n: number) => `Import your ${n} saved chat${n === 1 ? "" : "s"} from this browser`,
  importYes: "Import",
  importNo: "Not now",
};

// A chat: its earlier questions and answers stacked above the latest, and follow-ups asked in it.
export const CHAT = {
  followupPlaceholder: "Ask a follow-up\u2026",
  newChat: "New chat",
  newChatHint: "Start a fresh conversation: the next question won't follow up this one.",
  understoodAs: "Understood as:",
  showEarlier: (n: number) => `Show ${n} earlier ${n === 1 ? "question" : "questions"}`,
  expand: (q: string) => `Show the answer to: ${q}`,
  collapse: (q: string) => `Hide the answer to: ${q}`,
  earlierLabel: "Earlier in this chat",
  noAnswer: "No answer was kept for this question.",
};

// The Ctrl+K quick switcher: jump back to a past question, or ask a new one.
export const QUICK = {
  title: "Quick switcher", search: "Search past questions or type a new one", placeholder: "Search or ask\u2026",
  list: "Matching questions", ask: (q: string) => `Ask: ${q}`, empty: "No past question matches.",
};

function until(resetsAt: string | undefined, now: Date): string {
  if (!resetsAt) return "";
  const mins = Math.max(0, Math.round((new Date(resetsAt).getTime() - now.getTime()) / 60000));
  return ` (in about ${Math.floor(mins / 60)}h ${mins % 60}m)`;
}

export function errorMessage(error: ApiError, ctx: { showInternals: boolean; resetsAt?: string; now?: Date }): Msg {
  const i = ctx.showInternals;
  switch (error.code) {
    case "budget_exhausted":
      return { text: `Today's ${i ? "Gemini requests are" : "question allowance is"} used up. `
        + `${i ? "They reset" : "It resets"} at midnight Pacific${until(ctx.resetsAt, ctx.now ?? new Date())}.`, settings: "usage" };
    case "upstream_unavailable":
      // The backend has no separate Ollama code: an outage is upstream_unavailable naming Ollama.
      if (/ollama/i.test(error.message))
        return i ? { text: "LORE can't reach Ollama. Start it, then ask again.", command: OLLAMA_START, retry: true }
          : { text: "LORE's search service isn't running. Start it, then ask again.", retry: true };
      return { text: `${i ? "Gemini" : "The answer service"} is busy right now. Try again in a minute.`, retry: true };
    case "busy":
      return { text: "LORE is still answering the previous question." };
    case "interrupted":
      return { text: "The connection dropped before the answer finished.", retry: true };
    case "unreachable":
      return { text: i ? "LORE isn't reachable. Check that `lore ui` is still running." : "LORE isn't reachable right now. Check your connection and try again.", retry: true };
    case "forbidden":
      return { text: i ? "This page isn't allowed to talk to LORE. Open it from the address lore ui printed." : "That isn't allowed. Reload the page and try again." };
    case "rate_limited":
      return { text: error.message || "Too many requests. Please wait a moment and try again.", retry: true };
    case "no_graph":
      return { text: error.message || "There's no graph yet. Process a book first." };
    case "bad_request":
      return { text: error.message || "That question couldn't be sent. Questions are 1 to 2,000 characters." };
    case "key_required":
      return { text: "Connect your AI provider to ask questions.", settings: "providers" };
    case "key_invalid":
      return { text: "Your AI provider refused your API key. Replace it to carry on.", settings: "providers" };
    case "model_refused":
      return { text: "The AI model declined to answer this. Try asking it another way." };
    case "too_large":
      return { text: "This answer was too large to keep in your history." };
    case "chat_not_found":
      return { text: "This chat is no longer in your history. Start a new chat to ask again." };
    default: {
      // A friendly server error quotes its reference already; otherwise add it when there is one.
      const text = error.message || "Something went wrong.";
      return { text: text.includes("Reference:") ? text : text + reference(error.request_id), retry: true };
    }
  }
}

// Theme picker (Settings, Appearance).
export const THEME = {
  system: "System",
  systemHint: "Follows your device",
};

// Sign-in, the waitlist and the public pages (multi-user mode).
// "Did you mean …?" under email fields (emailSuggest.ts).
export const EMAIL_SUGGEST = {
  didYouMean: "Did you mean",
  use: "Use it",
};

export const AUTH = {
  brand: "LORE",
  brandTag: "Reader",
  homeLabel: "LORE home",
  signIn: "Sign in",
  requestInvite: "Request an invite",
  // The night brand panel beside every sign-in page (a phone shows only the logo and the first line).
  brandLine: "Ask your books anything.",
  brandLineGlow: "Every answer checked against the page.",
  graphBookOfLife: "The Book of Life",
  signInTitle: "Welcome back",
  signInLead: "Sign in to pick up your reading where you left off.",
  invitedTitle: "You've been invited",
  invited: "Sign in any way below to create your account.",
  withGoogle: "Continue with Google",
  withGithub: "Continue with GitHub",
  or: "or continue with email",
  emailLabel: "Email address",
  emailPlaceholder: "you@example.com",
  sendLink: "Email me a sign-in link",
  sending: "Sending link…",
  // The sent state. It reads the same whoever asks, so it never says whether an address has an account.
  checkInbox: "Check your inbox",
  sentBefore: "We sent a sign-in link to ",
  sentAfter: ". It expires in an hour.",
  sentHint: "Not there? Check your Updates, Promotions and spam folders. If you were invited, use the same email you asked for the invite with: a link only goes to an address with an account or an invite.",
  didntGet: "Didn't get it?",
  resendIn: (s: number) => `Resend in ${s}s`,
  resend: "Resend link",
  resent: "A new link is on its way.",
  differentEmail: "Use a different email",
  agreeBefore: "By continuing, you agree to LORE's ",
  agreeAnd: " and ",
  agreeAfter: ".",
  termsLink: "Terms",
  privacyLink: "Privacy Policy",
  newHere: "New to LORE?",
  emailMissing: "Enter your email address.",
  invalidEmail: "That doesn't look like an email address.",
  rateLimited: "Too many requests. Please try again in a little while.",
  sendFailed: "The request couldn't be sent. Check your connection and try again.",
  errors: {
    oauth_failed: "Sign-in with that provider didn't complete. Please try again.",
    oauth_denied: "Sign-in was cancelled.",
    email_unverified: "That provider didn't give us a verified email address, so we can't sign you in with it.",
    link_invalid: "That sign-in link has expired or was already used. Ask for a new one.",
    account_disabled: "This account is not active.",
  } as Record<string, string>,
  waitlistTitle: "Request an invite",
  waitlistLead: "LORE is invite-only while it's in beta. Leave your email and we'll write when there's a place.",
  waitlistDone: "You're on the list",
  haveAccount: "Already invited?",
  waitlistUnknown: "We don't have an account for that sign-in yet. LORE is invite-only while it's in beta, so request an invite below.",
  readingLabel: "What are you reading? (optional)",
  // Pressing the button is the consent: the line says plainly what it allows.
  consentLine: "We’ll email you once, when your invite is ready. Nothing else.",
  submit: "Request an invite",
  submitting: "Sending…",
  thanks: "Thanks. We'll email you when there's a place for you.",
  spamHint: "Your invite will come from login@jrvn.site. LORE is new, so it may land in your spam folder: if it isn't in your inbox, look there and mark it \"Not spam\".",
  signOut: "Sign out",
  account: "Account",
  admin: "Admin",
  back: "Back",
  privacy: "Privacy",
  terms: "Terms",
  notFound: "There's nothing at this address.",
};

// Connecting an AI provider (multi-user mode): the onboarding screen ("Connect your AI provider") and the provider and
// usage panels the Settings popup shows. Prices are US dollars per million tokens, input / output.
export const PROVIDERS = {
  connectTitle: "Connect your AI provider",
  replaceTitle: "Your AI provider needs a new key",
  rejected: "Your provider refused your saved key. It may have been deleted or expired. Paste a new one to carry on; your paused books continue once it works.",
  names: { gemini: "Gemini", anthropic: "Claude", openai: "OpenAI", openai_compatible: "Local model" } as Record<string, string>,
  makers: { gemini: "Google", anthropic: "Anthropic", openai: "OpenAI" } as Record<string, string>,
  getKey: { gemini: "Get a free key from Google AI Studio", anthropic: "Get a key: console.anthropic.com → API Keys",
    openai: "Get a key: platform.openai.com → API keys" } as Record<string, string>,
  getKeyUrl: { gemini: "https://aistudio.google.com/app/apikey", anthropic: "https://console.anthropic.com/settings/keys",
    openai: "https://platform.openai.com/api-keys" } as Record<string, string>,
  cost: { gemini: "Free tier: about 1,000 requests a day, resetting at midnight Pacific.",
    anthropic: "Billed to your own account by the provider.", openai: "Billed to your own account by the provider." } as Record<string, string>,
  fieldLabel: (name: string) => `${name} API key`,
  placeholder: "Paste your key here",
  save: "Check and save",
  checking: "Checking…",
  errors: {
    key_format: "That doesn't look like a key for this provider. Copy the whole key and paste it again.",
    key_invalid: "The provider didn't accept that key. Check you copied all of it, or create a new one.",
    rate_limited: "Too many tries. Please wait a while and try again.",
    unreachable: "LORE isn't reachable right now. Check your connection and try again.",
    bad_request: "That choice couldn't be saved. Please try again.",
  } as Record<string, string>,
  saveFailed: "That couldn't be saved. Please try again.",
  modelLabel: "Model",
  fastModelLabel: "Model for short steps (optional)",
  fastModelSame: "Same as above",
  fastModelHint: "Searching, splitting questions and checking answers can run on a cheaper model.",
  openaiSuggested: "Suggested: the cheapest general model your key lists. You can pick another.",
  claudeModels: [
    { id: "claude-sonnet-5-5", name: "Claude Sonnet 5.5", price: "$2 in · $10 out per million tokens" },
    { id: "claude-opus-5-5", name: "Claude Opus 5.5", price: "$4 in · $20 out per million tokens" },
    { id: "claude-haiku-5-5", name: "Claude Haiku 5.5", price: "$0.10 in · $0.50 out per million tokens" },
  ],
  priceHeading: "Price",
  priceExplain: "\u201cIn\u201d is what LORE sends the model (passages and your question); \u201cout\u201d is what it writes back. A million tokens is roughly 750,000 words.",
  novelEstimate: "Estimate, not a measurement: processing a typical novel (about 100,000 words) uses roughly 1.2 million tokens, about $5 on Sonnet 5.5, $10 on Opus 5.5 or $0.30 on Haiku 5.5. Each question uses far fewer.",
  saved: "Key saved.",
  startReading: "Start reading",
  continue: "Continue",
  cancel: "Cancel",
  // Settings: connected providers.
  section: "AI providers",
  active: "In use",
  use: (name: string) => `Use ${name}`,
  endingIn: (last4: string) => `Key ending in …${last4}`,
  needsReplacing: "The provider refused this key. Replace it to carry on.",
  unchecked: "Not confirmed yet: it will be checked on your next question.",
  replace: "Replace key",
  remove: "Remove",
  removeConfirm: (name: string) => `Remove your ${name} key? If it is the one in use, LORE switches to another connected provider, or stops until you add one.`,
  removeYes: "Remove key",
  addAnother: "Add another provider",
  // Gemini: the paid-plan switch and the hint.
  geminiPaid: "I'm on a paid Gemini plan",
  geminiPaidHelp: "Removes LORE's free-tier daily limit and shows token usage and estimated cost instead. Google bills you for usage.",
  geminiPaidCost: "Paid plan: Google bills your account for usage. No LORE daily limit.",
  geminiPaidHint: "Your key seems to be on a paid plan. Turn on 'I'm on a paid Gemini plan' to remove LORE's daily limit.",
  dismiss: "Dismiss",
};

// The two-step onboarding screen (KeyOnboarding): choose a provider, then add its key. Titles, errors, the model
// picker and the prices come from PROVIDERS above, so onboarding and Settings say the same things.
export const ONBOARD = {
  progressLabel: "Progress",
  stepOf: (n: number, total: number) => `Step ${n} of ${total}`,
  steps: ["Choose a provider", "Add your key"],
  chooseLead: "LORE answers from your books with an AI model, using your own key. Pick one to start.",
  providersLabel: "AI provider",
  marks: { gemini: "G", anthropic: "C", openai: "O" } as Record<string, string>,
  pitch: { gemini: "Free tier, about 1,000 requests a day", anthropic: "Best answers · billed by Anthropic",
    openai: "Use your OpenAI account" } as Record<string, string>,
  freeBadge: "Free to start",
  continue: "Continue",
  changeProvider: "Change provider",
  keyTitle: (name: string) => `Add your ${name} key`,
  keyLead: { gemini: "Create a free key in Google AI Studio, then paste it below.",
    anthropic: "Create a key in the Anthropic Console, then paste it below.",
    openai: "Create a key on the OpenAI platform, then paste it below." } as Record<string, string>,
  getKeyAt: { gemini: "Get a key at aistudio.google.com", anthropic: "Get a key at console.anthropic.com",
    openai: "Get a key at platform.openai.com" } as Record<string, string>,
  newTab: "(opens in a new tab)",
  showKey: "Show key", hideKey: "Hide key",
  check: "Check and continue",
  connected: (name: string) => `Your ${name} key works.`,
  savedUnchecked: "Key saved.",
  chooseHint: "You can change this anytime in Settings.",
  seePrices: "See prices",
  geminiPrices: "Gemini's free tier allows about 1,000 requests a day, resetting at midnight Pacific. On a paid Google plan, Google bills your account for usage.",
  openaiPrices: "OpenAI bills your own account at its published prices for the model you pick. Searching and checking can run on a cheaper model.",
  footer: "Your key is encrypted and only used for your requests. You can change provider anytime in Settings.",
};

// Settings: what the user has used, and their own optional daily token cap (Claude and OpenAI).
export const USAGE = {
  section: "Usage",
  requestsToday: (used: number, limit: number) => `Gemini requests today: ${used.toLocaleString("en")} / about ${limit.toLocaleString("en")}`,
  resets: "The free tier resets at midnight Pacific.",
  tokens: (label: string, tokens: number) => `${label}: ${tokens.toLocaleString("en")} tokens`,
  today: "Today", month: "This month",
  cost: (usd: number) => `about $${usd > 0 && usd < 0.01 ? "0.01" : usd.toFixed(2)} (estimate)`,
  capLabel: "Daily token cap",
  capHint: "Optional. When today's tokens reach it, questions stop and books wait until midnight Pacific.",
  capOff: "Off",
  capSave: "Save cap",
  capClear: "Turn off",
  capReached: "Today's token cap is reached.",
  capInvalid: "Enter a whole number of tokens, or turn the cap off.",
};

// Before a book is processed on a paid provider (Claude, OpenAI).
export const ESTIMATE = {
  text: (tokens: number, usd: number | null) =>
    `Processing this book should use about ${(tokens / 1e6).toFixed(1)} million tokens${usd != null ? `, roughly $${usd.toFixed(2)}` : ""}, billed to your own account. This is an estimate; nothing has started yet.`,
  confirm: "Process it",
};

// The admin page.
export const ADMIN = {
  title: "Admin",
  forbidden: "This page is for administrators.",
  loadFailed: "Couldn't load this. Reload the page to try again.",
  waitlist: "Waitlist",
  noRequests: "No requests yet.",
  columns: { email: "Email", reading: "Reading", requested: "Requested", status: "Status", actions: "" },
  status: { pending: "Pending", invited: "Invited", declined: "Declined" } as Record<string, string>,
  approve: "Approve",
  decline: "Decline",
  approved: (email: string) => `Invitation sent to ${email}. Mail from a new domain often lands in spam, so you may want to tell them to check there.`,
  declined: (email: string) => `Declined ${email}.`,
  actionFailed: "That didn't work. Nothing was changed.",
  invites: "Invites",
  invitesLead: "Make a code to hand to someone directly. It's shown once.",
  days: "Valid for (days)",
  createInvite: "Create invite",
  inviteCode: "Invite code",
  inviteLink: "Sign-in link",
  copy: "Copy",
  copied: "Copied",
  users: "Users",
  userColumns: { email: "Email", name: "Name", role: "Role", status: "Status", joined: "Joined", key: "AI key", today: "Requests today", actions: "" },
  reports: "Reported answers",
  noReports: "No reports yet.",
  reportColumns: { when: "When", email: "Email", question: "Question", note: "Note", status: "Status", actions: "" },
  reportStatus: { open: "Open", resolved: "Resolved" } as Record<string, string>,
  openTrace: "Open trace",
  resolve: "Resolve",
  traceGone: "This trace has expired (traces are kept 30 days).",
  traceTitle: "Trace",
  traceQuestion: "Question",
  traceDecomposition: "Decomposition",
  traceCalls: (n: number) => `Model calls (${n})`,
  traceAnswer: "Answer",
  traceError: "Error",
  tracePrompt: "Prompt",
  traceReply: "Reply",
  traceClose: "Close trace",
  hasKey: "Saved", noKey: "None",
};

// The entity profile's introduction under a reading position (written only from what has been read).
export const PROFILE = {
  introLabel: "Introduction so far",
  introHint: "Written only from what you have read so far.",
};


// "Report this answer" under each answer (release step 4).
export const REPORT = {
  link: "Report this answer",
  title: "Report this answer",
  lead: "Tell us what was wrong, if you like. The report includes this question's record, so we can see how the answer was made.",
  noteLabel: "What was wrong? (optional)",
  send: "Send report",
  sending: "Sending…",
  cancel: "Cancel",
  thanks: "Thanks. Your report was sent.",
  failed: "The report couldn't be sent. Please try again.",
};

// Release step 6: the mailed sign-in link opens this page; only its button spends the link (mail scanners open links too).
export const SIGNIN_LINK = {
  title: "Continue signing in",
  lead: "Press the button to finish signing in to LORE. The link works once.",
  why: "We ask for this one click so that a mail scanner opening the link can't use it up before you do.",
  button: "Continue signing in",
  missing: "This sign-in link is incomplete. Ask for a new one.",
  again: "Ask for a new link",
};

// The consent page an MCP client (claude.ai, Claude Desktop, Claude Code) sends the reader to (/oauth/consent).
export const CONSENT = {
  title: (name: string) => `${name} wants to read your LORE library`,
  titleUnnamed: "An app wants to read your LORE library",
  lead: "If you allow it, it can:",
  can: [
    "Search your books and read the characters, places and connections LORE found in them",
    "Ask LORE questions, which uses your own AI provider key and allowance",
  ],
  cannot: "It can't change your library, and it can't see your account, your settings or your keys. Your reading position still applies.",
  back: (host: string) => `Allowing sends you back to ${host}.`,
  allow: "Allow",
  allowing: "Connecting…",
  cancel: "Cancel",
  later: "You can disconnect it any time in Settings, under MCP connector.",
  loading: "Loading the request…",
  expired: "This connection request has expired or isn't valid. Start connecting again from your app.",
  failed: "That didn't work. Try again.",
};

// Release step 6: deleting one's own account (account menu) and the admin's user controls.
export const ACCOUNT_DELETE = {
  open: "Delete my account",
  title: "Delete your account",
  lead: "This deletes your library (books, graph and history), your saved AI provider keys and your sign-ins. It can't be undone.",
  confirmLabel: (email: string) => `Type ${email} to confirm`,
  confirm: "Delete my account for good",
  deleting: "Deleting…",
  cancel: "Cancel",
  failed: "The account couldn't be deleted. Please try again.",
};

// The Settings popup: one dialog over the app (never a page), opened from the ⚙ button, the account menu, or a
// `#settings/<tab>` link. Every string the popup and its tabs show, except the provider and usage panels' own.
export const SETTINGS = {
  title: "Settings",
  open: "Settings",
  close: "Close settings",
  tabsLabel: "Settings sections",
  tabs: {
    account: "Account", providers: "AI providers", usage: "Usage", appearance: "Appearance", reading: "Reading",
    mcp: "MCP connector", data: "Your data", admin: "Admin",
  } as Record<string, string>,
  leads: {
    account: "Who you are, how you sign in, and where you're signed in.",
    providers: "The AI provider LORE uses for your books and questions, under your own key.",
    providersLocal: "The model LORE uses for your books and questions: one running on your own computer, or a cloud provider set in lore.toml.",
    usage: "What you've used today and this month.",
    appearance: "How LORE looks on this device.",
    reading: "How LORE opens and answers, on this device.",
    mcp: "Use your LORE library from Claude Desktop, Claude Code or any MCP client.",
    data: "Take your data with you, or delete it.",
    dataLocal: "Your library is on this computer. Here's where, and how to back it up.",
    admin: "Waitlist, invites, users and reports.",
  } as Record<string, string>,
  // Account
  name: "Name", email: "Email", noName: "Not set",
  methods: "Sign-in methods",
  methodNames: { google: "Google", github: "GitHub", email: "Email link" } as Record<string, string>,
  linkedSince: (when: string) => `Linked ${when}`,
  justNow: "just now",
  onDate: (date: string) => `on ${date}`,
  emailAlways: (email: string) => `You can always sign in with a link emailed to ${email}.`,
  connect: (name: string) => `Connect ${name}`,
  connectHint: (email: string) => `Sign in with the account that uses ${email}; it is linked to this account by that address.`,
  devices: "Signed-in devices",
  thisDevice: "This device",
  lastActive: (when: string) => `Last active ${when}`,
  signedInAt: (when: string) => `Signed in ${when}`,
  revoke: "Sign out",
  revokeLabel: (device: string) => `Sign out ${device}`,
  revokeOthers: "Sign out of other devices",
  revokedOthers: (n: number) => (n === 1 ? "Signed out of 1 other device." : `Signed out of ${n} other devices.`),
  onlyThisDevice: "You're signed in on this device only.",
  devicesFailed: "Your devices couldn't be loaded. Try again.",
  revokeFailed: "That device couldn't be signed out. Try again.",
  signOutHere: "Sign out of this device",
  // Usage (local mode: the Gemini daily budget)
  geminiToday: (left: number, limit: number) => `Gemini requests left today: ${left.toLocaleString("en")} of ${limit.toLocaleString("en")}`,
  requestsToday: (left: number, limit: number) => `Requests left today: ${left.toLocaleString("en")} of ${limit.toLocaleString("en")}`,
  perModel: (model: string, count: number, limit: number) => `${model}: ${count.toLocaleString("en")} of ${limit.toLocaleString("en")} used`,
  resets: (time: string) => `Resets at midnight Pacific (${time} here).`,
  localModels: "This library uses local models: there is no daily budget.",
  billed: (provider: string) => `This library runs on ${provider}, billed to your own account: LORE keeps no daily request limit.`,
  geminiNoneYet: "No Gemini requests yet today.",
  noneYet: "No requests yet today.",
  usageUnavailable: "Usage isn't available right now.",
  // Appearance
  theme: "Theme",
  themeBasics: "System, light and dark",
  themeGroups: { dark: "Dark themes", light: "Light themes" } as Record<string, string>,
  motion: "Motion",
  motionOptions: { system: "Follow my device", reduce: "Reduce motion" } as Record<string, string>,
  motionHint: "Reduce motion stops animations and the answer's streaming effect, whatever your device says.",
  // Reading
  world: "World to open in",
  worldHint: "The same choice as the World menu in the top bar.",
  allWorlds: "All worlds",
  position: "Reading progress",
  positionHint: "Mark each book finished, reading (with the chapter you've reached) or not started. LORE only uses what you've read; every book counts as finished until you say otherwise.",
  positionOpen: "Open your progress",
  steps: "Show how this was found",
  stepsHint: "Open the steps panel under each answer by default.",
  booksHeading: "Books",
  autoProcess: "Process new books automatically",
  autoProcessHint: "When off, an added book is ready to read, and you set it up when you want to ask about it.",
  depth: "Default answer depth",
  depthHint: "The same choice as Deep dive under the question box.",
  depthOptions: { auto: "Auto", deep: "Deep on", focused: "Deep off" } as Record<string, string>,
  internals: "Show internals",
  internalsHint: "Model names, request counts and technical errors. This browser only; lore.toml's [web] show_internals is the default.",
  // MCP connector
  mcpWhat: "LORE runs an MCP server on this computer. Connect it and Claude (or any MCP client) can search your library, look up characters and walk the graph, with your reading position applied.",
  mcpWhatHosted: "An MCP connector lets Claude Desktop, Claude Code or any MCP client search your library, look up characters and walk the graph, with your reading position applied.",
  mcpDesktop: "Claude Desktop",
  mcpDesktopHint: "Add this to claude_desktop_config.json (Settings, Developer, Edit Config), then restart Claude Desktop.",
  mcpCode: "Claude Code",
  mcpCodeHint: "Run once in a terminal. Claude Code starts LORE itself when it needs it.",
  mcpHttp: "HTTP",
  mcpHttpHint: "For clients that connect over HTTP. Start the server, then point the client at the address. Loopback only.",
  mcpHttpClaude: "Then, for Claude Code:",
  mcpHttpCommand: "the HTTP start command", mcpHttpAddress: "the HTTP address", mcpCodeHttp: "the Claude Code HTTP command",
  mcpCheck: "Check",
  mcpChecking: "Checking…",
  mcpOk: "The MCP server starts here.",
  mcpFailed: "The MCP server can't start here.",
  mcpCheckFailed: "The check couldn't run. Is LORE still running?",
  mcpNoLibrary: "No library was found at this data directory yet.",
  mcpTools: (n: number) => `The ${n} tools it exposes`,
  mcpLoading: "Loading the connection details…",
  // MCP connector, hosted accounts
  mcpAddress: "Server address",
  mcpAddressLabel: "the MCP server address",
  mcpTokens: "Access tokens",
  mcpTokensHint: "A token lets one MCP client read your library: search it, look up characters and ask questions on your own AI provider key. It can't change anything or see your account settings. Make one per app, and revoke any you no longer use.",
  mcpTokenName: "Token name",
  mcpTokenNamePlaceholder: "e.g. Claude Code on my laptop",
  mcpCreate: "Create token",
  mcpCreating: "Creating…",
  mcpTokenOnce: "Copy this token now. It won't be shown again.",
  mcpTokenLabel: "the new token",
  mcpTokenNone: "No tokens yet.",
  mcpTokenMax: (n: number) => `You have ${n} tokens, the most allowed. Revoke one to make another.`,
  mcpTokenWhen: (created: string, used: string | null) => `Created ${created}, ${used ? `last used ${used}` : "never used"}`,
  mcpTokenPrefix: (prefix: string) => `${prefix}…`,
  mcpTokenRevoke: "Revoke",
  mcpTokenRevokeLabel: (name: string) => `Revoke ${name}`,
  mcpTokenFailed: "The token couldn't be made. Try again.",
  mcpTokenNameNeeded: "Give the token a name first.",
  mcpTokensFailed: "Your tokens couldn't be loaded. Try again.",
  mcpRevokeFailed: "That token couldn't be revoked. Try again.",
  mcpSetup: "Connect a client",
  mcpSetupHint: "Each snippet has the server address filled in. Create a token first and they include it; otherwise put your token where it says <your token>.",
  mcpSetupCode: "Claude Code",
  mcpSetupCodeHint: "Run once in a terminal.",
  mcpSetupJson: "Any MCP client (JSON config)",
  mcpSetupJsonHint: "For clients configured with an mcpServers file, such as a project's .mcp.json.",
  mcpSetupCursor: "Cursor",
  mcpSetupCursorHint: "Add this to ~/.cursor/mcp.json (or the project's .cursor/mcp.json).",
  mcpTokenPlaceholder: "<your token>",
  mcpCheckHosted: "LORE's MCP server is ready.",
  mcpClaudeAi: "claude.ai and Claude Desktop",
  mcpClaudeAiSteps: [
    "In claude.ai, open Settings, then Connectors, and choose Add custom connector.",
    "Name it LORE and paste the server address above. Leave the advanced settings empty.",
    "Claude opens a LORE page: sign in if asked, then choose Allow.",
    "Claude Desktop uses the same connectors as your claude.ai account.",
  ],
  mcpClaudeAiOff: "Connecting from claude.ai needs this LORE server on an https address. Access tokens work everywhere else.",
  mcpConnections: "Connected apps",
  mcpConnectionsHint: "Apps you allowed from a LORE consent page. Disconnecting one ends its access at once.",
  mcpConnectionsNone: "No apps connected yet.",
  mcpConnectionWhen: (created: string, used: string | null) => `Connected ${created}, ${used ? `last used ${used}` : "not used yet"}`,
  mcpDisconnect: "Disconnect",
  mcpDisconnectLabel: (name: string) => `Disconnect ${name}`,
  mcpConnectionsFailed: "Your connected apps couldn't be loaded. Try again.",
  mcpDisconnectFailed: "That app couldn't be disconnected. Try again.",
  copy: "Copy", copied: "Copied",
  // Your data
  download: "Download my data",
  downloadHint: "A zip of your chats (every question and answer) and your books' details: titles, authors, series and worlds. Your AI provider keys are never included.",
  downloading: "Preparing…",
  downloadFailed: "Your data couldn't be downloaded. Try again.",
  libraryAt: "Your library lives here",
  chatsAt: "Your chats are kept here",
  backup: "To back it up",
  backupHint: "Stop lore ui and any lore mcp first, then copy the folder. To restore, put it back in the same place.",
  // Admin
  adminLink: "Open the admin page",
  openTab: (tab: string) => `Open ${tab} in Settings`,
  adminHint: "Opens in this tab.",
};

// A friendly server error carries a reference the user can quote.
export const reference = (id?: string) => (id ? ` Reference: ${id}` : "");

// Release step 6: the admin page's user controls and its log of admin actions.
export const ADMIN_USERS = {
  disable: "Disable", enable: "Enable", revoke: "Sign out everywhere", remove: "Delete",
  confirmRemove: (email: string) => `Delete ${email} and all their data? This can't be undone.`,
  yes: "Yes, delete", cancel: "Cancel",
  disabled: (email: string) => `${email} is disabled and signed out.`,
  enabled: (email: string) => `${email} can sign in again.`,
  revoked: (email: string) => `${email} is signed out everywhere.`,
  removed: (email: string) => `${email} was deleted.`,
  events: "Admin log", noEvents: "No admin actions yet.",
  eventColumns: { when: "When", admin: "Admin", action: "Action", target: "User" },
};

// The public homepage (release step 7): every string from docs/design/homepage.html, word for word. A segment list
// is a run of text with inline marks: a string is plain text; {cite} a citation chip; {mark} a highlighted quote;
// {b}, {i}, {em} bold, the glow-coloured relation and an emphasised title.
export type Seg = string | { cite: string } | { mark: string } | { b: string } | { i: string } | { em: string };

export const HOME = {
  title: "LORE · Ask your books",
  brand: "LORE",
  brandTag: "Reader",
  brandLabel: "LORE home",
  navLabel: "Main",
  navHow: "How it works",
  navBeta: "The beta",
  signIn: "Sign in",
  requestInvite: "Request an invite",
  openLore: "Open LORE",
  githubUrl: "https://github.com/Jatin-Roopchandani/LORE",
  githubLabel: "LORE on GitHub",
  github: "GitHub",
  eyebrow: "Private beta",
  headline: "Every story is a web.",
  headlineGlow: "LORE draws it.",
  lede: "Ask about the books you own. LORE answers from the text, cites every sentence, and lights up the people and links behind the answer.",
  seeHow: "See how it answers",
  heroGraphLabel: "A graph of the first two chapters of A Study in Scarlet: Watson meets Stamford at the Criterion Bar, Stamford introduces him to Sherlock Holmes, and the two share rooms at 221B Baker Street.",
  heroGraph: {
    watson: "John Watson", stamford: "Stamford", criterion: "Criterion Bar", lab: "the hospital laboratory",
    afghanistan: "Afghanistan", maiwand: "Battle of Maiwand", murray: "Murray", baker: "221B Baker Street",
    lestrade: "Lestrade", yard: "Scotland Yard", holmes: "Sherlock Holmes",
    meetsAgain: "meets again", introduces: "introduces", sharesRooms: "shares rooms with",
  },
  youAsked: "You asked",
  scrollCue: "Scroll to see how it answers",

  howTitle: "How LORE answers a question",
  howIntro: ["Five steps, the same for every book you add. Here's one question about ", { em: "A Study in Scarlet" }, "."] as Seg[],
  steps: [
    { n: "01 · YOU ASK", h: "Ask it like you'd ask a friend who's read the book.", p: "Vague, specific, about one chapter or the whole series. LORE splits it into the parts that need answering." },
    { n: "02 · IT SEARCHES THE GRAPH", h: "It finds the people, places and links that matter.", p: "Every book becomes a map of who knows whom, where things happen and what happens when. The answer starts there, not with a guess." },
    { n: "03 · IT READS THE PASSAGES", h: "It goes back to the text.", p: "The exact passages behind those links are pulled from the book, and every fact must quote one." },
    { n: "04 · IT CHECKS EVERY SENTENCE", h: "A second pass cuts anything the book doesn't say.", p: "Every fact is checked against its passage. What the book doesn't say is cut, and you never see it." },
    { n: "05 · IT WRITES THE ANSWER", h: "Then it tells you, like a reader would.", p: "The checked facts become a short answer and a few clear paragraphs, every sentence cited. Where it offers its own reading, it says so." },
  ],
  stepsLabel: "Steps",
  stepDot: (n: number) => `Step ${n}`,
  // Read out when the scene moves to a step (the pinned card changes without a page change).
  stepNow: (n: number, total: number, heading: string) => `Step ${n} of ${total}: ${heading}`,
  progressLabel: "Step",
  progress: ["Ask", "Graph", "Passages", "Checked", "Written"],
  howQuestion: "How did Watson meet Sherlock Holmes?",
  graphLabel: "The graph",
  miniGraphLabel: "Watson met Stamford at the Criterion Bar; Stamford introduced him to Holmes",
  miniGraph: {
    watson: "Watson", stamford: "Stamford", holmes: "Sherlock Holmes", criterion: "Criterion Bar",
    afghanistan: "Afghanistan", baker: "Baker Street", lab: "the laboratory",
  },
  fromBook: "From the book",
  passages: [
    { text: ["“…I was standing at the ", { mark: "Criterion Bar" }, ", when some one tapped me on the shoulder, and turning round I recognized ", { mark: "young Stamford" }, ", who had been a dresser under me at Barts.”"] as Seg[], where: "A Study in Scarlet · ch. 1" },
    { text: ["“", { mark: "Dr. Watson, Mr. Sherlock Holmes" }, ",” said Stamford, introducing us."] as Seg[], where: "A Study in Scarlet · ch. 1" },
  ],
  checkedLabel: "The answer, checked",
  checked: [
    ["Watson runs into Stamford, who had been a dresser under him at Barts, at the Criterion Bar. ", { cite: "1" }] as Seg[],
    ["Stamford takes him to the hospital laboratory and introduces him to Sherlock Holmes. ", { cite: "2" }] as Seg[],
  ],
  cutClaim: "Holmes had already heard of Watson’s service.",
  cutWhy: "Cut: no passage says so",
  tick: "✓",
  cross: "✕",
  writtenLabel: "The written answer",
  shortAnswerLabel: "Short answer",
  shortAnswer: ["Through Stamford: an old dresser of Watson’s from Barts, met by chance at the Criterion Bar, who knew a man at the hospital laboratory looking for someone to share rooms. ", { cite: "1" }, { cite: "3" }] as Seg[],
  written: [
    ["Back in London and short of money, Watson was standing at the Criterion Bar when someone tapped him on the shoulder: young Stamford, who had been a dresser under him at Barts. ", { cite: "1" }, " When Watson said he was looking for cheap lodgings, “That’s a strange thing,” Stamford remarked: he was the second man that day to say so. The first was a fellow at the chemical laboratory up at the hospital, who couldn’t find anyone to go halves with him on some rooms. ", { cite: "3" }] as Seg[],
    ["Stamford took him there. “Dr. Watson, Mr. Sherlock Holmes,” he said, introducing them, and Holmes, gripping his hand, told him at once that he had been in Afghanistan. ", { cite: "2" }] as Seg[],
  ],
  readingKind: "LORE’s reading",
  reading: "The first thing Holmes ever does in the book is read Watson at a glance. Watson’s astonishment is the reader’s introduction to his method.",

  whyTitle: "Not another chatbot that skimmed the summary",
  whySub: "LORE only knows what's in the books you give it, and it shows its work.",
  features: [
    { num: "01", title: "Checked against the page", body: "Every sentence cites the passage it stands on, and a second pass cuts anything the passage doesn’t say. What you read, you can check.",
      eg: ["“You have been in Afghanistan, I perceive.” "] as Seg[], egNote: "ch. 1 · cited" },
    { num: "02", title: "Answers that think", body: "Ask why, or how someone changed. You get LORE’s reading and the other side, each labelled, and what the books leave open.",
      eg: [{ b: "LORE’s reading" }, " · ", { b: "The other side" }, " · ", { b: "What the books don’t settle" }] as Seg[] },
    { num: "03", title: "Explore the graph", body: "Characters, places and groups, and how they connect. Click any link to read the passage behind it.",
      eg: ["Watson —", { i: "meets again" }, "→ Stamford —", { i: "introduces" }, "→ Holmes"] as Seg[] },
    { num: "04", title: "Spoiler-safe", body: "Tell LORE which chapter you’re on. Answers, the graph and every character profile stop there, so nothing ahead leaks out.",
      eg: ["Your progress: ", { b: "Ch. 2" }, " · nothing past it"] as Seg[] },
    { num: "05", title: "Your private library", body: "Your books stay in your own library, read with your own key. Nothing is shared between readers.",
      eg: ["EPUB or PDF · books you own"] as Seg[] },
  ] as { num: string; title: string; body: string; eg: Seg[]; egNote?: string }[],

  betaTitle: "How the beta works",
  betaSub: "Invite-only for now, while we let readers in in small groups.",
  betaSteps: [
    { b: "Request an invite", span: "Leave your email. We'll send a sign-in link when your spot opens." },
    { b: "Bring your own AI key", span: "Connect a key from your AI provider, so your questions run on your own account. Gemini (including its free tier), Claude and OpenAI all work today." },
    { b: "Add a book you own", span: "EPUB or PDF, up to 50 MB. LORE reads it once, then you can explore it and ask anything." },
  ],
  formTitle: "Request an invite",
  emailLabel: "Email",
  emailPlaceholder: "you@example.com",
  readingLabel: "What are you reading?",
  optional: "(optional)",
  readingPlaceholder: "The Wheel of Time, book 4",
  consentLine: "We’ll email you once, when your invite is ready. Nothing else.",
  submit: "Request an invite",
  sending: "Sending…",
  done: "You’re on the list ✓",
  doneNote: "We’ll email your invite from login@jrvn.site. LORE is new, so check your spam folder if it isn’t in your inbox.",
  // The form's own messages (the mockup's form only said thanks).
  invalidEmail: "That doesn't look like an email address. Check it and try again.",
  rateLimited: "Too many requests from here just now. Please try again in a little while.",
  offline: "We couldn't reach LORE. Check your connection and try again.",
  failed: "Something went wrong sending that. Please try again.",

  copyright: "© 2026 LORE",
  privacy: "Privacy",
  terms: "Terms",
};

// The blog and FAQ (web/content): pre-rendered written pages in the homepage's style.
export const BLOG = {
  title: "Blog",
  docTitle: "Blog · LORE",
  lede: "Notes on reading with LORE: asking about books without spoilers, using your library from Claude, and how it works.",
  byline: "By Jatin Roopchandani",
  back: "← All posts",
  faqLink: "Questions about LORE? Read the FAQ",
  notFound: "Post not found",
  footerBlog: "Blog",
  footerFaq: "FAQ",
};

// Privacy and terms (release step 7): short, plain and accurate to how LORE works. A section is a heading and its
// paragraphs; a paragraph given as a list of strings is a bulleted list.
export interface LegalSection { h: string; body: (string | string[])[] }
export const LEGAL = {
  updatedLabel: "Last updated",
  updated: "5 November 2026",
  // TODO(user): confirm this address exists and is read before the beta opens.
  contact: "privacy@jrvn.site",
  privacy: {
    title: "Privacy",
    docTitle: "Privacy · LORE",
    lede: "What LORE keeps about you, where it goes, and how to delete it, in plain English.",
    sections: [
      { h: "What we store", body: [[
        "Your account: your email address and your name.",
        "How you sign in: the Google or GitHub account, or the email address, linked to your account.",
        "Your books, in your own library, and everything LORE makes from them: the text, the graph of people, places and events, and the search index. Nothing is shared between readers.",
        "Your chats: the questions you ask and LORE’s answers.",
        "A trace of each question, for 30 days: your question, the book passages LORE read and the AI model’s replies, so that an answer you report can be looked into. Only LORE’s administrators can read traces.",
        "Reports you send with “Report this answer”, and your note.",
        "Usage counts: how many AI requests you make each day.",
        "Your AI key, encrypted. After you add it, LORE only ever shows its last four characters.",
        "Waitlist requests: your email and, if you tell us, what you’re reading.",
      ]] },
      { h: "Where it goes", body: [
        "Your books and questions go to your own AI provider, under your own key: Gemini (Google), Claude (Anthropic) or OpenAI, whichever you connect. To build a book’s graph, LORE sends the book’s text; when you ask, it sends your question and the passages it found. Your provider’s terms cover what it receives: on Gemini’s free tier, for example, Google may use it to improve its products.",
        "The search index (the embeddings) is made on our own server, not by an outside service.",
        "Sign-in and invite emails are sent through Resend, an email delivery service, which receives your email address to deliver them. If you sign in with Google or GitHub, they tell us your email address and name.",
        "Our server keeps logs of requests, including your IP address, to keep LORE running and safe.",
        "Nothing is sold or shared. There are no ads and no third-party analytics.",
      ] },
      { h: "Cookies", body: [
        "Two cookies, both needed to sign you in: a session cookie that keeps you signed in, and a CSRF cookie that stops other sites from making requests as you. While you sign in with Google or GitHub, one more cookie holds that sign-in for up to 10 minutes. There are no tracking cookies.",
        "Your browser also keeps a few display choices, such as your theme, on your own device.",
      ] },
      { h: "Keeping and deleting", body: [
        "Traces are deleted after 30 days.",
        "You can remove your AI key at any time from the account menu.",
        "Deleting a chat hides it at once and deletes its traces. Its text is removed for good when your history needs the room, or when you delete your account.",
        "“Delete my account”, in the account menu, removes everything: your library and books, chats, traces, reports, usage counts, your key and your sign-ins. A waitlist request under your email is anonymised.",
      ] },
      { h: "Contact", body: ["Questions about your data, or a request to see or delete it: write to privacy@jrvn.site."] },
    ] as LegalSection[],
  },
  terms: {
    title: "Terms",
    docTitle: "Terms · LORE",
    lede: "The few rules of LORE’s beta, in plain English.",
    sections: [
      { h: "The beta", body: [
        "LORE is in a private, invite-only beta. It is provided as is: it may have bugs or get things wrong, and it may change or stop at any time.",
        "Answers are written by an AI model from your books. LORE cites the passages behind every sentence, so check anything that matters against them.",
        "If these terms change, the date at the top changes too.",
      ] },
      { h: "Your books", body: [
        "Upload only books you own, for your own personal use. Your books stay yours: LORE uses them only to answer your questions.",
      ] },
      { h: "Your AI key", body: [
        "You are responsible for your AI key and its usage, including any limits or charges from your provider. LORE uses it only for your own books and questions.",
      ] },
      { h: "Fair use", body: [
        "Use LORE as a reader would. No abuse and no scraping: no automated or bulk requests, no attempts to reach other readers’ data, and nothing that overloads or attacks the service.",
      ] },
      { h: "Accounts", body: [
        "We can disable an account that misuses the service. You can delete yours at any time with “Delete my account”.",
      ] },
      // TODO(user): who provides LORE (name or company), the governing law and where disputes are heard.
      { h: "The legal details", body: [
        "Who provides LORE, and the law that governs these terms, will be set out here before invitations go out. Questions meanwhile: privacy@jrvn.site.",
      ] },
    ] as LegalSection[],
  },
};

// Settings → AI providers in local mode: a self-hosted model on an OpenAI-compatible server (lore/web/local_model.py).
export const LOCAL_MODEL = {
  reasoningLabel: "Reasoning",
  reasoningChoices: { auto: "Automatic (off on OpenRouter)", off: "Off", low: "Low", default: "The model's default" } as Record<string, string>,
  reasoningHint: "A thinking model can spend its whole reply on reasoning and be cut off. Off (or Low) avoids that.",
  nowUsing: "Now using",
  source: { saved: "chosen here", "lore.toml": "from lore.toml" } as Record<string, string>,
  activeLine: (name: string, model: string | null, where: string | null) =>
    [name, model, where ? `at ${where}` : null].filter(Boolean).join(" · "),
  cloudTitle: "Gemini, Claude or OpenAI",
  cloudHint: "Cloud providers are set in lore.toml ([lore.llm] provider), with the key in an environment variable or ~/.config/lore. See docs/guide.md.",
  title: "Local model",
  lead: "A model on your own computer or network, served by llama-server, vLLM, LM Studio or Ollama (its /v1 address). Nothing leaves your machine.",
  addressLabel: "Server address",
  modelLabel: "Model name",
  modelHint: "As the server knows it, e.g. qwen2.5:3b-instruct-q4_K_M on Ollama.",
  keyLabel: "API key (optional)",
  keyKept: "A key is saved. Leave this empty to keep it.",
  keyPlaceholder: "Only if your server asks for one",
  clearKey: "Forget the saved key",
  test: "Test connection",
  testing: "Testing… (a first request may load the model)",
  testOk: (model: string, seconds: number) => `Connected: ${model} answered in ${seconds.toLocaleString("en")} s.`,
  testFailed: "Couldn't connect.",
  save: "Use this model",
  saving: "Saving…",
  saved: "Saved. Book processing and questions now use this model.",
  overrides: "A model chosen here overrides [lore.llm] in lore.toml and runs every step: reading books, building the graph, and answering.",
  remove: "Stop using it (back to lore.toml)",
  removed: "Back to lore.toml.",
  sizeNote: "Small models (under ~14B) make noticeably weaker graphs and answers; bigger is better.",
  errors: {
    bad_request: "Check the address (it starts with http:// or https://) and the model name.",
    unreachable: "LORE isn't reachable right now. Try again.",
  } as Record<string, string>,
  saveFailed: "That couldn't be saved. Please try again.",
};

// Self-host mode (LORE_SELFHOST): first-run setup, password sign-in, people and the AI provider for everyone.
export const SELFHOST = {
  setupTitle: "Create your admin account",
  setupLead: "This is a new LORE server. The account you create now runs it: you can add people and choose the AI model everyone uses.",
  codeLabel: "Setup code",
  codeHint: "LORE printed a one-time code in the server's log when it started. With Docker: docker compose logs lore | grep \"setup code\"",
  codeMissing: "Enter the setup code from the server's log.",
  wrongCode: "That setup code isn't right. Copy it from the server's log: docker compose logs lore | grep \"setup code\"",
  nameLabel: "Your name (optional)",
  emailLabel: "Email address",
  passwordLabel: "Password",
  confirmLabel: "Confirm password",
  newPasswordLabel: "New password",
  currentPasswordLabel: "Current password",
  passwordHint: "At least 8 characters.",
  createAdmin: "Create admin account",
  creating: "Creating…",
  mismatch: "The two passwords don't match.",
  tooShort: "Use at least 8 characters.",
  emailMissing: "Enter your email address.",
  setupDone: "The admin account already exists.",
  goSignIn: "Sign in",
  failed: "That didn't work. Check the server is running and try again.",
  signInTitle: "Sign in",
  signInLead: "Sign in to your LORE library.",
  signInButton: "Sign in",
  signingIn: "Signing in…",
  invalid: "That email and password don't match.",
  rateLimited: "Too many tries. Wait a few minutes and try again.",
  forgot: "Forgot your password? Ask the person who runs this server to reset it.",
  setTitle: "Choose your password",
  setLead: (email: string) => `For ${email}. You'll use it to sign in to this LORE server.`,
  setButton: "Save password and sign in",
  saving: "Saving…",
  linkInvalid: "This link has expired or was already used. Ask the person who runs this server for a new one.",
  // Settings → Account
  passwordSection: "Password",
  changePassword: "Change password",
  changed: "Password changed. Your other devices were signed out.",
  wrongCurrent: "Your current password isn't right.",
  // The admin page
  people: "People",
  peopleLead: "Each person gets their own private library and reading progress.",
  addPerson: "Add a person",
  personEmail: "Email",
  personName: "Name (optional)",
  personPassword: "Password (optional)",
  personPasswordHint: "Leave it empty to get a link they open to choose their own password.",
  add: "Add",
  added: (email: string) => `${email} can now sign in.`,
  addedWithLink: (email: string) => `Send ${email} this link (it works once, for 7 days):`,
  exists: "Someone with that email already has an account.",
  resetPassword: "Reset password",
  resetLink: "Get a reset link",
  resetDone: (email: string) => `${email}'s password was changed and their devices signed out.`,
  resetLinkFor: (email: string) => `Send ${email} this link to choose a new password (it works once, for 7 days):`,
  newPasswordFor: (email: string) => `New password for ${email}`,
  set: "Set",
  cancel: "Cancel",
  noPassword: "no password yet",
  // The admin page → AI provider for everyone
  providerTitle: "AI provider for everyone",
  providerLead: "The model that answers questions and processes books for everyone who hasn't added a key of their own.",
  providerNone: "Not set yet: each person needs their own key until you choose one.",
  providerNow: (label: string, model: string | null) => `Now: ${label}${model ? ` (${model})` : ""}`,
  choices: { gemini: "Gemini", anthropic: "Claude", openai: "OpenAI", openai_compatible: "Local model" } as Record<string, string>,
  providerLabel: "Provider",
  keyLabel: "API key",
  keyKept: (last4: string) => `Saved key ending ${last4}. Leave empty to keep it.`,
  keyFromEnv: "Using the key from LORE_LLM_API_KEY on the server. A key saved here replaces it.",
  modelLabel: "Model",
  modelHintCloud: "Optional for Gemini; for Claude or OpenAI, the model id (leave empty for LORE's suggestion).",
  addressLabel: "Server address",
  addressHint: "An OpenAI-compatible server, for example llama.cpp's llama-server. From inside Docker, a server on this computer is http://host.docker.internal:<its port>/v1 (llama-server must listen on 0.0.0.0).",
  localModelHint: "The model name as the server knows it (llama-server: any name works).",
  reasoningLabel: "Reasoning",
  reasoningChoices: { auto: "Automatic (off on OpenRouter)", off: "Off", low: "Low", default: "The model's default" } as Record<string, string>,
  reasoningHint: "A thinking model can spend its whole reply on reasoning and be cut off. Off (or Low) avoids that.",
  localKeyLabel: "API key (optional)",
  test: "Test connection",
  testing: "Testing…",
  testOk: (model: string, seconds: number) => `It works: ${model} answered in ${seconds} s.`,
  testFailed: "The test failed.",
  save: "Save for everyone",
  remove: "Remove",
  saved: "Saved. Everyone without their own key now uses it.",
  removed: "Removed. Each person needs their own key now.",
  usingServer: (label: string) => `Using the server's ${label}, set by your admin. You can still add your own key below.`,
  onboardAdmin: "You run this server: choose the AI model for everyone on the admin page.",
  onboardAdminLink: "Open the admin page",
  onboardUser: "Or ask the person who runs this server to set a model for everyone.",
};

// Reading progress sync from KOReader (Settings → Reading, the Library and the progress list). Pull only.
// Settings → Reading progress sync: the step-by-step guide for someone who has never set up KOReader sync. Open until
// sync is set up, then folded away. Menu names are KOReader's own.
export const KOSYNC_GUIDE = {
  toggle: "How do I set this up? (step by step)",
  stepsLabel: "Setting up KOReader progress sync",
  koreader: "KOReader",
  koreaderUrl: "https://koreader.rocks",
  newTab: "(opens in a new tab)",
  install: "on your e-reader or phone (it\u2019s free; on Android it\u2019s in F-Droid and on its GitHub releases page).",
  installPre: "Install ",
  sameFile: "Put the same book file in both places: upload it to LORE, and copy that exact file to your device. Don\u2019t download"
    + " the book again from somewhere else; KOReader recognises a book by its file, and another copy won\u2019t match.",
  register: "In KOReader, open the book, tap the top of the screen, then Tools (the wrench) \u2192 Progress sync \u2192"
    + " Register / Login. Make up a user name and password. KOReader\u2019s free server (sync.koreader.rocks) is used unless"
    + " you set a Custom sync server.",
  push: "In the same Progress sync menu, tick Automatically keep documents in sync, or read a little and choose Push"
    + " progress from this device now.",
  connect: "Here: enter the same server, user name and password, keep Standard and File contents, then Test connection,"
    + " Save and Sync now.",
  check: "The book shows Linked below, and your reading progress follows the chapter you\u2019re on in KOReader.",
  notFound: "Shows \u201cNot found on the server\u201d? Push progress from KOReader once more, and check it\u2019s the same file.",
  full: "The full guide",
  fullUrl: "https://github.com/Jatin-Roopchandani/LORE/blob/main/docs/guide.md#syncing-reading-progress-from-koreader",
  fullRest: " covers other servers (Booklore, Komga, Kavita, Calibre-Web Automated) and how positions map to chapters.",
};

export const KOSYNC = {
  title: "Reading progress sync",
  lead: "Read on KOReader? Connect it here and LORE follows where you are in each book by itself, so answers never"
    + " spoil what\u2019s ahead. LORE only reads your progress; it never changes it.",
  servers: "Besides KOReader\u2019s free server, this works with your own koreader-sync-server, Booklore, Komga, Kavita"
    + " and Calibre-Web Automated.",
  advanced: "Other sync servers and options",
  addressLabel: "Sync server",
  addressPlaceholder: "https://sync.koreader.rocks",
  // KOReader's own free sync server, the one its Progress sync uses unless told otherwise.
  defaultServer: "https://sync.koreader.rocks",
  useDefault: "Use KOReader\u2019s free server",
  addressHint: "The server you signed in to in KOReader (Tools \u2192 Progress sync). Signed up there without changing"
    + " anything? Use KOReader\u2019s free server.",
  addressOther: "Another server: use the address you gave KOReader, with its path, e.g. \u2026/api/koreader (Booklore),"
    + " \u2026/koreader (Komga) or \u2026/kosync (Calibre-Web Automated).",
  addressHosted: "On lore.jrvn.site the address must start with https:// and be on the public internet.",
  userLabel: "User name",
  userHint: "Komga: put your Komga API key in User name.",
  passwordLabel: "Password",
  passwordKept: "A password is saved. Leave this empty to keep it.",
  modeLabel: "Server type",
  modes: { standard: "Standard KOSync", cwa: "Calibre-Web Automated (Basic auth)" } as Record<"standard" | "cwa", string>,
  modeHint: "Standard servers get only a hash of your password, and LORE keeps only that. Calibre-Web Automated signs in with the password itself, so LORE keeps it, encrypted.",
  hashLabel: "Match books by",
  hashes: { binary: "File contents (KOReader's default)", filename: "File name" } as Record<"binary" | "filename", string>,
  sameFile: "A book links only when the file on your e-reader is exactly the file you uploaded to LORE. A copy that was"
    + " converted, downloaded again or edited by a library app (e.g. Calibre adding metadata) won\u2019t match.",
  test: "Test connection",
  testing: "Testing…",
  testOk: "Connected: the sync server accepted your sign-in.",
  testFailed: "Couldn't connect.",
  save: "Save",
  saving: "Saving…",
  saved: "Saved. LORE syncs before each question and every 10 minutes.",
  remove: "Turn off sync",
  removed: "Sync is off. Your reading progress stays where it is.",
  saveFailed: "That couldn't be saved. Please try again.",
  syncNow: "Sync now",
  syncing: "Syncing…",
  never: "Not synced yet.",
  lastSynced: (when: string) => `Last synced ${when}.`,
  lastError: (message: string) => `The last sync didn't work: ${message}`,
  moved: (titles: string[]) => (titles.length ? `Moved your progress in ${titles.join(", ")}.` : "Nothing new on the server."),
  booksTitle: "Your books",
  statuses: {
    linked: "Linked",
    not_found: "Not found on the server",
    unhashable: "Can't be linked (no original file)",
    unchecked: "Not checked yet",
    error: "Couldn't check",
  } as Record<"linked" | "not_found" | "unhashable" | "unchecked" | "error", string>,
  statusHints: {
    not_found: "Open it on your e-reader, or check it's the same file you uploaded.",
    unhashable: "LORE no longer has the file you uploaded, so it can't work out KOReader's id for it.",
  } as Partial<Record<"linked" | "not_found" | "unhashable" | "unchecked" | "error", string>>,
  percent: (fraction: number) => `${Math.round(fraction * 100)}%`,
  // The progress list and the Library: one short line per book.
  synced: (percent: string | null, device: string | null) =>
    `Synced from KOReader${percent ? ` · ${percent}` : ""}${device ? ` · ${device}` : ""}`,
  libraryTag: { linked: "KOReader: linked", not_found: "KOReader: not found", unhashable: "KOReader: can't link" } as
    Partial<Record<"linked" | "not_found" | "unhashable" | "unchecked" | "error", string>>,
  privacy: "LORE stores the server address, your user name, the password (or only its hash), and for each book its KOReader id and the last position it read.",
};

// The app shell (Explore | Read, the chat panel) and Read mode.
// The scope chip: which books and how much of them the app is using (see scope.ts).
// Explore with nothing started: why the graph is empty, and the way out.
export const UNSTARTED = {
  one: "You haven\u2019t started this book yet, so there is nothing to show.",
  many: "You haven\u2019t started any of these books yet, so there is nothing to show.",
  start: "Start reading",
};

export const SCOPE = {
  open: "World, books and spoiler limit", dialog: "World, books and spoiler limit", worldHeading: "World", booksHeading: "Books shown",
  books: (n: number) => (n === 1 ? "1 book" : `${n} books`),
  booksOf: (shown: number, total: number) => (shown === total ? (total === 1 ? "1 book" : `${total} books`) : `${shown} of ${total} books`),
  noBooks: "No books", noneSetUp: "Nothing set up yet", noBooksShown: "No books shown",
  limitOff: "Spoiler limit off", limitOffShort: "No limit",
  worldsLimited: (k: number) => `limits on in ${k} ${k === 1 ? "world" : "worlds"}`, limitsOn: "limits on",
  filter: "Filter books", filterNone: (q: string) => `No book matches \u201c${q}\u201d.`,
  selectAll: "Select all", clear: "Clear",
  notStarted: "Not started: not used in answers yet",
  notGraphed: "not graphed yet", entities: (n: number | string) => `${n} entities`,
  onlyGraphed: "Only graphed books can be searched. The rest are still processing.",
};

export const SHELL = {
  menu: "More", modeLabel: "View", explore: "Explore", read: "Read",
  exploreHint: "The knowledge graph and timeline", readHint: "Read your books",
  chat: "Chat", chatShow: "Show chat", chatHide: "Hide chat", chatShortcut: "Ctrl+\\",
  chatToggleHint: (open: boolean) => `${open ? "Hide" : "Show"} the chat (Ctrl+\\)`,
  chatClose: "Close chat",
  library: "Library", addBook: "Add book", navLabel: "Main", navOpen: "Menu", navClose: "Close menu",
};

export const READER = {
  region: "Reader", contents: "Contents", contentsHide: "Hide contents", bookLabel: "Book",
  textSettings: "Aa", textSettingsLabel: "Text settings", fontSize: "Text size", family: "Typeface",
  serif: "Serif", sans: "Sans", readingMode: "Reading", spread: "Two-page spread (wide screens)", turnAnim: "Page-turn animation", frontMatterEyebrow: "Front matter", scroll: "Scroll", pages: "Pages",
  frontMatter: "Front matter", backMatter: "Back matter", chapterEyebrow: (n: number) => `Chapter ${n}`,
  statusPage: (page: number, pages: number) => `Page ${page} of ${pages}`,
  statusPageHint: "Estimated for this text size",
  syncPrompt: (page: number, device: string | null) => `Continue from page ${page}${device ? ` (synced from ${device})` : " (synced)"}?`,
  syncContinue: "Continue",
  prevPage: "Previous page", nextPage: "Next page", openChat: "Ask about the book", openChatShort: "Ask", pagesHint: "Turn pages with the arrow keys, Space, a click on either edge, or a swipe.", lineWidth: "Line width", narrow: "Narrow", medium: "Medium", wide: "Wide",
  prev: "\u2039 Previous", next: "Next \u203a", prevLabel: "Previous chapter", nextLabel: "Next chapter",
  chapterTitle: (n: number | null, heading: string | null) => (n ? `Chapter ${n}${heading ? ` \u00b7 ${heading}` : ""}` : heading ?? "Front or back matter"),
  chapterItem: (n: number, heading: string | null) => (heading ? `${n} \u00b7 ${heading}` : `Chapter ${n}`),
  loading: "Loading\u2026", failed: "Couldn\u2019t open this chapter.", retry: "Try again",
  noBooks: "Add a book to read it here.", noBooksPicked: "Choose a book to read.",
  sceneBreak: "Scene break",
  askAbout: "Ask about this", whatIsThis: "What is this?", selectionLabel: "Selected passage",
  whatIsQuestion: (quote: string) => `What is \u201c${quote}\u201d referring to here?`,
  attached: (chapter: number | undefined) => (chapter ? `Passage from chapter ${chapter}` : "Passage from the book"),
  attachedLabel: "Attached passage", detach: "Remove the attached passage",
  askAttachedPlaceholder: "Ask about this passage\u2026",
  openCitation: "Open in Read \u203a", openCitationLabel: "Open this passage in the book",
  positionPrompt: (n: number) => `You\u2019re reading chapter ${n} \u2014 move your spoiler limit here?`,
  positionMove: "Move it here", positionKeep: "Not now", positionMoved: "Spoiler limit moved.",
};

// Setting a book up: the one offer to process it (ProcessOffer, wherever a feature needs a processed book), the dialog
// that does it (provider, estimate, start), and the note when it is ready.
export const OFFER = {
  read: "Ask questions about this book and see who's who, never past your page.",
  explore: "See who's who and how they're connected, never past your page.",
  exploreTitle: "Set up a book to see its graph",
  chat: (title: string) => `To answer about \u201c${title}\u201d, LORE reads it once with an AI model.`,
  select: "To answer about this passage, LORE reads the book once with an AI model.",
  // A book that is already set up (the sample): only asking needs the reader's own key.
  askNeedsKey: "This book is already set up. Asking about it uses your own AI key.",
  askAnyNeedsKey: "Asking uses an AI model under your own key.",
  setUp: "Set it up",
  addKey: "Add your key",
  process: "Process",
  notNow: "Not now",
  never: "Don't suggest for this book",
  label: "Set up this book",
  exampleGraph: "An example of the graph LORE draws: characters and places, joined by how they're connected",
  exampleNames: ["Alice", "Rabbit", "Queen", "Garden", "Hatter"],
  // The dialog.
  title: "Set up this book",
  providerTitle: "Connect an AI model",
  localLead: "Choose a model below (one running on your computer, or set GEMINI_API_KEY and restart lore ui), then continue.",
  localContinue: "Continue",
  localMissing: "There is no model to use yet.",
  unreachable: (server: string | undefined, address: string) =>
    `${server === "ollama" ? "Ollama isn\u2019t running" : "The model server isn\u2019t answering"} at ${address}: start it, or choose another provider.`,
  checking: "Checking\u2026",
  free: (requests: number, time: string, perDay: number) =>
    `About ${requests.toLocaleString("en")} requests: roughly ${time} on Gemini's free tier (${perDay.toLocaleString("en")} a day). `
    + "Big books may continue tomorrow; LORE resumes by itself.",
  local: (time: string) => `Roughly ${time} on your model.`,
  paid: (requests: number, time: string, usd: number | null) =>
    `About ${requests.toLocaleString("en")} requests, roughly ${time}`
    + `${usd != null ? `, about $${usd.toFixed(2)}` : ""}, billed to your own account. This is an estimate.`,
  estimateFailed: "Couldn't estimate this book. You can still start it.",
  future: "Also process books you add from now on",
  start: "Start",
  starting: "Starting\u2026",
  cancel: "Cancel",
  // While it runs, under the reader's bar.
  chip: (stage: string, percent: number | null) => `Setting up: ${stage}${percent != null ? ` ${percent}%` : ""}`,
  chipQueued: "Setting up: waiting to start",
  chipPaused: "Setting up is paused; it carries on by itself or from the Library.",
  chipFailed: "Setting up failed. See the Library.",
  fixKey: "Check key",
  ready: (title: string) => `Ready: ask about ${title}`,
  readyAsk: "Ask",
  readyDismiss: "Dismiss",
};

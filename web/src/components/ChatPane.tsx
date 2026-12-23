import { memo, useEffect, useMemo, useRef, useState } from "react";
import type { useAsk } from "../useAsk";
import { foldEvents, type AskState } from "../askReducer";
import type { HistoryItem, ThreadEntry } from "../history";
import { CHAT, HISTORY, READER, SHELL, emptyReasonText, errorMessage, POSITION, PROCESSING, SETTINGS, UI } from "../messages";
import { processingLine } from "../bookStatus";
import { hrefFor } from "../settings";
import type { ReadSelection } from "./Reader";
import { Claims } from "./Claims";
import { Prose } from "./Prose";
import { HowPanel } from "./HowPanel";
import { ReportAnswer } from "./ReportAnswer";
import { AskBox } from "./AskBox";
import { HistoryView } from "./HistoryView";
import { Icon } from "./icons";
import { Sections } from "./Sections";
import { ShortAnswer } from "./ShortAnswer";
import { StepList } from "./StepList";
import { ProcessOffer } from "./ProcessOffer";
import type { OfferBook } from "../offer";
import { Snip } from "./Snip";
import { Alternate } from "./Alternate";
import { exampleQuestions } from "../examples";
import type { AskEvent, LibraryBook, ProcessingBook, SearchResult, SubgraphData, World } from "../types";

const NOT_FOUND = "not found: ";
// The backend joins notes with "; " and names each missing part as "not found: <part>".
const missingParts = (note: string | null | undefined) =>
  (note ?? "").split("; ").filter((n) => n.startsWith(NOT_FOUND)).map((n) => n.slice(NOT_FOUND.length));

// At most this many answers are drawn per thread (the latest included); "show earlier" draws more.
export const MAX_SHOWN = 20;

export const contextOf = (s: ReadSelection) => ({ quote: s.quote, book_id: s.bookId, ...(s.chapter ? { chapter: s.chapter } : {}), ...(s.chunkId ? { chunk_id: s.chunkId } : {}) });

/** What the chat panel's History view needs: the chats, and what to do with them. */
export interface HistoryProps { items: HistoryItem[]; current: string | null; world: string; worlds: World[];
  onReplay: (id: string) => void; onDelete: (id: string) => void; onClear: () => void; onNew: () => void }

type AskApi = ReturnType<typeof useAsk>;
type Hover = (chunks: string[]) => void;

// `onSection`: the latest answer's section being read (a deep answer), for the graph. `limited`: the reading progress
// holds something back, so the ask box offers "Show spoilers for this question". `pending`: books in scope still being
// processed, for the ask box's note.
export function ChatPane({ attached = null, onDetach, onClose, ask, limited = false, showInternals, resetsAt, onHoverChunks, overview, onSection, pending, history, offer = null }:
  { history?: HistoryProps; attached?: ReadSelection | null; onDetach?: () => void; onClose?: () => void;
    ask: Pick<AskApi, "state" | "run" | "ask" | "retry" | "busy" | "depth" | "setDepth"> & Partial<Pick<AskApi, "thread" | "clear" | "stopAnswer" | "finishing">>;
    limited?: boolean; pending?: LibraryBook[];
    // The book an answer can't be had about yet: not set up, or (`processed`) asking it needs the reader's key.
    offer?: OfferBook | null;
    showInternals: boolean; resetsAt?: string; onHoverChunks: Hover; overview?: SubgraphData | null; onSection?: (index: number | null) => void }) {
  const { state } = ask;
  const thread = ask.thread ?? [];
  const inChat = Boolean(state.question) || thread.length > 0;
  const examples = inChat ? [] : exampleQuestions(overview);
  // A follow-up starts at the top of the view, under the thread above it.
  const latest = useRef<HTMLDivElement>(null);
  const [showHistory, setShowHistory] = useState(false);
  useEffect(() => { if (thread.length) latest.current?.scrollIntoView?.({ block: "start" }); }, [ask.run, thread.length]);
  const back = () => { setShowHistory(false); setTimeout(() => document.getElementById("ask-input")?.focus(), 0); };
  return (
    <section className="pane chat" aria-label="Conversation">
      <div className="chat-bar">
        {showHistory && <button className="tbtn icon" type="button" aria-label={HISTORY.back} title={HISTORY.back} onClick={back}><Icon name="back" /></button>}
        <h2 className="chat-title">{showHistory ? HISTORY.title : SHELL.chat}</h2>
        {history && <button className="tbtn icon" type="button" aria-label={HISTORY.open} title={HISTORY.open} aria-pressed={showHistory} onClick={() => setShowHistory((o) => !o)}><Icon name="history" /></button>}
        {(inChat || showHistory) && ask.clear && <button className="tbtn icon" type="button" aria-label={CHAT.newChat} title={CHAT.newChatHint}
          onClick={() => { if (showHistory && history) { history.onNew(); back(); } else ask.clear?.(); }}><Icon name="compose" /></button>}
        {onClose && <button className="tbtn icon" type="button" aria-label={SHELL.chatClose} title={SHELL.chatClose} onClick={onClose}><Icon name="close" /></button>}
      </div>
      {history && showHistory ? (
        <HistoryView {...history} onReplay={(id) => { history.onReplay(id); back(); }} onClose={back} />
      ) : (<>
      <div className="thread" aria-live="polite">
        {!inChat && offer && !offer.processed && <ProcessOffer context="chat" book={offer} />}
        {!inChat && !(offer && !offer.processed) && (
          <div className="empty">
            <p>{UI.emptyIntro}</p>
            {examples.length > 0 && (
              <ul className="examples" aria-label={UI.examplesLabel}>
                {examples.map((q) => <li key={q}><button className="example" type="button" onClick={() => ask.ask(q)}>{q}</button></li>)}
              </ul>
            )}
          </div>
        )}
        {thread.length > 0 && <Earlier key={thread[0].key} thread={thread} showInternals={showInternals} onHoverChunks={onHoverChunks}
          onAsk={(q) => ask.ask(q)} busy={ask.busy} />}
        {state.question && (
          <div className="turn latest" ref={latest}>
            <div className="q">{state.question}</div>
            {state.standalone && <Understood text={state.standalone} />}
            <div className="a">
              {!offersInstead(state, offer) && <StepList state={state} />}
              <AnswerBody state={state} run={ask.run} showInternals={showInternals} resetsAt={resetsAt} onHoverChunks={onHoverChunks} onRetry={ask.retry} onSection={onSection}
                onAsk={(q) => ask.ask(q)} busy={ask.busy} offer={offer} />
              <HowPanel state={state} showInternals={showInternals} />
            </div>
          </div>
        )}
      </div>
      <AskBox attachment={attached ? { quote: attached.quote, chapter: attached.chapter } : undefined} onDetach={onDetach}
        onAsk={(q, spoilers) => (attached ? (ask.ask(q, undefined, spoilers, contextOf(attached)), onDetach?.()) : spoilers ? ask.ask(q, undefined, true) : ask.ask(q))} busy={ask.busy} depth={ask.depth} onDepth={ask.setDepth}
        spoilerGuard={limited} onStop={ask.stopAnswer} finishing={ask.finishing} pending={pending}
        placeholder={attached ? READER.askAttachedPlaceholder : inChat ? CHAT.followupPlaceholder : UI.askPlaceholder} />
      </>)}
    </section>
  );
}

// An answer that found nothing while books in scope were still being processed: which ones, how far each got, when it
// continues, and to ask again (in place of the refusal). Times are the reader's own.
function ProcessingNote({ result, books }: { result: SearchResult; books: ProcessingBook[] }) {
  const now = Date.now();
  return (
    <p className="note processing-note" role="note" aria-label={PROCESSING.noteLabel}>
      {result.answer.startsWith(PROCESSING.readyEmptyServer) && <>{PROCESSING.readyEmpty} </>}
      {books.map((b) => <span key={b.book_id}><em>{b.title}</em> {processingLine(b, now)} </span>)}
      {PROCESSING.askAgain(books.length)}
    </p>
  );
}

function Understood({ text }: { text: string }) {
  return <p className="understood"><span className="understood-label">{CHAT.understoodAs}</span> {text}</p>;
}

// The earlier questions and answers of the chat, oldest first: the last MAX_SHOWN - 1 of them, and more on request.
function Earlier({ thread, showInternals, onHoverChunks, onAsk, busy }:
  { thread: ThreadEntry[]; showInternals: boolean; onHoverChunks: Hover; onAsk?: (q: string) => void; busy?: boolean }) {
  const [limit, setLimit] = useState(MAX_SHOWN - 1);
  const hidden = Math.max(0, thread.length - limit);
  return (
    <section className="earlier" aria-label={CHAT.earlierLabel}>
      {hidden > 0 && (
        <button className="tbtn show-earlier" type="button" onClick={() => setLimit((n) => n + MAX_SHOWN)}>
          {CHAT.showEarlier(Math.min(hidden, MAX_SHOWN))}
        </button>
      )}
      {thread.slice(hidden).map((entry) => <EarlierTurn key={entry.key} entry={entry} showInternals={showInternals} onHoverChunks={onHoverChunks}
        onAsk={onAsk} busy={busy} />)}
    </section>
  );
}

// One line of the answer, for a collapsed turn: its short answer, else its text, else what went wrong.
function preview(events: AskEvent[], showInternals: boolean): string {
  for (const e of events) {
    if (e.type === "answer") {
      const short = (e.result.short_answer ?? []).map((p) => p.text).join(" ");
      const prose = (e.result.prose ?? []).map((p) => p.text).join(" ");
      return (short || prose || e.result.answer || UI.refusal).replace(/\s+/g, " ").trim();
    }
    if (e.type === "error") return errorMessage(e.error, { showInternals }).text;
  }
  return CHAT.noAnswer;
}

// An earlier question and its answer. Collapsed it is the question and one line of the answer, and folds no events;
// expanded it draws the answer as it was shown (citations included), without the live parts (steps, retry).
const EarlierTurn = memo(function EarlierTurn({ entry, showInternals, onHoverChunks, onAsk, busy }:
  { entry: ThreadEntry; showInternals: boolean; onHoverChunks: Hover; onAsk?: (q: string) => void; busy?: boolean }) {
  const [open, setOpen] = useState(false);
  const state = useMemo(() => (open ? foldEvents(entry.question, entry.events) : null), [open, entry]);
  return (
    <article className={`turn earlier-turn${open ? " open" : ""}`}>
      <div className="q">{entry.question}</div>
      {entry.standalone && <Understood text={entry.standalone} />}
      <button className="turn-toggle" type="button" aria-expanded={open}
        aria-label={open ? CHAT.collapse(entry.question) : CHAT.expand(entry.question)} onClick={() => setOpen((o) => !o)}>
        <span className="caret" aria-hidden="true">{open ? "\u25be" : "\u25b8"}</span>
        {!open && <span className="turn-preview">{preview(entry.events, showInternals)}</span>}
      </button>
      {state && <div className="a"><AnswerBody state={state} run={0} showInternals={showInternals} onHoverChunks={onHoverChunks}
        onAsk={onAsk} busy={busy} /></div>}
    </article>
  );
});

// In the answer's place, the offer: when the server wants a key, or nothing in scope is set up to answer from.
function offersInstead(state: AskState, offer: OfferBook | null | undefined) {
  const r = state.result;
  if (state.error?.code === "key_required") return true;
  return !!offer && !offer.processed && !!(state.error || (r && !r.claims.length && !r.ahead));
}

// The answer itself: the error, the short answer, the sections, prose or claims, and the notes under them.
function AnswerBody({ state, run, showInternals, resetsAt, onHoverChunks, onRetry, onSection, onAsk, busy, offer }:
  { state: AskState; run: number; showInternals: boolean; resetsAt?: string; onHoverChunks: Hover; onRetry?: () => void;
    onSection?: (index: number | null) => void; onAsk?: (q: string) => void; busy?: boolean; offer?: OfferBook | null }) {
  const r = state.result;
  if (offersInstead(state, offer))
    return <ProcessOffer context="chat" book={offer ?? null} />;
  const err = state.error ? errorMessage(state.error, { showInternals, resetsAt }) : null;
  const notFound = missingParts(r?.note);
  // A deep answer: once the answer has landed, the result says so (a deep question that fell back to the
  // ordinary path has a plan but a prose or claims answer, and must show that). Until then the stream does:
  // a plan or a written section, unless every planned section has come back empty (the ordinary path is next).
  const written = state.sections.some((s) => s.state !== "empty");
  const abandoned = state.plan !== null && state.sections.length > 0 && !written;
  const sectioned = r ? r.answer_style === "sectioned" : written || (state.plan !== null && !abandoned);
  return (
    <>
      {err && (
        <div className="note" role="alert">
          <p>{err.text}</p>
          {err.command && <Snip text={err.command} />}
          {err.settings && <a className="tbtn" href={hrefFor(err.settings)}>{SETTINGS.openTab(SETTINGS.tabs[err.settings])}</a>}
          {err.retry && onRetry && <button className="tbtn" type="button" onClick={onRetry}>Retry</button>}
        </div>
      )}
      {state.status === "stopped" && (
        <p className="note stopped-note" role="status"><strong className="stopped-label">{UI.stopped}</strong> {UI.stoppedNote}</p>
      )}
      {r && r.claims.length === 0 && (!r.ahead && r.processing?.length
        ? <ProcessingNote result={r} books={r.processing} />
        : <p className="note">{r.ahead ? POSITION.ahead : r.empty_reason ? emptyReasonText(r.empty_reason) : UI.refusal}</p>)}
      <ShortAnswer state={state} onHoverChunks={onHoverChunks} />
      {r?.position_note && <p className="position-note" role="note" aria-label={POSITION.noteLabel}>{r.position_note}</p>}
      {sectioned && <Sections key={run} state={state} onHoverChunks={onHoverChunks} onSection={onSection} />}
      {!sectioned && r && r.claims.length > 0 && r.answer_style === "prose" && (r.prose?.length ?? 0) > 0 ? (
        <>
          <Prose key={run} result={r} onHoverChunks={onHoverChunks} />
          <details className="evidence">
            <summary>{UI.evidence(r.claims.length)}</summary>
            <Claims key={run} result={r} onHoverChunks={onHoverChunks} />
          </details>
        </>
      ) : !sectioned && r && r.claims.length > 0 && (
        <>
          {(r.note ?? "").includes("written answer did not pass verification") && <p className="note">{UI.proseFallback}</p>}
          <Claims key={run} result={r} onHoverChunks={onHoverChunks} />
        </>
      )}
      {notFound.length > 0 && <p className="note">{UI.partial(notFound)}</p>}
      {r && r.claims.length > 0 && (r.processing?.length ?? 0) > 0 && (
        <ul className="note processing-note" aria-label={PROCESSING.noteLabel}>
          {r.processing!.map((b) => <li key={b.book_id}><em>{b.title}</em> {PROCESSING.leftOut}</li>)}
        </ul>
      )}
      {r?.alternate && onAsk && <Alternate alternate={r.alternate} onAsk={onAsk} busy={busy} />}
      {state.status === "done" && state.requestId && <ReportAnswer key={state.requestId} requestId={state.requestId} />}
    </>
  );
}

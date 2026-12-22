import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, authApi, isError, keyApi, onKeyProblem } from "./api";
import { isNarrow } from "./narrow";
import { useChrome } from "./useChrome";
import { useNav } from "./useNav";
import { ChatPane } from "./components/ChatPane";
import { KeyOnboarding } from "./components/KeyOnboarding";
import { GraphPane } from "./components/GraphPane";
import { QuickSwitcher } from "./components/QuickSwitcher";
import { Reader, type ReadSelection } from "./components/Reader";
import { contextOf } from "./components/ChatPane";
import { ReaderLinkContext, type ReaderTarget } from "./readerLink";
import { loadChatOpen, loadMode, loadReadChat, saveChatOpen, saveMode, saveReadChat, type Mode } from "./readerStore";
import { LibraryPage } from "./components/LibraryPage";
import { TopBar } from "./components/TopBar";
import { closeLibrary, useIsLibrary } from "./libraryRoute";
import { HISTORY, READER } from "./messages";
import { isMulti } from "./routing";
import { applyMotion, loadInternals, loadMotion, saveInternals } from "./settings";
import { applyTheme, loadTheme } from "./theme";
import type { Book, LibraryBook, SubgraphData, World } from "./types";
import { useAsk } from "./useAsk";
import { unprocessedBooks, useBookStatus } from "./bookStatus";
import { loadWorld, resolveWorld, saveWorld } from "./worlds";

// Multi-user mode: whether the signed-in user has a working Gemini key. `checking` while it is asked for (nothing is
// drawn yet), `missing` or `invalid` show the key screen instead of the app. Local mode is always `ok`.
type KeyState = "checking" | "ok" | "missing" | "invalid";

export default function App() {
  const [keyState, setKeyState] = useState<KeyState>(() => (isMulti() ? "checking" : "ok"));
  // Multi-user: ask who we are once, so a lost or stale CSRF cookie is re-issued before the first POST (saving a key too).
  useEffect(() => { if (isMulti()) void authApi.me(); }, []);
  useEffect(() => {
    if (!isMulti()) return;
    keyApi.get().then((k) => {
      if (isError(k)) { setKeyState("ok"); return; }  // the calls themselves will say key_required if it matters
      setKeyState(!k.present ? "missing" : k.last_error === "rejected" ? "invalid" : "ok");
    });
  }, []);
  // An ask, a Continue or a move answered key_required or key_invalid: back to the key screen.
  // Local mode never shows the key screen: there are no keys to save there (a model is chosen in Settings).
  useEffect(() => (isMulti() ? onKeyProblem((p) => setKeyState(p === "key_invalid" ? "invalid" : "missing")) : undefined), []);
  if (keyState === "checking") return <div className="app" aria-busy="true" />;
  if (keyState === "missing" || keyState === "invalid")
    return <KeyOnboarding reason={keyState} onDone={() => setKeyState("ok")} />;
  return <ReadingApp />;
}

function ReadingApp() {
  // The remembered world choice; the list of worlds (null while loading) can still overrule it.
  const [stored, setStored] = useState<string | null>(() => loadWorld());
  const [worlds, setWorlds] = useState<World[] | null>(null);
  const world = resolveWorld(stored, worlds);
  const chooseWorld = useCallback((w: string) => { setStored(w); saveWorld(w); }, []);
  const ask = useAsk(world, chooseWorld);
  const [books, setBooks] = useState<Book[]>([]);
  // Internals: the server's default (lore.toml; always off in multi mode), unless this browser chose otherwise in
  // Settings, Reading (local mode only).
  const [serverInternals, setServerInternals] = useState(true);
  const [internalsChoice, setInternalsChoice] = useState<boolean | null>(() => (isMulti() ? null : loadInternals()));
  const showInternals = isMulti() ? false : internalsChoice ?? serverInternals;
  const chooseInternals = useCallback((on: boolean) => { saveInternals(on); setInternalsChoice(on); }, []);
  const [hiddenBooks, setHiddenBooks] = useState<Set<string>>(new Set());
  const [hoverChunks, setHoverChunks] = useState<string[]>([]);
  // The deep answer's section being read (for the graph), tagged with its ask so a new one starts with none.
  const [reading, setReading] = useState<{ run: number; index: number | null }>({ run: -1, index: null });
  const [refreshKey, setRefreshKey] = useState(0);
  const [resetsAt, setResetsAt] = useState<string | undefined>();
  // The library overview, fetched once for both panes: undefined while loading, null if unavailable or empty.
  const [overview, setOverview] = useState<SubgraphData | null | undefined>();
  // Bumped when the Library panel changed the worlds or moved a book.
  const [libraryVersion, setLibraryVersion] = useState(0);
  // Bumped when the reading position changed: the book list, the overview and the open panels refetch under it.
  const [positionVersion, setPositionVersion] = useState(0);
  const positionChanged = useCallback(() => setPositionVersion((v) => v + 1), []);
  // Whether the reading progress holds anything back: the ask box then offers to show spoilers for one question.
  const [limited, setLimited] = useState(false);
  // Ctrl/Cmd+K opens the quick switcher; the chat panel has the History view.
  const [quickOpen, setQuickOpen] = useState(false);
  const closeQuick = useCallback(() => setQuickOpen(false), []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "k") { e.preventDefault(); setQuickOpen((o) => !o); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  // The shell: Explore (the graph) or Read (the books), and the chat panel, collapsible in both and remembered.
  const [mode, setMode] = useState<Mode>(() => loadMode());
  // Explore keeps the chat beside the graph; Read keeps it out of the way (it slides over the page when asked for).
  const [exploreChat, setExploreChat] = useState(() => !isNarrow() && loadChatOpen(typeof window === "undefined" || window.innerWidth > 900));
  const [readChat, setReadChat] = useState(() => !isNarrow() && loadReadChat());
  // The Library is a page of its own (its address says so); Explore and Read are what the app returns to.
  const inLibrary = useIsLibrary();
  const chatOpen = mode === "read" ? readChat : exploreChat;
  const { hidden: barHidden, setHidden: setBarHidden, reset: hideBar } = useChrome(mode === "read");
  const nav = useNav();
  const [barSlot, setBarSlot] = useState<HTMLElement | null>(null);
  const [readBook, setReadBook] = useState<string | null>(null);
  const [readerTarget, setReaderTarget] = useState<ReaderTarget | null>(null);
  const [attached, setAttached] = useState<ReadSelection | null>(null);
  const chooseMode = useCallback((m: Mode) => { setMode(m); saveMode(m); hideBar(); }, [hideBar]);
  const modeRef = useRef(mode);
  modeRef.current = mode;
  const setChat = useCallback((open: boolean) => {
    // On a phone the chat is a sheet that always starts closed; what it does there is not saved over the desktop choice.
    const keep = !isNarrow();
    if (modeRef.current === "read") { setReadChat(open); if (keep) saveReadChat(open); } else { setExploreChat(open); if (keep) saveChatOpen(open); }
  }, []);
  const chatRef = useRef(chatOpen);
  chatRef.current = chatOpen;
  const toggleChat = useCallback(() => setChat(!chatRef.current), [setChat]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key === "\\") { e.preventDefault(); toggleChat(); }
      // Esc puts the chat away in Read (unless it is stopping an answer, which Esc in the ask box does first).
      else if (e.key === "Escape" && !e.defaultPrevented && modeRef.current === "read" && chatRef.current) setChat(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggleChat, setChat]);
  // A citation: Read, at that chapter and passage.
  const openInReader = useCallback((t: ReaderTarget) => { setReaderTarget({ ...t, nonce: Date.now() }); chooseMode("read"); }, [chooseMode]);
  const focusAsk = () => setTimeout(() => document.getElementById("ask-input")?.focus(), 0);
  // From the Library page: Read opens the book where the reader left off (no chapter is named, so the Reader resumes).
  const readBookFromLibrary = useCallback((book: LibraryBook) => {
    setReaderTarget({ bookId: book.id, seq: -1, nonce: Date.now() });
    closeLibrary();
    chooseMode("read");
  }, [chooseMode]);
  // "Ask about this": the chat opens with the passage attached, for the reader to type the question.
  const askAbout = useCallback((s: ReadSelection) => { setAttached(s); setChat(true); focusAsk(); }, [setChat]);
  useEffect(() => { applyTheme(loadTheme()); applyMotion(loadMotion()); }, []);
  useEffect(() => {
    api.settings().then((s) => { if (!isError(s)) setServerInternals(s.show_internals); });
  }, []);
  useEffect(() => {
    api.worlds().then((w) => { if (!isError(w) && Array.isArray(w)) setWorlds(w); });
  }, [libraryVersion]);
  // The graph follows the world: switching worlds refetches the books and the overview. A reply for a
  // world that has since been left is dropped.
  useEffect(() => {
    let live = true;
    api.library(world).then((l) => { if (live && !isError(l)) setBooks(l.books); });
    api.overview(world).then((o) => { if (live) setOverview(!isError(o) && Array.isArray(o.nodes) && o.nodes.length ? o : null); });
    return () => { live = false; };
  }, [world, libraryVersion, positionVersion]);
  // A person changing the world starts afresh: the old answer's graph belongs to the other world.
  const switchWorld = useCallback((w: string) => {
    if (w === world) return;
    setOverview(undefined);
    setHiddenBooks(new Set());
    ask.clear();
    chooseWorld(w);
  }, [world, ask.clear, chooseWorld]);
  useEffect(() => {
    // "interrupted" and "stopped" too: a dropped or stopped stream may still have spent requests.
    if (ask.state.status === "idle" || ask.state.status === "running") return;
    setRefreshKey((k) => k + 1);
    api.quota().then((q) => { if (!isError(q)) setResetsAt(q.resets_at); });
  }, [ask.state.status]);
    // A fresh start: no answer (so the graph returns to the library), and the ask box ready to type in.
  const newQuestion = useCallback(() => {
    ask.clear();
    setTimeout(() => document.getElementById("ask-input")?.focus(), 0);
  }, [ask.clear]);
  // Books in this world (any world, under all worlds) still being processed: the ask box says so before a question.
  // Read when an answer ends or the library changes; the open Library's polls keep it current.
  const bookStatus = useBookStatus(`${refreshKey}:${libraryVersion}`);
  const pending = useMemo(() => unprocessedBooks(bookStatus, world, worlds), [bookStatus, world, worlds]);
  // "What is this?": asked at once, with the passage as context.
  const whatIsThis = useCallback((s: ReadSelection) => {
    setChat(true);
    setAttached(null);
    ask.ask(READER.whatIsQuestion(s.quote.length > 160 ? `${s.quote.slice(0, 157)}\u2026` : s.quote), undefined, undefined, contextOf(s));
  }, [ask.ask, setChat]);
  // From the Library page: the graph shows this book alone, in its world; "Ask" also opens the chat on it.
  const focusOnBook = useCallback((book: LibraryBook, ask: boolean) => {
    const home = worlds?.find((w) => w.name === book.world);
    if (home) {
      switchWorld(String(home.id));
      setHiddenBooks(new Set(home.books.map((b) => b.id).filter((id) => id !== book.id)));
    }
    closeLibrary();
    chooseMode("explore");
    if (ask) { setChat(true); focusAsk(); }
  }, [worlds, switchWorld, chooseMode, setChat]);
  const graphed = books.filter((b) => b.status === "graphed");
  const noBooks = graphed.length > 0 && graphed.every((b) => hiddenBooks.has(b.id));
  return (
    <div className={`app${mode === "read" && !inLibrary ? " reading" : ""}${mode === "read" && !inLibrary && barHidden ? " bar-hidden" : ""}`}>
      {mode === "read" && !inLibrary && <div className="bar-hover" onMouseEnter={() => setBarHidden(false)} />}
      <TopBar readBook={mode === "read" ? readBook : null} books={books} hiddenBooks={hiddenBooks} onBooksChange={setHiddenBooks} showInternals={showInternals} refreshKey={refreshKey}
        worlds={worlds ?? []} world={world} onWorldChange={switchWorld} onLibraryChange={() => setLibraryVersion((v) => v + 1)} onPositionChange={positionChanged}
        libraryKey={libraryVersion} positionKey={positionVersion} onLimited={setLimited}
        mode={mode} onMode={chooseMode} chatOpen={chatOpen} onToggleChat={toggleChat}
        depth={ask.depth} onDepth={ask.setDepth} onShowInternals={chooseInternals} nav={nav} onSlot={setBarSlot} />
      {ask.importable > 0 && (
        <div className="import-offer" role="status">
          <span>{HISTORY.importOffer(ask.importable)}</span>
          <button className="tbtn primary" type="button" onClick={() => void ask.importLocal()}>{HISTORY.importYes}</button>
          <button className="tbtn" type="button" onClick={ask.declineImport}>{HISTORY.importNo}</button>
        </div>
      )}
      {inLibrary ? (
        <LibraryPage showInternals={showInternals} onChange={() => setLibraryVersion((v) => v + 1)}
          onRead={readBookFromLibrary} onAsk={(b) => focusOnBook(b, true)} onGraph={(b) => focusOnBook(b, false)} />
      ) : (<>
      <ReaderLinkContext.Provider value={openInReader}>
      <div className={`panes${mode === "read" ? " read" : ""}${chatOpen ? "" : " chat-closed"}`}>
        <ChatPane history={{ items: ask.history, current: ask.current, world, worlds: worlds ?? [], onReplay: ask.replay, onDelete: ask.remove, onClear: ask.clearHistory, onNew: newQuestion }} attached={attached} onDetach={() => setAttached(null)} onClose={() => setChat(false)} ask={ask} limited={limited} pending={pending} showInternals={showInternals} resetsAt={resetsAt} onHoverChunks={setHoverChunks} overview={overview}
          onSection={(index) => setReading((r) => (r.run === ask.run && r.index === index ? r : { run: ask.run, index }))} />
        <GraphPane key={ask.run} state={ask.state} hiddenBooks={hiddenBooks} hoverChunks={hoverChunks} noBooks={noBooks} books={books} overview={overview} world={world} positionVersion={positionVersion} onAsk={ask.ask}
          section={reading.run === ask.run ? reading.index : null} />
        {mode === "read" && <Reader books={books} worlds={worlds ?? []} target={readerTarget} onAsk={askAbout} onWhat={whatIsThis} onPositionChange={positionChanged} onChrome={setBarHidden} chromeHidden={barHidden} barSlot={barSlot} onBook={setReadBook} />}
      </div>
      {mode === "read" && !chatOpen && <button className="chat-fab" type="button" aria-label={READER.openChat} aria-keyshortcuts="Control+\ Meta+\" onClick={() => { setChat(true); focusAsk(); }}>{READER.openChatShort}</button>}
      </ReaderLinkContext.Provider>
      </>)}
      {quickOpen && <QuickSwitcher items={ask.history} onReplay={ask.replay} onAsk={(q) => ask.ask(q)} onClose={closeQuick} />}
    </div>
  );
}

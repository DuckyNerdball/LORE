import { useEffect, useRef, useState } from "react";
import { api, isError } from "../api";
import { CLASSICS, UPLOAD, WORLDS, uploadError } from "../messages";
import type { ClassicBook, ClassicFetchState, ClassicsStatus, UploadError, UploadResult, World } from "../types";

const PER_BOOK = "per-book";
const DEBOUNCE_MS = 350;
const POLL_MS = 1000;
const MAX_RESTARTS = 3;    // a fetch that vanished (its server restarted) is asked for again, this often
const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
const size = (bytes: number) => bytes < 1024 * 1024 ? `${Math.max(0, Math.round(bytes / 1024))} KB`
  : `${(bytes / (1024 * 1024)).toFixed(1)} MB`;

// A language code as a name ("fr" -> "French"), or the code itself where the browser has no name for it.
const names = (() => { try { return new Intl.DisplayNames(["en"], { type: "language" }); } catch { return null; } })();
export const languageName = (code: string) => { try { return names?.of(code) ?? code; } catch { return code; } };

// The world a book goes to when the reader leaves "a new world named after the book": its title before any subtitle.
export const worldForTitle = (title: string) => title.split(/[;:]/)[0].trim() || title;

// The Add book dialog's "Free classics" tab: search our copy of Project Gutenberg's catalogue and add a book; the
// server fetches its EPUB from a mirror and processes it as an upload. `onAdded`: the same reply an upload gets.
export function FreeClassics({ worlds, status, onAdded, onOpenBook }:
  { worlds: World[]; status: ClassicsStatus; onAdded: (r: UploadResult) => void; onOpenBook: (bookId: string) => void }) {
  const [query, setQuery] = useState("");
  const [lang, setLang] = useState(() => {
    const mine = (typeof navigator !== "undefined" ? navigator.language : "").slice(0, 2).toLowerCase();
    return status.languages.some((l) => l.code === mine) ? mine : "";
  });
  const [world, setWorld] = useState(PER_BOOK);
  const [results, setResults] = useState<ClassicBook[] | null>(null);
  const [note, setNote] = useState("");
  const [searching, setSearching] = useState(false);
  const [adding, setAdding] = useState<number | null>(null);
  // The book's download from the mirror, while the server fetches it (null: not fetching, or not known yet).
  const [download, setDownload] = useState<{ received: number; total: number | null } | null>(null);
  const [checking, setChecking] = useState(false);
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);
  const [failure, setFailure] = useState<{ id: number; error: UploadError } | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const seq = useRef(0);

  const run = async (q: string, language: string) => {
    const mine = ++seq.current;
    if (q.trim().length < 2) { setResults(null); setNote(""); setSearching(false); return; }
    setSearching(true);
    const r = await api.searchClassics(q.trim(), language);
    if (mine !== seq.current) return;  // a newer search is on its way
    setSearching(false);
    if (isError(r)) { setResults(null); setNote(CLASSICS.failed); return; }
    if (r.state !== "ready") { setResults(null); setNote(r.state === "preparing" ? CLASSICS.preparing : CLASSICS.unavailable); return; }
    setResults(r.results);
    setNote(r.results.length ? CLASSICS.results(r.results.length) : CLASSICS.noResults);
  };
  useEffect(() => {
    const t = setTimeout(() => { void run(query, lang); }, DEBOUNCE_MS);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, lang]);

  const add = async (book: ClassicBook) => {
    if (adding !== null) return;
    setAdding(book.id); setFailure(null); setDownload(null); setChecking(false);
    const target = world === PER_BOOK ? worldForTitle(book.title) : world;
    const fail = (error: UploadError) => { setAdding(null); setDownload(null); setFailure({ id: book.id, error }); };
    // Not fetched yet: the server answers at once and fetches in the background; poll it, then ask again.
    for (let restarts = 0; ; restarts++) {
      const r = await api.addClassic(book.id, target);
      if (!alive.current) return;
      if ("error" in r) { fail(r as UploadError); return; }
      if (!("fetching" in r)) { setAdding(null); setDownload(null); setChecking(false); onAdded(r); return; }
      setDownload({ received: r.fetching.received, total: r.fetching.total });
      let state: ClassicFetchState["state"] = "fetching";
      while (state === "fetching") {
        await wait(POLL_MS);
        if (!alive.current) return;
        const s = await api.classicFetch(book.id);
        if (!alive.current) return;
        if ("error" in s && !("state" in s)) { fail(s as UploadError); return; }  // unreachable, signed out
        const st = s as ClassicFetchState;
        state = st.state;
        if (st.state === "fetching") setDownload({ received: st.received, total: st.total });
        if (st.state === "failed") { fail({ error: st.error }); return; }
      }
      if (state === "ready") setChecking(true);
      else if (restarts >= MAX_RESTARTS) { fail({ error: { code: "mirror_unavailable", message: "" } }); return; }
    }
  };

  return (
    <div className="classics">
      <p className="hint">{CLASSICS.intro}</p>
      {status.state !== "ready" && (
        <p className="hint" role="status">{status.state === "preparing" ? CLASSICS.preparing : CLASSICS.unavailable}</p>)}
      <form role="search" className="classics-search" onSubmit={(e) => { e.preventDefault(); void run(query, lang); }}>
        <label htmlFor="classics-q">{CLASSICS.searchLabel}</label>
        <div className="classics-row">
          <input ref={input} id="classics-q" type="search" value={query} placeholder={CLASSICS.searchPlaceholder}
            autoComplete="off" maxLength={200} onChange={(e) => setQuery(e.target.value)} />
          <button className="tbtn" type="submit" disabled={searching}>{searching ? CLASSICS.searching : CLASSICS.search}</button>
        </div>
        <div className="classics-row">
          <label htmlFor="classics-lang">{CLASSICS.languageLabel}</label>
          <select id="classics-lang" value={lang} onChange={(e) => setLang(e.target.value)}>
            <option value="">{CLASSICS.anyLanguage}</option>
            {status.languages.map((l) => <option key={l.code} value={l.code}>{languageName(l.code)}</option>)}
          </select>
        </div>
      </form>
      <div className="addworld">
        <label htmlFor="classics-world">{CLASSICS.worldLabel}</label>
        <select id="classics-world" value={world} disabled={adding !== null} onChange={(e) => setWorld(e.target.value)}>
          <option value={PER_BOOK}>{CLASSICS.worldPerBook}</option>
          {worlds.map((w) => <option key={w.id} value={String(w.id)}>{w.name}</option>)}
        </select>
        <p className="hint">{WORLDS.addWorldHint}</p>
      </div>
      <p className="hint" role="status" aria-live="polite">{note}</p>
      {results && results.length > 0 && (
        <ul className="classics-results" aria-label={CLASSICS.tabClassics}>
          {results.map((b) => (
            <li key={b.id} className="classics-item">
              <div className="classics-text">
                <strong>{b.title}</strong>
                <span className="meta">{CLASSICS.byline(b.authors.length ? b.authors : [CLASSICS.unknownAuthor],
                  b.languages.map(languageName).join(", "))}</span>
                <a className="classics-source" href={b.url} target="_blank" rel="noopener noreferrer"
                  aria-label={CLASSICS.sourceLabel(b.title)}>{CLASSICS.source}</a>
                {failure?.id === b.id && (
                  <span className="hint upload-error" role="alert">
                    {uploadError(failure.error.error)}
                    {failure.error.error.code === "already_added" && failure.error.book_id && (
                      <> <button className="linkbtn" type="button" onClick={() => onOpenBook(failure.error.book_id!)}>{UPLOAD.openLibrary}</button></>
                    )}
                  </span>
                )}
                {adding === b.id && <Fetching title={b.title} download={download} checking={checking} />}
              </div>
              <button className="tbtn primary" type="button" disabled={adding !== null} aria-busy={adding === b.id}
                aria-label={CLASSICS.addLabel(b.title)} onClick={() => add(b)}>
                {adding === b.id ? CLASSICS.adding : CLASSICS.add}
              </button>
            </li>
          ))}
        </ul>
      )}
      <p className="hint">{CLASSICS.note}</p>
    </div>
  );
}

// How the book being added is coming along, in its own row of the results.
function Fetching({ title, download, checking }: { title: string; download: { received: number; total: number | null } | null; checking: boolean }) {
  const pct = download?.total ? Math.min(100, Math.round((download.received / download.total) * 100)) : null;
  return (
    <div className="upload-progress" role="status">
      {pct === null || checking
        ? <div className="lib-bar indeterminate" role="progressbar" aria-label={CLASSICS.fetchLabel}><span /></div>
        : <div className="lib-bar" role="progressbar" aria-label={CLASSICS.fetchLabel} aria-valuemin={0} aria-valuemax={100}
            aria-valuenow={pct}><span style={{ width: `${pct}%` }} /></div>}
      <span className="hint">{CLASSICS.fetching(title)}</span>
      {download && !checking && (
        <span className="hint">{CLASSICS.received(size(download.received), download.total ? size(download.total) : null)}</span>)}
      {checking && <span className="hint">{CLASSICS.checking}</span>}
    </div>
  );
}

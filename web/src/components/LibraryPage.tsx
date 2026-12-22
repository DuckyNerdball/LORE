import { useCallback, useEffect, useMemo, useState } from "react";
import { api, isError } from "../api";
import { openAddBook } from "../addBook";
import { facets, filterEntries, isFiltered, activeFilters, clearFilters, sortEntries, SORTS, type SortKey } from "../libraryFilters";
import { loadLayout, saveLayout, type Layout } from "../libraryPrefs";
import { useLibraryQuery } from "../libraryRoute";
import { LIBRARY, PROVIDERS, LIBPAGE } from "../messages";
import { useNarrow } from "../narrow";
import type { LibraryBook, LibraryStatus } from "../types";
import { useLibrary, type BulkResult } from "../useLibrary";
import { BookItem } from "./BookItem";
import { DeleteDialog } from "./DeleteDialog";
import { Icon } from "./icons";
import { LibraryFilters } from "./LibraryFilters";
import { Modal } from "./Modal";
import { MoveDialog } from "./MoveDialog";

// The footer follows the user's provider: Gemini's free tier shows today's requests; Claude, OpenAI and a paid Gemini
// plan show tokens (and an estimated cost where a price is known, and the daily cap when set).
function footer(data: LibraryStatus, showInternals: boolean): string {
  const u = data.usage;
  if (u && u.mode === "metered") return LIBRARY.metered(PROVIDERS.names[u.provider] ?? u.provider, u.tokens_today, u.cost_usd, u.daily_token_cap);
  return LIBRARY.gemini(data.gemini.used_today, data.gemini.limit, data.gemini.answer_reserve, showInternals);
}

function SortSelect({ value, onChange }: { value: SortKey; onChange: (s: SortKey) => void }) {
  return (
    <label className="shelf-sort">
      <span className="visually-hidden">{LIBPAGE.sort}</span>
      <select aria-label={LIBPAGE.sort} value={value} onChange={(e) => onChange(e.target.value as SortKey)}>
        {SORTS.map((s) => <option key={s} value={s}>{LIBPAGE.sorts[s]}</option>)}
      </select>
    </label>
  );
}

/** What a set of books came to: the count done, and each refusal with its reason. */
function Outcome({ done, result, books, onDismiss }: { done: string; result: BulkResult; books: LibraryBook[]; onDismiss: () => void }) {
  const title = (id: string) => books.find((b) => b.id === id)?.title ?? id;
  return (
    <div className="shelf-note" role="status">
      {result.ok.length > 0 && <span>{done}</span>}
      {result.failed.length > 0 && (<>
        <span>{LIBPAGE.someFailed(result.failed.length)}</span>
        <ul>{result.failed.map((f) => <li key={f.id}>{title(f.id)}: {f.message}</li>)}</ul>
      </>)}
      <button type="button" className="linkbtn" onClick={onDismiss}>{LIBRARY.close}</button>
    </div>
  );
}

/** The Library as a page: search, filters, sort, grid or list, and actions on one book or several. The data, the
 *  polling and every action live in `useLibrary`; the filters and sort in `libraryFilters`. */
export function LibraryPage({ showInternals, onChange, onRead, onAsk, onGraph }:
  { showInternals: boolean; onChange?: () => void; onRead: (book: LibraryBook) => void; onAsk: (book: LibraryBook) => void; onGraph: (book: LibraryBook) => void }) {
  const [query, setQuery] = useLibraryQuery();
  const lib = useLibrary({ onChange, focusBook: query.focus });
  const narrow = useNarrow();
  const [layout, setLayout] = useState<Layout>(loadLayout);
  const [selecting, setSelecting] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [moving, setMoving] = useState<string[] | null>(null);
  const [deleting, setDeleting] = useState<string[] | null>(null);
  const [sheet, setSheet] = useState(false);
  const [outcome, setOutcome] = useState<{ done: string; result: BulkResult } | null>(null);
  const [classics, setClassics] = useState(false);
  useEffect(() => {
    let live = true;
    // A failed read only leaves the free-classics entry out.
    void Promise.resolve().then(() => api.classics()).then((r) => { if (live && r && !isError(r) && r.enabled) setClassics(true); }).catch(() => {});
    return () => { live = false; };
  }, []);
  const chooseLayout = (l: Layout) => { setLayout(l); saveLayout(l); };

  const fac = useMemo(() => facets(lib.entries), [lib.entries]);
  const visible = useMemo(() => sortEntries(filterEntries(lib.entries, query), query.sort), [lib.entries, query]);
  const total = lib.entries.length;
  const chosen = lib.entries.filter((e) => picked.has(e.book.id));
  const busyBooks = (ids: string[]) => new Set(lib.entries.filter((e) => ids.includes(e.book.id) && e.processing === "processing").map((e) => e.book.id));
  const byId = (ids: string[]) => lib.books.filter((b) => ids.includes(b.id));
  const toggle = (id: string) => setPicked((p) => { const n = new Set(p); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const stopSelecting = () => { setSelecting(false); setPicked(new Set()); };
  // A set of books gets a note of what came of it; one book's refusal stays on that book instead.
  const done = (result: BulkResult, message: string) => {
    if (result.ok.length + result.failed.length > 1) setOutcome({ done: message, result });
    if (!result.failed.length) stopSelecting();
  };

  const processable = chosen.filter((e) => e.processing === "not_processed" || e.processing === "attention").map((e) => e.book.id);
  const onQuery = useCallback((patch: Parameters<typeof setQuery>[0]) => setQuery(patch), [setQuery]);
  const filters = (
    <LibraryFilters entries={lib.entries} worlds={lib.worlds} facets={fac} query={query} onQuery={onQuery} worldActions={lib.world} />
  );
  const filtered = isFiltered(query);
  const activeCount = activeFilters(query) + (query.q.trim() ? 1 : 0);

  let main: React.ReactNode;
  if (!lib.data) {
    main = lib.failed ? <p className="hint" role="alert">{LIBRARY.unreachable}</p> : <p className="hint">{LIBPAGE.loading}</p>;
  } else if (!total) {
    main = (
      <div className="shelf-empty">
        <h2>{LIBPAGE.emptyTitle}</h2>
        <p>{LIBPAGE.emptyLead}</p>
        <div className="row-start">
          <button className="tbtn primary" type="button" onClick={() => openAddBook()}>{LIBPAGE.add}</button>
          {classics && <button className="tbtn" type="button" onClick={() => openAddBook("classics")}>{LIBPAGE.emptyFreeButton}</button>}
        </div>
        {classics && <p className="hint">{LIBPAGE.emptyFree}</p>}
        {lib.data.sample && (
          <div className="lib-sample">
            <p className="hint">{LIBRARY.sampleLead}</p>
            <button className="tbtn" type="button" disabled={lib.addingSample} onClick={() => void lib.addSample()}>
              {lib.addingSample ? LIBRARY.addingSample : LIBRARY.addSample}</button>
            {lib.sampleError && <p className="hint" role="alert">{lib.sampleError}</p>}
          </div>
        )}
      </div>
    );
  } else if (!visible.length) {
    main = (
      <div className="shelf-empty">
        <h2>{LIBPAGE.noMatchTitle}</h2>
        <p>{LIBPAGE.noMatchLead}</p>
        <button className="tbtn" type="button" onClick={() => setQuery(clearFilters(query))}>{LIBPAGE.clear}</button>
      </div>
    );
  } else {
    main = (
      <ul className={`shelf-books ${layout}`} aria-label={LIBPAGE.region}>
        {visible.map((e) => (
          <BookItem key={e.book.id} entry={e} layout={layout} now={lib.now} busy={lib.busy.has(e.book.id)} error={lib.errors[e.book.id]}
            focus={e.book.id === query.focus} queued={lib.queued.has(e.book.id)} showWorld={query.world === "all"}
            selecting={selecting} selected={picked.has(e.book.id)} onSelect={() => toggle(e.book.id)} onGo={() => void lib.go(e.book.id)}
            actions={{ read: () => onRead(e.book), ask: () => onAsk(e.book), graph: () => onGraph(e.book),
              move: () => setMoving([e.book.id]), remove: () => setDeleting([e.book.id]) }} />
        ))}
      </ul>
    );
  }

  return (
    <main className="shelf" aria-label={LIBPAGE.title}>
      <div className="shelf-top">
        <h1>{LIBPAGE.title}</h1>
        <label className="shelf-search">
          <Icon name="search" size={16} />
          <input type="search" aria-label={LIBPAGE.search} placeholder={LIBPAGE.searchPlaceholder} value={query.q} onChange={(e) => setQuery({ q: e.target.value }, true)} />
        </label>
        <button className="tbtn primary" type="button" onClick={() => openAddBook()}><Icon name="add" size={16} />{LIBPAGE.add}</button>
        <div className="shelf-tools">
          {narrow && <button className="tbtn" type="button" aria-haspopup="dialog" onClick={() => setSheet(true)}><Icon name="filter" size={16} />{LIBPAGE.filtersShow(activeCount)}</button>}
          {!narrow && <SortSelect value={query.sort} onChange={(sort) => setQuery({ sort })} />}
          <button className="tbtn" type="button" aria-pressed={selecting} onClick={() => (selecting ? stopSelecting() : setSelecting(true))}>
            <Icon name="check" size={16} />{selecting ? LIBPAGE.selectDone : LIBPAGE.selectMode}</button>
          <div className="seg" role="group" aria-label={LIBPAGE.layout}>
            <button type="button" aria-pressed={layout === "grid"} aria-label={LIBPAGE.grid} title={LIBPAGE.grid} onClick={() => chooseLayout("grid")}><Icon name="grid" size={16} /></button>
            <button type="button" aria-pressed={layout === "list"} aria-label={LIBPAGE.list} title={LIBPAGE.list} onClick={() => chooseLayout("list")}><Icon name="list" size={16} /></button>
          </div>
        </div>
      </div>
      <div className="shelf-body">
        {!narrow && <aside className="shelf-side" aria-label={LIBPAGE.filtersTitle}>{filters}</aside>}
        <div className="shelf-main">
          <div className="shelf-bar">
            <p className="shelf-count" role="status" aria-live="polite">{LIBPAGE.count(visible.length, total)}</p>
            {filtered && <button type="button" className="linkbtn" onClick={() => setQuery(clearFilters(query))}>{LIBPAGE.clear}</button>}
          </div>
          {selecting && (
            <div className="bulk" role="toolbar" aria-label={LIBPAGE.bulk}>
              <span className="bulk-count" role="status">{LIBPAGE.selected(chosen.length)}</span>
              <button type="button" className="tbtn" onClick={() => setPicked(new Set(visible.map((e) => e.book.id)))}>{LIBPAGE.selectAll}</button>
              <button type="button" className="tbtn" disabled={!chosen.length} onClick={() => setPicked(new Set())}>{LIBPAGE.selectNone}</button>
              <button type="button" className="tbtn" disabled={!chosen.length} onClick={() => setMoving(chosen.map((e) => e.book.id))}>{LIBPAGE.moveSelected}</button>
              <button type="button" className="tbtn" disabled={!processable.length}
                onClick={() => { lib.process(processable); done({ ok: processable, failed: [] }, LIBPAGE.processed(processable.length)); }}>{LIBPAGE.processSelected}</button>
              <button type="button" className="tbtn" disabled={!chosen.length} onClick={() => setDeleting(chosen.map((e) => e.book.id))}>{LIBPAGE.deleteSelected}</button>
            </div>
          )}
          {outcome && <Outcome done={outcome.done} result={outcome.result} books={lib.books} onDismiss={() => setOutcome(null)} />}
          {main}
          {lib.data && <p className="hint lib-foot">{footer(lib.data, showInternals)}</p>}
        </div>
      </div>
      {sheet && (
        <Modal title={LIBPAGE.filtersTitle} sheet onClose={() => setSheet(false)}>
          <div className="sheet-body">
            <div className="filter-group"><h3>{LIBPAGE.sort}</h3><SortSelect value={query.sort} onChange={(sort) => setQuery({ sort })} /></div>
            {filters}
          </div>
          <button type="button" className="tbtn primary" onClick={() => setSheet(false)} data-autofocus>{LIBPAGE.done} ({visible.length})</button>
        </Modal>
      )}
      {moving && (
        <MoveDialog books={byId(moving)} worlds={lib.worlds} onClose={() => setMoving(null)}
          onConfirm={(target) => { const ids = moving.filter((id) => !busyBooks(moving).has(id)); setMoving(null); void lib.move(ids, target).then((r) => done(r, LIBPAGE.moved(r.ok.length))); }} />
      )}
      {deleting && (
        <DeleteDialog books={byId(deleting)} blocked={busyBooks(deleting)} onClose={() => setDeleting(null)}
          onConfirm={async (ids) => { const r = await lib.remove(ids); setDeleting(null); done(r, LIBPAGE.deletedMany(r.ok.length)); }} />
      )}
    </main>
  );
}

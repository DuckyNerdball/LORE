import { useEffect, useRef } from "react";
import { KOSYNC, LIBRARY, LIBPAGE } from "../messages";
import type { Layout } from "../libraryPrefs";
import { readingFraction, readingLine, type LibraryEntry } from "../libraryModel";
import { ActionMenu, type MenuItem } from "./ActionMenu";
import { BookCover } from "./BookCover";
import { BookStatus } from "./BookStatus";

export interface BookActions { read: () => void; ask: () => void; graph: () => void; move: () => void; remove: () => void }

/** One book on the Library page. The grid (a cover card) and the list (a dense row) are this one component: the
 *  layout is a class, and the CSS lays the same parts out two ways. */
export function BookItem({ entry, layout, now, busy, error, focus, queued, showWorld, selecting, selected, onSelect, onGo, actions }:
  { entry: LibraryEntry; layout: Layout; now: number; busy: boolean; error?: string; focus: boolean; queued: boolean; showWorld: boolean;
    selecting: boolean; selected: boolean; onSelect: () => void; onGo: () => void; actions: BookActions }) {
  const { book } = entry;
  const ref = useRef<HTMLLIElement>(null);
  useEffect(() => { if (focus) ref.current?.scrollIntoView?.({ block: "nearest" }); }, [focus]);
  const running = entry.processing === "processing";
  const ready = entry.processing === "ready";
  const reading = readingLine(entry.reading);
  const fraction = readingFraction(entry.reading);
  const items: MenuItem[] = [
    { id: "read", label: LIBPAGE.read, onSelect: actions.read },
    { id: "ask", label: LIBPAGE.ask, onSelect: actions.ask, disabled: !ready, hint: LIBRARY.unprocessed },
    { id: "graph", label: LIBPAGE.graph, onSelect: actions.graph, disabled: !ready, hint: LIBRARY.unprocessed },
    { id: "move", label: LIBPAGE.move, onSelect: actions.move, disabled: running, hint: LIBRARY.deleteBookBusy },
    { id: "delete", label: LIBPAGE.delete, onSelect: actions.remove, disabled: running, hint: LIBRARY.deleteBookBusy, danger: true },
  ];
  return (
    <li ref={ref} className={`book ${layout}${focus ? " focus" : ""}${selected ? " selected" : ""}${selecting ? " selecting" : ""}`} aria-current={focus ? "true" : undefined}>
      {selecting && (
        <label className="book-pick">
          <input type="checkbox" checked={selected} onChange={onSelect} aria-label={LIBPAGE.select(book.title)} />
        </label>
      )}
      {/* A mouse shortcut for the title button below, which keyboards and screen readers use. */}
      <div className="book-cover" onClick={selecting ? onSelect : actions.read}>
        <BookCover title={book.title} author={book.author} />
        {fraction !== null && fraction > 0 && <span className="cover-read" aria-hidden="true"><span style={{ width: `${Math.round(fraction * 100)}%` }} /></span>}
      </div>
      <div className="book-main">
        <div className="book-head">
          <button type="button" className="book-title" onClick={selecting ? onSelect : actions.read}
            aria-label={selecting ? undefined : LIBRARY.action(LIBPAGE.read, book.title)}>{book.title}</button>
          <ActionMenu label={LIBPAGE.menu(book.title)} items={items} />
        </div>
        <div className="book-meta">
          {book.author && <span>{book.author}</span>}
          {book.series && <span>{LIBPAGE.seriesTag(book.series, book.series_index)}</span>}
          {book.gutenberg && (
            <a className="lib-source" href={book.gutenberg.url} target="_blank" rel="noopener noreferrer"
              aria-label={LIBRARY.gutenbergSourceLabel(book.title)}>{LIBRARY.gutenbergSource}</a>)}
        </div>
        <div className="book-tags">
          {showWorld && book.world && <span className="tag world-tag">{book.world}</span>}
          {book.is_sample && <span className="tag sample-tag" title={LIBRARY.sampleTagHint}>{LIBRARY.sampleTag}</span>}
          {book.sync && KOSYNC.libraryTag[book.sync.status] && (
            <span className={`tag kosync-${book.sync.status}`} title={KOSYNC.statusHints[book.sync.status] ?? KOSYNC.sameFile}>
              {KOSYNC.libraryTag[book.sync.status]}</span>)}
          {reading && <span className="book-reading">{reading}</span>}
        </div>
        <BookStatus book={book} now={now} busy={busy || queued} onGo={onGo} />
        {queued && book.job?.state !== "running" && <span className="hint">{LIBPAGE.queued}</span>}
        {error && <p className="hint" role="alert">{error}</p>}
      </div>
    </li>
  );
}

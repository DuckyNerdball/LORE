import { useCallback, useEffect, useId, useRef, useState } from "react";
import { api, isError } from "../api";
import { KOSYNC, POSITION } from "../messages";
import { chapterOptions, limits, pickedSeq, storyOf, summaryLine } from "../progress";
import type { PositionBook, ProgressState, ReadingPositionData, World } from "../types";
import { ALL_WORLDS } from "../worlds";

const STATES: ProgressState[] = ["finished", "reading", "not_started"];
// The raw section of a book's first story chapter: where Reading starts when no chapter is chosen (as the server does).
const storyFirst = (book: PositionBook) => storyOf(book)[0]?.seq ?? 0;

/** The reading progress the server stores per world: each book finished, being read (up to a chapter) or not started.
 *  Spoiler protection is always on: LORE uses only what the list allows, and every book is finished until the reader
 *  says otherwise. In "All worlds" there is one list per world. The server stores each change and fills in the series
 *  order around it (`note` says which other books it marked); `onChange` is called after each stored change so the
 *  graph, the panels and the book list refetch, and `onLimited` says whether anything is held back (the ask box
 *  offers its one-question override then). */
export function useReadingProgress({ world, worlds = [], refreshKey = 0, onChange = () => {}, onLimited }:
  { world: string; worlds?: World[]; refreshKey?: number | string; onChange?: () => void; onLimited?: (limited: boolean) => void }) {
  const ids = world === ALL_WORLDS ? worlds.map((w) => String(w.id)) : [world];
  const key = ids.join(",");
  const [data, setData] = useState<Record<string, ReadingPositionData>>({});
  const [loaded, setLoaded] = useState(false);
  const [failed, setFailed] = useState<"load" | "save" | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const live = useRef(true);
  // Changes are sent one after another, so a quick run of them is stored in the order made.
  const queue = useRef<Promise<void>>(Promise.resolve());

  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  // Load every shown world's list (a reply for worlds since left is dropped); again when the library changes, so a
  // book just added is listed (finished, like every new book).
  const shownKey = useRef("");
  useEffect(() => {
    // A refresh of the same worlds keeps the list on screen until the new one comes.
    if (shownKey.current !== key) { setData({}); setLoaded(false); setNote(null); }
    shownKey.current = key;
    setFailed(null);
    const shown = key ? key.split(",") : [];
    if (!shown.length) { setLoaded(true); return; }
    let current = true;
    Promise.all(shown.map((id) => api.readingPosition(id))).then((replies) => {
      if (!current) return;
      const got: Record<string, ReadingPositionData> = {};
      replies.forEach((r, i) => { if (!isError(r)) got[shown[i]] = r; });
      setData(got); setLoaded(true);
      if (replies.every(isError)) setFailed("load");
    });
    return () => { current = false; };
  }, [key, refreshKey]);
  const lists = ids.map((id) => data[id]).filter((d): d is ReadingPositionData => !!d);
  const limited = limits(lists);
  useEffect(() => { onLimited?.(limited); }, [limited, onLimited]);

  const change = useCallback((wid: string, book: PositionBook, state: ProgressState, chapter?: number) => {
    // The choice shows at once; the server's list (with the series filled in) replaces it when it comes, and a
    // refused change puts the list back as it was.
    let before: ReadingPositionData | undefined;
    setData((d) => {
      before = d[wid];
      if (!before) return d;
      const shown = { ...book, state, forced: false, progress_chapter: state === "reading" ? chapter ?? (book.state === "reading" ? book.progress_chapter : storyFirst(book)) : 0 };
      return { ...d, [wid]: { ...before, books: before.books.map((b) => (b.id === book.id ? shown : b)) } };
    });
    queue.current = queue.current.then(async () => {
      const r = await api.setReadingPosition(wid, { change: { book_id: book.id, state, ...(chapter != null ? { chapter } : {}) } });
      if (!live.current) return;
      if (isError(r)) { setFailed("save"); if (before) { const was = before; setData((d) => ({ ...d, [wid]: was })); } return; }
      setFailed(null);
      setData((d) => ({ ...d, [wid]: r }));
      const titles = new Map(r.books.map((b) => [b.id, b.title]));
      const filled = (r.filled ?? []).map((f) => ({ title: titles.get(f.id) ?? f.id, state: f.state }));
      setNote(filled.length ? POSITION.filled(filled) : null);
      onChange();
    });
  }, [onChange]);

  return { ids, data, lists, loaded, failed, note, limited, change };
}

/** The list itself: a heading, every shown world's books with their states, and where answers stop. */
export function ProgressSection({ world, progress }: { world: string; progress: ReturnType<typeof useReadingProgress> }) {
  const { ids, data, lists, loaded, failed, note, change } = progress;
  const uid = useId();
  const books = lists.reduce((n, l) => n + l.books.length, 0);
  const heading = POSITION.heading(world === ALL_WORLDS ? POSITION.allWorlds : lists[0]?.world.name ?? "");
  return (
    <section className="prog" aria-labelledby={`${uid}-h`}>
      <h3 className="prog-heading" id={`${uid}-h`}>{heading}</h3>
      {!loaded && <p className="hint">{POSITION.loading}</p>}
      {loaded && failed === "load" && <p className="note" role="alert">{POSITION.loadFailed}</p>}
      {loaded && failed !== "load" && books === 0 && <p className="hint">{POSITION.noBooks}</p>}
      {loaded && books > 0 && (<>
        <div className="prog-list">
          {ids.map((wid) => data[wid]).filter((d): d is ReadingPositionData => !!d && d.books.length > 0).map((d) => (
            <section key={d.world.id} className="prog-world" aria-label={world === ALL_WORLDS ? d.world.name : undefined}>
              {world === ALL_WORLDS && <h4>{d.world.name}</h4>}
              <ul className="prog-books">
                {d.books.map((b) => <BookRow key={b.id} uid={`${uid}-${d.world.id}-${b.id}`} book={b} worldName={d.world.name}
                  onState={(s) => change(String(d.world.id), b, s)}
                  onChapter={(seq) => change(String(d.world.id), b, "reading", seq)} />)}
              </ul>
              {world === ALL_WORLDS && <p className="prog-summary">{summaryLine(d.books)}</p>}
            </section>
          ))}
        </div>
        {note && <p className="prog-filled" role="status">{note}</p>}
        {failed === "save" && <p className="note" role="alert">{POSITION.failed}</p>}
        <div className="prog-foot">
          <p className="prog-lead">{POSITION.lead}</p>
          {world !== ALL_WORLDS && lists[0] && <p className="prog-summary">{summaryLine(lists[0].books)}</p>}
        </div>
      </>)}
    </section>
  );
}

function BookRow({ uid, book, worldName, onState, onChapter }:
  { uid: string; book: PositionBook; worldName: string; onState: (s: ProgressState) => void; onChapter: (seq: number) => void }) {
  const titleId = `${uid}-t`;
  return (
    <li className={`prog-book${book.state === "reading" ? " reading" : ""}`}>
      <span className="prog-name">
        <span className="prog-title" id={titleId}>{book.title}</span>
        {book.series && book.series_index != null && <span className="prog-series">{POSITION.seriesTag(book.series, book.series_index, book.series.trim().toLowerCase() === worldName.trim().toLowerCase())}</span>}
      </span>
      <div className="prog-states" role="radiogroup" aria-labelledby={titleId}>
        {STATES.map((s) => (
          <label key={s} className={`prog-state${book.state === s ? " on" : ""}`}>
            <input type="radio" name={`${uid}-state`} value={s} checked={book.state === s} onChange={() => onState(s)} />
            <span>{POSITION.states[s]}</span>
          </label>
        ))}
      </div>
      {book.state === "reading" && (
        <label className="prog-chapter">
          <span aria-hidden="true">{POSITION.chapterLabel}</span>
          <select aria-label={POSITION.chapterLabelFor(book.title)} value={pickedSeq(book)} onChange={(e) => onChapter(Number(e.target.value))}>
            {chapterOptions(book).map((o) => <option key={o.seq} value={o.seq}>{o.label}</option>)}
          </select>
        </label>
      )}
      {book.forced && <p className="hint prog-forced">{POSITION.forced}</p>}
      {book.sync?.status === "linked" && (
        <p className="hint prog-synced">{KOSYNC.synced(book.sync.percentage != null ? KOSYNC.percent(book.sync.percentage) : null, book.sync.device)}</p>
      )}
    </li>
  );
}

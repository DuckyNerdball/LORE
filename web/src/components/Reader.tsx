import { useCallback, useEffect, useId, useRef, useState } from "react";
import { api, isError } from "../api";
import { READER } from "../messages";
import { DEFAULT_TEXT, loadLastBook, loadPlace, loadText, savePlace, saveText, SIZE_MAX, SIZE_MIN, type FontFamily, type TextSettings, type Width } from "../readerStore";
import type { ReaderTarget } from "../readerLink";
import type { Book, ChapterRef, ChapterText, World } from "../types";
import { SelectionPopover, type Selected } from "./SelectionPopover";

/** What the reader hands to the chat: the passage, and where in the book it is. */
export interface ReadSelection { quote: string; bookId: string; chapter?: number; chunkId?: string; bookTitle?: string }

type Loaded = { status: "loading" } | { status: "error" } | { status: "ok"; chapter: ChapterText };

const FLASH_MS = 2600;

/** Read mode: a book's Contents, one chapter at a time in comfortable type, text settings (Aa), previous and next, and
 *  the place remembered per book. Reading is never limited (it is the reader's own book); the gentle prompt offers to
 *  move the spoiler limit when a chapter is past it, and never moves it by itself. */
export function Reader({ books, worlds = [], target, onAsk, onWhat, onPositionChange }:
  { books: Book[]; worlds?: World[]; target: ReaderTarget | null;
    onAsk: (s: ReadSelection) => void; onWhat: (s: ReadSelection) => void; onPositionChange?: () => void }) {
  const readable = books.filter((b) => b.status === "graphed");
  const [bookId, setBookId] = useState<string | null>(() => target?.bookId ?? loadLastBook());
  const [chapters, setChapters] = useState<ChapterRef[] | null>(null);
  const [seq, setSeq] = useState<number | null>(null);
  const [loaded, setLoaded] = useState<Loaded>({ status: "loading" });
  const [text, setText] = useState<TextSettings>(() => loadText());
  const [showContents, setShowContents] = useState(false);
  const [showText, setShowText] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const scroller = useRef<HTMLDivElement>(null);
  const article = useRef<HTMLElement>(null);
  const jump = useRef<ReaderTarget | null>(target);
  const handled = useRef<number | undefined>(undefined);
  const uid = useId();

  // The book on screen: the target's, else the remembered one, else the first; one that is not in this list is dropped.
  useEffect(() => {
    if (!readable.length) return;
    if (!bookId || !readable.some((b) => b.id === bookId)) setBookId(readable[0].id);
  }, [readable, bookId]);
  // A citation (a new target) opens its book and chapter and then its passage.
  useEffect(() => {
    if (!target || handled.current === target.nonce && target.nonce !== undefined) return;
    handled.current = target.nonce;
    jump.current = target;
    setBookId(target.bookId);
    setSeq(target.seq);
    setAttempt((n) => n + 1);
  }, [target]);

  // The contents of the book; the chapter to open is the target's, the remembered one, or the first.
  useEffect(() => {
    if (!bookId) return;
    let live = true;
    setChapters(null);
    api.chapters(bookId).then((r) => {
      if (!live) return;
      const list = isError(r) ? [] : r.chapters;
      setChapters(list);
      setSeq((cur) => {
        if (jump.current && jump.current.bookId === bookId) return jump.current.seq;
        const stored = loadPlace(bookId);
        if (cur !== null && list.some((c) => c.seq === cur)) return cur;
        if (stored && list.some((c) => c.seq === stored.seq)) return stored.seq;
        return list[0]?.seq ?? null;
      });
    });
    return () => { live = false; };
  }, [bookId]);

  // One chapter's text.
  useEffect(() => {
    if (!bookId || seq === null) return;
    let live = true;
    setLoaded({ status: "loading" });
    api.chapter(bookId, seq).then((r) => { if (live) setLoaded(isError(r) ? { status: "error" } : { status: "ok", chapter: r }); });
    return () => { live = false; };
  }, [bookId, seq, attempt]);

  // Once a chapter is drawn: scroll to the cited passage and flash it, or back to where the reader was, or to the top.
  const shown = loaded.status === "ok" ? loaded.chapter : null;
  useEffect(() => {
    if (!shown || !scroller.current) return;
    const el = scroller.current;
    const j = jump.current;
    if (j && j.bookId === shown.book_id && j.seq === shown.seq) {
      jump.current = null;
      const at = j.chunkId ? shown.anchors?.find((a) => a.chunk_id === j.chunkId) : undefined;
      const block = at && shown.paragraphs ? el.querySelector<HTMLElement>(`[data-p="${at.paragraph}"]`)
        : j.chunkId ? Array.from(el.querySelectorAll<HTMLElement>("[data-chunk-id]")).find((b) => b.dataset.chunkId === j.chunkId) : undefined;
      if (block) {
        block.scrollIntoView?.({ block: "center" });
        block.classList.add("flash");
        const t = setTimeout(() => block.classList.remove("flash"), FLASH_MS);
        return () => clearTimeout(t);
      }
      el.scrollTop = 0;
      return;
    }
    const place = loadPlace(shown.book_id);
    el.scrollTop = place && place.seq === shown.seq ? place.scroll : 0;
  }, [shown]);

  // The place is remembered as the reader scrolls (and when the chapter changes).
  useEffect(() => { if (shown) savePlace(shown.book_id, { seq: shown.seq, scroll: loadPlace(shown.book_id)?.seq === shown.seq ? loadPlace(shown.book_id)!.scroll : 0 }); }, [shown]);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const onScroll = () => {
    clearTimeout(timer.current);
    timer.current = setTimeout(() => { if (shown && scroller.current) savePlace(shown.book_id, { seq: shown.seq, scroll: scroller.current.scrollTop }); }, 250);
  };
  useEffect(() => () => clearTimeout(timer.current), []);

  const change = (patch: Partial<TextSettings>) => setText((t) => { const next = { ...t, ...patch }; saveText(next); return next; });
  const go = (to: number | null) => { if (to !== null) { jump.current = null; setSeq(to); } };
  const book = readable.find((b) => b.id === bookId);
  const selection = (s: Selected): ReadSelection => ({ quote: s.quote, bookId: shown?.book_id ?? bookId ?? "", chapter: shown?.number ?? undefined,
    chunkId: s.chunkId, bookTitle: shown?.book_title });

  if (!readable.length) return <section className="pane reader" aria-label={READER.region}><p className="empty reader-empty">{READER.noBooks}</p></section>;
  return (
    <section className="pane reader" aria-label={READER.region}>
      <div className="reader-bar">
        <button className="tbtn" type="button" aria-expanded={showContents} aria-controls={`${uid}-toc`} onClick={() => setShowContents((o) => !o)}>{READER.contents}</button>
        {readable.length > 1 && (
          <select aria-label={READER.bookLabel} value={bookId ?? ""} onChange={(e) => { jump.current = null; setSeq(null); setBookId(e.target.value); }}>
            {readable.map((b) => <option key={b.id} value={b.id}>{b.title}</option>)}
          </select>
        )}
        <span className="reader-title">{readable.length > 1 ? "" : book?.title}</span>
        <span className="spacer" />
        <div className="aa-wrap">
          <button className="tbtn" type="button" aria-haspopup="dialog" aria-expanded={showText} aria-label={READER.textSettingsLabel} onClick={() => setShowText((o) => !o)}>{READER.textSettings}</button>
          {showText && <TextSettingsPanel text={text} onChange={change} onClose={() => setShowText(false)} />}
        </div>
      </div>
      <div className="reader-body">
        {showContents && (
          <nav id={`${uid}-toc`} className="reader-toc" aria-label={READER.contents}>
            <ol>
              {(chapters ?? []).map((c) => (
                <li key={c.seq}><button type="button" className={c.seq === seq ? "on" : undefined} aria-current={c.seq === seq ? "true" : undefined}
                  onClick={() => { go(c.seq); setShowContents(window.innerWidth > 900); }}>{READER.chapterItem(c.number, c.heading)}</button></li>
              ))}
            </ol>
          </nav>
        )}
        <div className="reader-scroll" ref={scroller} onScroll={onScroll}>
          {loaded.status === "loading" && <p className="note reader-note" role="status">{READER.loading}</p>}
          {loaded.status === "error" && (
            <p className="note reader-note" role="alert">{READER.failed}{" "}
              <button className="tbtn" type="button" onClick={() => setAttempt((n) => n + 1)}>{READER.retry}</button></p>
          )}
          {shown && (
            <article ref={article} className={`reader-text ${text.family} ${text.width}`} style={{ fontSize: text.size }} aria-label={READER.chapterTitle(shown.number, shown.heading)}>
              <h2>{READER.chapterTitle(shown.number, shown.heading)}</h2>
              <PositionPrompt chapter={shown} worlds={worlds} onMoved={onPositionChange} />
              {shown.paragraphs ? shown.paragraphs.map((p, i) => (
                <div key={i} data-p={i} data-chunk-id={chunkOfParagraph(shown, i)} className="rblock">
                  {p.scene_break && <hr className="scene-break" aria-label={READER.sceneBreak} />}
                  <p>{p.text}</p>
                </div>
              )) : shown.blocks.map((b) => (
                <div key={b.chunk_id} data-chunk-id={b.chunk_id} className="rblock">
                  {b.scene_break && <hr className="scene-break" aria-label={READER.sceneBreak} />}
                  <p>{b.text}</p>
                </div>
              ))}
              <nav className="chapter-nav" aria-label={READER.contents}>
                <button className="tbtn" type="button" disabled={shown.prev === null} aria-label={READER.prevLabel} onClick={() => go(shown.prev)}>{READER.prev}</button>
                <button className="tbtn" type="button" disabled={shown.next === null} aria-label={READER.nextLabel} onClick={() => go(shown.next)}>{READER.next}</button>
              </nav>
            </article>
          )}
        </div>
      </div>
      <SelectionPopover area={article} onAsk={(s) => onAsk(selection(s))} onWhat={(s) => onWhat(selection(s))} />
    </section>
  );
}

function TextSettingsPanel({ text, onChange, onClose }: { text: TextSettings; onChange: (p: Partial<TextSettings>) => void; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => { ref.current?.querySelector<HTMLElement>("input,button")?.focus(); }, []);
  const families: FontFamily[] = ["serif", "sans"];
  const widths: Width[] = ["narrow", "medium", "wide"];
  return (
    <div className="aa-panel" role="dialog" aria-label={READER.textSettingsLabel} ref={ref} onKeyDown={(e) => { if (e.key === "Escape") onClose(); }}>
      <label>{READER.fontSize}
        <input type="range" min={SIZE_MIN} max={SIZE_MAX} step={1} value={text.size} aria-valuetext={`${text.size} px`}
          onChange={(e) => onChange({ size: Number(e.target.value) })} />
      </label>
      <fieldset><legend>{READER.family}</legend>
        {families.map((f) => <label key={f}><input type="radio" name="reader-family" checked={text.family === f} onChange={() => onChange({ family: f })} />{READER[f]}</label>)}
      </fieldset>
      <fieldset><legend>{READER.lineWidth}</legend>
        {widths.map((w) => <label key={w}><input type="radio" name="reader-width" checked={text.width === w} onChange={() => onChange({ width: w })} />{READER[w]}</label>)}
      </fieldset>
      <button className="tbtn" type="button" onClick={() => onChange(DEFAULT_TEXT)}>Reset</button>
    </div>
  );
}

/** "You're reading chapter N, move your spoiler limit here?" when the open chapter is past the saved reading position. */
function PositionPrompt({ chapter, worlds, onMoved }: { chapter: ChapterText; worlds: World[]; onMoved?: () => void }) {
  const world = worlds.find((w) => w.books.some((b) => b.id === chapter.book_id));
  const [past, setPast] = useState(false);
  const [done, setDone] = useState<"moved" | "dismissed" | null>(null);
  useEffect(() => {
    setDone(null); setPast(false);
    if (!world || !chapter.number) return;
    let live = true;
    api.readingPosition(String(world.id)).then((r) => {
      if (!live || isError(r)) return;
      const b = r.books.find((x) => x.id === chapter.book_id);
      setPast(Boolean(b && b.state !== "finished" && chapter.seq > b.progress_chapter));
    });
    return () => { live = false; };
  }, [world?.id, chapter.book_id, chapter.seq, chapter.number]);
  const move = useCallback(async () => {
    if (!world) return;
    const r = await api.setReadingPosition(String(world.id), { change: { book_id: chapter.book_id, state: "reading", chapter: chapter.seq } });
    if (!isError(r)) { setDone("moved"); onMoved?.(); }
  }, [world, chapter.book_id, chapter.seq, onMoved]);
  if (done === "moved") return <p className="position-prompt" role="status">{READER.positionMoved}</p>;
  if (!past || done || !chapter.number) return null;
  return (
    <div className="position-prompt" role="status">
      <span>{READER.positionPrompt(chapter.number)}</span>
      <button className="tbtn primary" type="button" onClick={() => void move()}>{READER.positionMove}</button>
      <button className="tbtn" type="button" onClick={() => setDone("dismissed")}>{READER.positionKeep}</button>
    </div>
  );
}

/** The passage a paragraph belongs to: the last one that starts at or before it (what a selection there is about). */
function chunkOfParagraph(c: ChapterText, i: number): string | undefined {
  let found: string | undefined;
  for (const a of c.anchors ?? []) { if (a.paragraph <= i) found = a.chunk_id; else break; }
  return found ?? c.anchors?.[0]?.chunk_id;
}

import { Icon } from "./icons";
import { createPortal } from "react-dom";
import { memo, useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, isError } from "../api";
import { READER } from "../messages";
import { DEFAULT_TEXT, loadFill, loadLastBook, loadPlace, loadText, saveFill, savePlace, saveText, SIZE_MAX, SIZE_MIN, type FontFamily, type ReadMode, type TextSettings, type Width } from "../readerStore";
import type { ReaderTarget } from "../readerLink";
import { useTouchLayout } from "../narrow";
import { coarsePointer, usePageTurn } from "../usePageTurn";
import { bookPage, estimateCharsPerPage, pageAtFraction } from "../pageCount";
import { splitSentences } from "../sentences";
import { useKosync } from "../useKosync";
import type { Book, ChapterRef, ChapterText, LibraryBook, LibraryStatus, MatterRef, World } from "../types";
import { isUnstarted } from "../offer";
import { ReaderOffer } from "./ReaderOffer";
import { NoteSlot } from "./NoteSlot";
import { SelectionPopover, type Pick } from "./SelectionPopover";
import { EmptyShelf } from "./Shelf";

/** What the reader hands to the chat: the passage, and where in the book it is. */
export interface ReadSelection { quote: string; bookId: string; chapter?: number; chunkId?: string; bookTitle?: string }

/** One entry of the book in reading order: a story chapter, or front or back matter. */
export interface Entry { seq: number; number: number | null; heading: string | null; kind: "story" | "front" | "back"; chars?: number }
interface Pending { seq: number; chunkId?: string; frac?: number; story?: boolean }
interface View { seq: number; frac: number; page?: number; pages?: number }

const FLASH_MS = 2600;
// Column width in em, for one column and for each of two (a spread), by the line width chosen.
const COLUMN_EM: Record<Width, [number, number]> = { narrow: [30, 24], medium: [38, 30], wide: [46, 36] };
const MAX_WINDOW = 5;          // chapters kept in the page at once; far ones are unloaded
const NEAR = 1500;             // pixels from an end at which the next chapter is fetched (scroll)
const WHEEL_LOCK_MS = 450;     // after a wheel turn, no other turn for this long
const WHEEL_QUIET_MS = 180;    // ...and until the wheel has been still this long (trackpad momentum)
const HIDE_AFTER = 24;         // pixels scrolled before the top bar gets out of the way

const entriesOf = (chapters: ChapterRef[], matter: MatterRef[] = []): Entry[] =>
  [...chapters.map((c): Entry => ({ seq: c.seq, number: c.number, heading: c.heading, kind: "story", chars: c.chars })),
    ...matter.map((m): Entry => ({ seq: m.seq, number: null, heading: m.heading, kind: m.matter, chars: m.chars }))].sort((a, b) => a.seq - b.seq);

/** The chapters on the page: a window of the book in reading order. Chapters are fetched as the reader nears an end of
 *  the window (never rendered half-loaded, so nothing above the reader changes height under them) and far ones are
 *  dropped. `before` runs just before the window changes, so the view can remember where it is. */
function useChapters(bookId: string | null, order: Entry[], before: () => void, canDrop: (lo: boolean, seq: number) => boolean) {
  const cache = useRef(new Map<number, ChapterText>());
  const inflight = useRef(new Map<number, Promise<ChapterText | null>>());
  const rangeRef = useRef<{ lo: number; hi: number } | null>(null);
  const [range, setRangeState] = useState<{ lo: number; hi: number } | null>(null);
  const [failed, setFailed] = useState(false);
  const orderRef = useRef(order); orderRef.current = order;
  const beforeRef = useRef(before); beforeRef.current = before;
  const dropRef = useRef(canDrop); dropRef.current = canDrop;
  const setRange = (r: { lo: number; hi: number } | null) => { rangeRef.current = r; setRangeState(r); };
  useEffect(() => { cache.current.clear(); inflight.current.clear(); setRange(null); setFailed(false); }, [bookId]);
  const load = useCallback((i: number): Promise<ChapterText | null> => {
    const e = orderRef.current[i];
    if (!e || !bookId) return Promise.resolve(null);
    const hit = cache.current.get(e.seq);
    if (hit) return Promise.resolve(hit);
    let p = inflight.current.get(e.seq);
    if (!p) {
      p = api.chapter(bookId, e.seq).then((r) => { inflight.current.delete(e.seq); if (isError(r)) return null; cache.current.set(e.seq, r); return r; });
      inflight.current.set(e.seq, p);
    }
    return p;
  }, [bookId]);
  const inRange = (seq: number) => { const r = rangeRef.current; if (!r) return false; const i = orderRef.current.findIndex((e) => e.seq === seq); return i >= r.lo && i <= r.hi; };
  const open = useCallback(async (seq: number) => {
    const i = orderRef.current.findIndex((e) => e.seq === seq);
    if (i < 0) return false;
    const ch = await load(i);
    if (!ch) { setFailed(true); return false; }
    setFailed(false);
    setRange({ lo: i, hi: i });
    return true;
  }, [load]);
  const trim = (lo: number, hi: number) => {
    const o = orderRef.current;
    while (hi - lo + 1 > MAX_WINDOW) {
      if (dropRef.current(true, o[lo].seq)) lo++;
      else if (dropRef.current(false, o[hi].seq)) hi--;
      else break;
    }
    return { lo, hi };
  };
  const extend = useCallback(async (dir: 1 | -1) => {
    const r = rangeRef.current;
    if (!r) return false;
    const i = dir > 0 ? r.hi + 1 : r.lo - 1;
    if (i < 0 || i >= orderRef.current.length) return false;
    const ch = await load(i);
    const now = rangeRef.current;
    if (!ch || !now || now.lo !== r.lo || now.hi !== r.hi) return false;
    beforeRef.current();
    setRange(trim(dir < 0 ? i : now.lo, dir > 0 ? i : now.hi));
    return true;
  }, [load]);  // eslint-disable-line react-hooks/exhaustive-deps
  const shrink = useCallback(() => {
    const r = rangeRef.current;
    if (!r || r.hi - r.lo + 1 <= MAX_WINDOW) return;
    const t = trim(r.lo, r.hi);
    if (t.lo !== r.lo || t.hi !== r.hi) { beforeRef.current(); setRange(t); }
  }, []);  // eslint-disable-line react-hooks/exhaustive-deps
  const chapters = range ? order.slice(range.lo, range.hi + 1).map((e) => cache.current.get(e.seq)).filter((c): c is ChapterText => Boolean(c)) : [];
  return { chapters, range, failed, open, extend, shrink, inRange, get: (seq: number) => cache.current.get(seq) };
}

const hostOf = (root: HTMLElement | null, pages: boolean) => root?.querySelector<HTMLElement>(pages ? ".pages-clip" : ".reader-scroll") ?? null;
/** The first paragraph (anything with a data-key) still on screen, and where its edge sits in the host. */
function firstVisible(host: HTMLElement, pages: boolean): { el: HTMLElement; pos: number } | null {
  const hr = host.getBoundingClientRect();
  for (const el of host.querySelectorAll<HTMLElement>("[data-key]")) {
    const r = el.getBoundingClientRect();
    if (pages ? r.right > hr.left + 2 : r.bottom > hr.top + 2) return { el, pos: pages ? r.left - hr.left : r.top - hr.top };
  }
  return null;
}
// A two-page spread needs this much room (the pane's width less its padding) for two columns of the chosen width.
const fitsSpread = (width: number, w: Width, size: number) => width - 128 >= (2 * COLUMN_EM[w][1] + 4) * size;
const stepOf = (clip: HTMLElement) => clip.clientWidth + (parseFloat(getComputedStyle(clip.firstElementChild ?? clip).columnGap) || 0);

/** Read mode: the book as one continuous text. Scroll (the default) or Pages (columns, turned by key, tap or swipe); the
 *  next chapter flows in as the reader nears the end of this one. Contents and the book picker only jump. The place is
 *  remembered per book. Reading is never limited (it is the reader's own book): the gentle prompt offers to move the
 *  spoiler limit when the chapter in view is past it, and never moves it by itself. */
export function Reader({ books, worlds = [], target, onAsk, onWhat, onPositionChange, onChrome, onBook, chromeHidden = false, barSlot = null, status = null, onShelfChange, onPage, note = null }:
  { books: Book[]; worlds?: World[]; target: ReaderTarget | null;
    onAsk: (s: ReadSelection) => void; onWhat: (s: ReadSelection) => void; onPositionChange?: () => void;
    onChrome?: (hidden: boolean) => void; onBook?: (bookId: string | null) => void; chromeHidden?: boolean; barSlot?: HTMLElement | null;
    // The library's book status (which books are set up, and how setting up goes), and the sample added to an empty one.
    status?: LibraryStatus | null; onShelfChange?: () => void; onPage?: () => void;
    // Shown under the text in place of the book's own offer or chip.
    note?: ReactNode }) {
  // Every book can be read, set up or not.
  const readable = books;
  const [bookId, setBookId] = useState<string | null>(() => target?.bookId ?? loadLastBook());
  const [order, setOrder] = useState<Entry[] | null>(null);
  const [text, setText] = useState<TextSettings>(() => loadText());
  const [showContents, setShowContents] = useState(false);
  const [showText, setShowText] = useState(false);
  const [view, setView] = useState<View | null>(null);
  const [pick, setPick] = useState<Pick | null>(null);
  const [cols, setCols] = useState(1);
  const [canSpread, setCanSpread] = useState(false);
  const [nonce, setNonce] = useState(0);
  // Two-page spread: chapters (by seq) that get a blank column before them so they begin on a new spread.
  const [spacers, setSpacers] = useState<number[]>([]);
  const root = useRef<HTMLElement>(null);
  const pickSource = useRef<"selection" | "click">("selection");
  const pending = useRef<Pending | null>(null);
  const anchor = useRef<{ key: string; pos: number } | null>(null);
  const busy = useRef(false);
  const lastTop = useRef(0);
  const uid = useId();
  const pages = text.mode === "pages";
  const viewRef = useRef<View | null>(null);
  viewRef.current = view;

  const capture = useCallback(() => {
    const host = hostOf(root.current, pages);
    const first = host && firstVisible(host, pages);
    if (host && first) anchor.current = { key: first.el.dataset.key!, pos: first.pos };
  }, [pages]);
  // The paragraph at the top of the view (the left of it, in Pages) and the clip's size when it was last seen: what a
  // resize puts back on screen, on the page that holds it.
  const resting = useRef<{ key: string; w: number; h: number } | null>(null);
  const canDrop = useCallback((lo: boolean, seq: number) => {
    const host = hostOf(root.current, pages);
    const sec = host?.querySelector<HTMLElement>(`[data-seq="${seq}"]`);
    if (!host || !sec) return true;
    const hr = host.getBoundingClientRect(), r = sec.getBoundingClientRect();
    const far = pages ? stepOf(host) * 3 : NEAR + 1000;
    return pages ? (lo ? r.right < hr.left - far : r.left > hr.right + far) : (lo ? r.bottom < hr.top - far : r.top > hr.bottom + far);
  }, [pages]);
  const win = useChapters(bookId, order ?? [], capture, canDrop);
  const { chapters, range, failed, open, extend, shrink, inRange } = win;

  // The book on screen: the target's, else the remembered one, else the first; one that is not in this list is dropped.
  useEffect(() => {
    if (!readable.length) return;
    // A book just added may not be in the list yet: it is left alone.
    if (!bookId || (bookId !== target?.bookId && !readable.some((b) => b.id === bookId))) setBookId(readable[0].id);
  }, [readable, bookId]);
  useEffect(() => { onBook?.(bookId); }, [bookId, onBook]);

  const go = useCallback((p: Pending) => {
    pending.current = p;
    if (inRange(p.seq)) setNonce((n) => n + 1); else void open(p.seq);
  }, [inRange, open]);

  // The book's contents, then where to open: a citation's passage, the remembered place, or the first story chapter.
  const firstTarget = useRef(target);
  useEffect(() => {
    if (!bookId) return;
    let live = true;
    setOrder(null); setView(null); setSpacers([]);
    api.chapters(bookId).then((r) => {
      if (!live) return;
      const list = isError(r) ? [] : entriesOf(r.chapters, r.matter);
      setOrder(list);
      const t = firstTarget.current;
      firstTarget.current = null;
      const place = loadPlace(bookId);
      const first = list.find((e) => e.kind === "story") ?? list[0];
      const onFront = place ? list.find((e) => e.seq === place.seq)?.kind === "front" : false;
      const cited = t && t.bookId === bookId ? list.find((e) => e.seq === t.seq) : undefined;
      const start: Pending | null = cited ? { seq: cited.seq, chunkId: t?.chunkId }
        : place && !onFront && list.some((e) => e.seq === place.seq) ? { seq: place.seq, frac: place.scroll }
        : first ? { seq: first.seq, story: true } : null;
      startAt.current = start;
    });
    return () => { live = false; };
  }, [bookId]);  // eslint-disable-line react-hooks/exhaustive-deps
  // Once the contents are in (the window can then find its chapters), open at the start.
  const startAt = useRef<Pending | null>(null);
  useEffect(() => {
    const s = startAt.current;
    if (!order || !s) return;
    startAt.current = null;
    pending.current = s;
    void open(s.seq);
  }, [order]);  // eslint-disable-line react-hooks/exhaustive-deps

  // A citation: this book, that chapter, that passage.
  const lastNonce = useRef<number | undefined>(target?.nonce);
  useEffect(() => {
    if (!target || target.nonce === lastNonce.current) return;
    lastNonce.current = target.nonce;
    if (target.bookId !== bookId) { firstTarget.current = target; setBookId(target.bookId); return; }
    if (target.seq !== undefined) go({ seq: target.seq, chunkId: target.chunkId });
  }, [target]);  // eslint-disable-line react-hooks/exhaustive-deps

  // Where the view is now: the chapter under the reading line and how far through it (and the page, in Pages).
  const measure = useCallback((): View | null => {
    const host = hostOf(root.current, pages);
    if (!host) return null;
    const hr = host.getBoundingClientRect();
    const secs = Array.from(host.querySelectorAll<HTMLElement>("[data-seq]"));
    if (!secs.length) return null;
    if (pages) {
      const step = stepOf(host), x = hr.left + 4;
      const sec = secs.find((s) => { const r = s.getBoundingClientRect(); return r.left <= x && x < r.right; }) ?? secs[0];
      const r = sec.getBoundingClientRect();
      const total = Math.max(1, Math.ceil((r.width + (step - host.clientWidth)) / step));
      const page = Math.min(total, Math.max(1, Math.floor((x - r.left) / step) + 1));
      return { seq: Number(sec.dataset.seq), frac: total > 1 ? (page - 1) / total : 0, page, pages: total };
    }
    const line = hr.top + hr.height * 0.3;
    const sec = secs.find((s) => { const r = s.getBoundingClientRect(); return r.top <= line && line < r.bottom; }) ?? (secs[0].getBoundingClientRect().top > line ? secs[0] : secs[secs.length - 1]);
    const r = sec.getBoundingClientRect();
    return { seq: Number(sec.dataset.seq), frac: Math.min(1, Math.max(0, (line - r.top) / Math.max(1, r.height))) };
  }, [pages]);
  const save = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const unsaved = useRef<{ bookId: string; place: { seq: number; scroll: number } } | null>(null);
  const flushPlace = useCallback(() => {
    clearTimeout(save.current);
    if (unsaved.current) savePlace(unsaved.current.bookId, unsaved.current.place);
    unsaved.current = null;
  }, []);
  const refresh = useCallback(() => {
    const v = measure();
    if (!v) return;
    setView((cur) => (cur && cur.seq === v.seq && cur.page === v.page && Math.abs(cur.frac - v.frac) < 0.01 ? cur : v));
    const host = hostOf(root.current, pages), first = host && firstVisible(host, pages);
    // A scroll the browser made while the size changed is not where the reader was.
    if (host && first && (!resting.current || (resting.current.w === host.clientWidth && resting.current.h === host.clientHeight)))
      resting.current = { key: first.el.dataset.key!, w: host.clientWidth, h: host.clientHeight };
    clearTimeout(save.current);
    if (unsaved.current && unsaved.current.bookId !== bookId) flushPlace();
    if (bookId) unsaved.current = { bookId, place: { seq: v.seq, scroll: v.frac } };
    save.current = setTimeout(flushPlace, 250);
  }, [measure, bookId, flushPlace]);
  // A place still waiting for its pause is saved when the reader leaves (another book, the reader closing, the page being
  // hidden), not dropped.
  useEffect(() => {
    window.addEventListener("pagehide", flushPlace);
    return () => { window.removeEventListener("pagehide", flushPlace); flushPlace(); };
  }, [flushPlace]);

  // Fetch the neighbours the reader is nearing, and unload the far ones.
  const check = useCallback(async () => {
    const host = hostOf(root.current, pages);
    if (!host || busy.current || !range) return;
    busy.current = true;
    try {
      const step = pages ? stepOf(host) : 0;
      const nearEnd = pages ? host.scrollLeft + host.clientWidth + step >= host.scrollWidth - 4 : host.scrollHeight - host.scrollTop - host.clientHeight < NEAR;
      const nearStart = pages ? host.scrollLeft < step * 1.5 : host.scrollTop < NEAR;
      if (nearEnd && (await extend(1))) return;
      if (nearStart && (await extend(-1))) return;
      shrink();
    } finally { busy.current = false; }
  }, [pages, range, extend, shrink]);

  // After the window or the settings change: put the view where it was (or where a jump asked), then look for more.
  useLayoutEffect(() => {
    const host = hostOf(root.current, pages);
    if (!host || !chapters.length) return;
    const p = pending.current;
    const hr = host.getBoundingClientRect();
    const secOf = (seq: number) => host.querySelector<HTMLElement>(`[data-seq="${seq}"]`);
    if (p && secOf(p.seq)) {
      pending.current = null;
      anchor.current = null;
      const sec = secOf(p.seq)!;
      const ch = win.get(p.seq);
      let el: HTMLElement | null = null;
      if (p.chunkId) {
        const at = ch?.anchors?.find((a) => a.chunk_id === p.chunkId);
        el = at && ch?.paragraphs ? sec.querySelector(`[data-p="${at.paragraph}"]`) : sec.querySelector(`[data-chunk-id="${p.chunkId}"]`);
      } else if (p.story && (ch?.story_start ?? 0) > 0) el = sec.querySelector(`[data-p="${ch!.story_start}"]`);
      // A saved place inside the front matter moves to where the story starts (stored again as the view settles).
      const storyEl = ch && (ch.story_start ?? 0) > 0 ? sec.querySelector<HTMLElement>(`[data-p="${ch.story_start}"]`) : null;
      if (!el && storyEl && p.frac !== undefined && !p.chunkId) {
        const sr = sec.getBoundingClientRect(), er = storyEl.getBoundingClientRect();
        const at = pages ? (er.left - sr.left) / Math.max(1, sr.width) : (er.top - sr.top) / Math.max(1, sr.height);
        if (p.frac < at) { el = storyEl; p.story = true; }
      }
      const r = (el ?? sec).getBoundingClientRect();
      if (pages) {
        const step = stepOf(host);
        const left = r.left - hr.left + host.scrollLeft;
        const secLeft = sec.getBoundingClientRect().left - hr.left + host.scrollLeft;
        host.scrollLeft = el ? (p.story ? left : secLeft + Math.floor((left - secLeft) / step) * step)
          : secLeft + Math.floor(((p.frac ?? 0) * sec.getBoundingClientRect().width) / step) * step;
      } else {
        const top = r.top - hr.top + host.scrollTop;
        host.scrollTop = el ? Math.max(0, top - (p.chunkId ? hr.height * 0.35 : 24))
          : p.frac ? sec.getBoundingClientRect().top - hr.top + host.scrollTop + p.frac * sec.getBoundingClientRect().height - 24 : Math.max(0, top - 0);
      }
      if (el && p.chunkId) {
        const target = el;
        target.classList.add("flash");
        window.setTimeout(() => target.classList.remove("flash"), FLASH_MS);
      }
    } else if (anchor.current) {
      const a = anchor.current;
      anchor.current = null;
      const el = host.querySelector<HTMLElement>(`[data-key="${a.key}"]`);
      if (el) {
        const r = el.getBoundingClientRect();
        if (pages) host.scrollLeft += (r.left - hr.left) - a.pos; else host.scrollTop += (r.top - hr.top) - a.pos;
      }
    }
    // Two-page spread: a chapter that would begin in the right-hand column gets a blank one before it.
    if (pages && cols === 2) {
      const gap = parseFloat(getComputedStyle(host.firstElementChild ?? host).columnGap) || 0;
      const colStep = (host.clientWidth + gap) / 2;
      const content = host.firstElementChild as HTMLElement | null;
      const secs = Array.from(host.querySelectorAll<HTMLElement>("[data-seq]"));
      if (content) {
        const base = content.getBoundingClientRect().left;
        const bad = secs.slice(1).find((s) => Math.round((s.getBoundingClientRect().left - base) / colStep) % 2 === 1 && !spacers.includes(Number(s.dataset.seq)));
        if (bad) { setSpacers((cur) => [...cur, Number(bad.dataset.seq)]); return; }
      }
    }
    // The view always starts on a whole page (a spread: on an even column): never a fraction of one, however the
    // columns moved (a resize, a blank column added above, a font arriving).
    if (pages) { const step = stepOf(host); host.scrollLeft = Math.floor((host.scrollLeft + 2) / step) * step; }
    refresh();
    void check();
  }, [range, nonce, text.size, text.family, text.width, text.mode, text.spread, cols, spacers]);  // eslint-disable-line react-hooks/exhaustive-deps

  // Pages: one column or two, by the room there is.
  useEffect(() => {
    if (!pages || !root.current || typeof ResizeObserver === "undefined") return;
    const host = root.current?.querySelector<HTMLElement>(".pages-wrap");
    if (!host) return;
    const clip = host.querySelector<HTMLElement>(".pages-clip");
    let size = "";
    const ro = new ResizeObserver(() => {
      const fits = fitsSpread(host.clientWidth, text.width, text.size);
      setCanSpread(fits);
      setCols(text.spread && fits ? 2 : 1);
      // Whatever changed the room (a window, the phone turned, the chat sheet), the paragraph the reader was at is put
      // back on the page that now holds it.
      const now = `${clip?.clientWidth}x${clip?.clientHeight}`;
      if (now !== size && size !== "" && resting.current) { anchor.current = { key: resting.current.key, pos: 0 }; setNonce((n) => n + 1); }
      size = now;
    });
    ro.observe(host);
    // Text set in a font that arrives late flows differently: lay it out again from the same paragraph.
    void document.fonts?.ready.then(() => { if (resting.current) { anchor.current = { key: resting.current.key, pos: 0 }; setNonce((n) => n + 1); } });
    return () => ro.disconnect();
  }, [pages, range, text.width, text.size, text.spread]);

  // Pages read on in this book: a turn, or in Scroll each screenful further down.
  const [turned, setTurned] = useState({ book: "", n: 0 });
  const pageRef = useRef(onPage);
  pageRef.current = onPage;
  const bookRef = useRef(bookId);
  bookRef.current = bookId;
  const readOn = useCallback(() => {
    const book = bookRef.current ?? "";
    setTurned((t) => ({ book, n: t.book === book ? t.n + 1 : 1 }));
    pageRef.current?.();
  }, []);
  const furthest = useRef(0);
  const turn = useCallback((dir: 1 | -1) => {
    const clip = hostOf(root.current, true);
    if (!clip) return;
    const max = clip.scrollWidth - clip.clientWidth;
    clip.scrollLeft = Math.max(0, Math.min(max, clip.scrollLeft + dir * stepOf(clip)));
    setPick(null);
    onChrome?.(true);
    refresh();
    void check();
    if (dir > 0) readOn();
  }, [refresh, check, onChrome, readOn]);

  useEffect(() => {
    if (!pages) return;
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.ctrlKey || e.metaKey || e.altKey || (t && (/^(INPUT|TEXTAREA|SELECT|BUTTON|A)$/.test(t.tagName) || t.isContentEditable))) return;
      const fwd = e.key === "ArrowRight" || e.key === "PageDown" || (e.key === " " && !e.shiftKey);
      const back = e.key === "ArrowLeft" || e.key === "PageUp" || (e.key === " " && e.shiftKey);
      if (fwd || back) { e.preventDefault(); turn(fwd ? 1 : -1); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [pages, turn]);

  // The wheel or a trackpad turns the page: one flick, one page (the momentum that follows is ignored).
  useEffect(() => {
    if (!pages || !range) return;
    const el = root.current?.querySelector<HTMLElement>(".pages-wrap");
    if (!el) return;
    let lock = 0;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const d = Math.abs(e.deltaY) >= Math.abs(e.deltaX) ? e.deltaY : e.deltaX;
      if (Math.abs(d) < 4) return;
      const now = Date.now();
      if (now < lock) { lock = Math.max(lock, now + WHEEL_QUIET_MS); return; }
      lock = now + WHEEL_LOCK_MS;
      turn(d > 0 ? 1 : -1);
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [pages, range !== null, turn]);  // eslint-disable-line react-hooks/exhaustive-deps

  const raf = useRef(0);
  const onScroll = () => {
    cancelAnimationFrame(raf.current);
    raf.current = requestAnimationFrame(() => {
      const host = hostOf(root.current, pages);
      if (host && !pages) {
        const d = host.scrollTop - lastTop.current;
        if (d < -HIDE_AFTER) { onChrome?.(false); lastTop.current = host.scrollTop; }
        else if (d > HIDE_AFTER) { onChrome?.(true); lastTop.current = host.scrollTop; }
        // A jump (or a chapter loaded above) starts the count again.
        const ahead = host.scrollTop - furthest.current;
        if (Math.abs(ahead) > host.clientHeight * 2 || d < -HIDE_AFTER) furthest.current = host.scrollTop;
        else if (ahead >= Math.max(1, host.clientHeight * 0.8)) { furthest.current = host.scrollTop; readOn(); }
      }
      setPick((p) => (p && pickSource.current === "click" ? null : p));
      refresh();
      void check();
    });
  };
  useEffect(() => () => cancelAnimationFrame(raf.current), []);

  // A touch screen turns pages by swipe (the page follows the finger) and by tapping the left or right third; a tap in the
  // middle shows or hides the bars. The animation is a setting, on by default for touch.
  usePageTurn(root, pages && !!range && readable.length > 0, {
    turn, animate: text.turnAnim ?? coarsePointer(),
    can: (dir) => { const c = hostOf(root.current, true); return !!c && (dir > 0 ? c.scrollLeft + 2 < c.scrollWidth - c.clientWidth : c.scrollLeft > 2); },
    step: stepOf,
    onMiddle: () => { if (pick) dismiss(); else onChrome?.(!chromeHidden); },
  });

  // A selection, or a click on a sentence, picks a passage.
  const pickOf = useCallback((first: { left: number; top: number; right: number }, last: { bottom: number }, quote: string, from: Element | null): Pick => {
    const sec = from?.closest<HTMLElement>("[data-seq]");
    return { quote, first, last, chunkId: from?.closest("[data-chunk-id]")?.getAttribute("data-chunk-id") ?? undefined,
      seq: sec ? Number(sec.dataset.seq) : undefined, number: sec?.dataset.number ? Number(sec.dataset.number) : null };
  }, []);
  useEffect(() => {
    const read = () => {
      const s = document.getSelection();
      const host = root.current?.querySelector(".reader-content");
      if (!host || !s || s.rangeCount === 0 || s.isCollapsed || !host.contains(s.getRangeAt(0).commonAncestorContainer)) {
        if (pickSource.current === "selection") setPick(null);
        return;
      }
      const range = s.getRangeAt(0);
      const quote = s.toString().replace(/\s+/g, " ").trim().slice(0, 1500);
      if (!quote) { setPick(null); return; }
      host.querySelectorAll(".sent-on").forEach((x) => x.classList.remove("sent-on"));
      const rects = Array.from(range.getClientRects?.() ?? []);
      const a = rects[0] ?? range.getBoundingClientRect?.() ?? { left: 0, top: 0, right: 0, bottom: 0 };
      const z = rects[rects.length - 1] ?? a;
      const start = range.startContainer instanceof Element ? range.startContainer : range.startContainer.parentElement;
      pickSource.current = "selection";
      setPick(pickOf(a, z, quote, start));
    };
    document.addEventListener("selectionchange", read);
    return () => document.removeEventListener("selectionchange", read);
  }, [pickOf]);
  const onContentClick = (e: React.MouseEvent) => {
    const s = document.getSelection();
    if (s && !s.isCollapsed) return;
    const host = e.currentTarget as HTMLElement;
    host.querySelectorAll(".sent-on").forEach((x) => x.classList.remove("sent-on"));
    const sent = (e.target as HTMLElement).closest?.(".sent");
    if (!sent) { setPick(null); return; }
    sent.classList.add("sent-on");
    const rects = Array.from(sent.getClientRects());
    const a = rects[0] ?? { left: 0, top: 0, right: 0, bottom: 0 };
    pickSource.current = "click";
    setPick(pickOf(a, rects[rects.length - 1] ?? a, (sent.textContent ?? "").trim(), sent));
  };
  const dismiss = useCallback(() => { setPick(null); root.current?.querySelectorAll(".sent-on").forEach((x) => x.classList.remove("sent-on")); }, []);
  useEffect(() => {
    if (!pick) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") dismiss(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [pick, dismiss]);

  const change = (patch: Partial<TextSettings>) => {
    const keep = view;
    setText((t) => { const next = { ...t, ...patch }; saveText(next); return next; });
    if (keep) pending.current = { seq: keep.seq, frac: keep.frac };
  };
  const selection = (p: Pick): ReadSelection => ({ quote: p.quote, bookId: bookId ?? "", chapter: p.number ?? undefined, chunkId: p.chunkId,
    bookTitle: readable.find((b) => b.id === bookId)?.title });

  // Page numbers are estimated from the book's character counts and what a page holds at this text size and screen;
  // fixed for a given size and screen; Pages measures how full its pages are and Scroll reuses that.
  const [charsPerPage, setCharsPerPage] = useState(1500);
  const calibrated = useRef<{ key: string; value: number } | null>(null);
  const pageKey = useRef("");
  const ideal = useRef(1500);
  useEffect(() => {
    const host = hostOf(root.current, pages);
    if (!host || !range) return;
    const gap = pages ? parseFloat(getComputedStyle(host.firstElementChild ?? host).columnGap) || 0 : 0;
    const w = pages ? (host.clientWidth - gap * (cols - 1)) / cols : (host.querySelector<HTMLElement>(".reader-content")?.clientWidth ?? host.clientWidth);
    pageKey.current = [text.mode, text.size, text.family, text.width, cols, Math.round(w), host.clientHeight].join("|");
    ideal.current = estimateCharsPerPage(w, host.clientHeight, text.size);
    setCharsPerPage(calibrated.current?.key === pageKey.current ? calibrated.current.value : Math.round(ideal.current * loadFill()));
  }, [pages, range !== null, text.size, text.family, text.width, cols, nonce]);  // eslint-disable-line react-hooks/exhaustive-deps
  const entry = order?.find((e) => e.seq === view?.seq);
  useEffect(() => {
    if (!pages || !view?.pages || view.pages < 3 || !entry?.chars || calibrated.current?.key === pageKey.current) return;
    // A chapter whose pages came out far from the estimate (a short one, a page of verse) says little about the rest.
    const measured = entry.chars / view.pages;
    if (entry.chars < 5000 || measured < ideal.current / 4 || measured > ideal.current * 1.2) return;
    saveFill(measured / ideal.current);  // Scroll counts pages the same way
    calibrated.current = { key: pageKey.current, value: Math.round(measured) };
    setCharsPerPage(calibrated.current.value);
  }, [pages, view?.seq, view?.pages]);  // eslint-disable-line react-hooks/exhaustive-deps
  const sync = useKosync(bookId, view ? { seq: view.seq, frac: view.frac } : null);
  // With nothing remembered here, the place on the sync server is simply where the book opens.
  useEffect(() => {
    if (sync.remote?.auto && order) { go({ seq: sync.remote.place.seq, frac: sync.remote.place.frac }); sync.accept(); }
  }, [sync.remote, order]);  // eslint-disable-line react-hooks/exhaustive-deps
  const here = view && entry ? { book_id: bookId ?? "", seq: entry.seq, number: entry.number } : null;
  const groups = useMemo(() => ({ front: (order ?? []).filter((e) => e.kind === "front"), story: (order ?? []).filter((e) => e.kind === "story"),
    back: (order ?? []).filter((e) => e.kind === "back") }), [order]);

  if (!readable.length) return (
    <section className="pane reader" aria-label={READER.region}>
      {status && !status.books.length
        ? <EmptyShelf className="reader-shelf" sample={status.sample} onSampleAdded={() => onShelfChange?.()} />
        : <p className="empty reader-empty">{READER.noBooks}</p>}
    </section>
  );
  const shown: LibraryBook | undefined = status?.books.find((b) => b.id === bookId);
  const jump = (seq: number) => { go({ seq }); setShowContents(window.innerWidth > 900); };
  const entryButton = (e: Entry) => (
    <li key={e.seq}><button type="button" className={e.seq === view?.seq ? "on" : undefined} aria-current={e.seq === view?.seq ? "true" : undefined}
      onClick={() => jump(e.seq)}>{e.number ? READER.chapterItem(e.number, e.heading) : e.heading ?? READER.frontMatter}</button></li>
  );
  const where = order && view ? bookPage(order, view.seq, view.frac, charsPerPage) : null;
  const statusText = where ? READER.statusPage(where.page, where.pages) : "";
  const content = (
    <div className={`reader-content reader-text ${text.family} ${text.width}${pages ? " paged" : ""}`} style={{ fontSize: text.size, ["--cols" as string]: pages ? cols : 1 }}
      onClick={onContentClick}>
      {chapters.map((c) => <ChapterSection key={c.seq} chapter={c} pad={cols === 2 && pages && spacers.includes(c.seq)} />)}
    </div>
  );
  // The reader's controls live in the app bar, in the slot it gives (one bar, not two).
  const controls = (
    <>
      <button className="tbtn" type="button" aria-expanded={showContents} aria-controls={`${uid}-toc`} aria-label={READER.contents} onClick={() => setShowContents((o) => !o)}><span className="lbl">{READER.contents}</span><span className="ico" aria-hidden="true"><Icon name="contents" size={20} /></span></button>
      {readable.length > 1 && (
        <select aria-label={READER.bookLabel} value={bookId ?? ""} onChange={(e) => { pending.current = null; setBookId(e.target.value); }}>
          {readable.map((b) => <option key={b.id} value={b.id}>{b.title}</option>)}
        </select>
      )}
      <span className="reader-title">{readable.length > 1 ? "" : readable.find((b) => b.id === bookId)?.title}</span>
      <div className="aa-wrap">
        <button className="tbtn" type="button" aria-haspopup="dialog" aria-expanded={showText} aria-label={READER.textSettingsLabel} onClick={() => setShowText((o) => !o)}>{READER.textSettings}</button>
        {showText && <TextSettingsPanel text={text} canSpread={canSpread} onChange={change} onClose={() => setShowText(false)} />}
      </div>
    </>
  );
  return (
    <section className={`pane reader${pages ? " paged" : ""}`} aria-label={READER.region} ref={root} onClick={(e) => { if (!coarsePointer() && e.currentTarget.contains(e.target as Node)) onChrome?.(true); }}>
      {barSlot && createPortal(controls, barSlot)}
      <div className="reader-body">
        {showContents && (
          <nav id={`${uid}-toc`} className="reader-toc" aria-label={READER.contents}>
            {groups.front.length > 0 && <><h3>{READER.frontMatter}</h3><ol>{groups.front.map(entryButton)}</ol></>}
            <ol>{groups.story.map(entryButton)}</ol>
            {groups.back.length > 0 && <><h3>{READER.backMatter}</h3><ol>{groups.back.map(entryButton)}</ol></>}
          </nav>
        )}
        <div className="reader-stage">
          {!range && !failed && <p className="note reader-note" role="status">{READER.loading}</p>}
          {failed && (
            <p className="note reader-note" role="alert">{READER.failed}{" "}
              <button className="tbtn" type="button" onClick={() => view ? go({ seq: view.seq }) : order?.[0] && void open(order[0].seq)}>{READER.retry}</button></p>
          )}
          {range && (pages ? (
            <div className="pages-wrap" style={{ fontSize: text.size, ["--cols" as string]: cols, ["--colw" as string]: `${COLUMN_EM[text.width][cols - 1]}em` }}>
              <div className="pages-clip" onScroll={onScroll} tabIndex={0} aria-label={READER.region}>{content}</div>
              <button className="page-zone left" type="button" tabIndex={-1} aria-label={READER.prevPage} onClick={() => turn(-1)} />
              <button className="page-zone right" type="button" tabIndex={-1} aria-label={READER.nextPage} onClick={() => turn(1)} />
            </div>
          ) : (
            <div className="reader-scroll" onScroll={onScroll} tabIndex={0} aria-label={READER.region}>{content}</div>
          ))}
          {sync.remote && !sync.remote.auto && where && (
            <div className="position-prompt" role="status">
              <span>{READER.syncPrompt(pageAtFraction(where.pages, sync.remote.place.percentage), sync.remote.place.device)}</span>
              <button className="tbtn primary" type="button" onClick={() => { go({ seq: sync.remote!.place.seq, frac: sync.remote!.place.frac }); sync.accept(); }}>{READER.syncContinue}</button>
              <button className="tbtn" type="button" onClick={sync.keep}>{READER.positionKeep}</button>
            </div>
          )}
          {here && here.number ? <PositionPrompt chapter={here} worlds={worlds} onMoved={onPositionChange} /> : null}
          <NoteSlot>{note ?? (shown && <ReaderOffer key={shown.id} book={shown} page={turned.book === shown.id ? turned.n : 0} />)}</NoteSlot>
          <div className="reader-foot" aria-hidden="true"><span className="reader-status" title={READER.statusPageHint}>{statusText}</span></div>
        </div>
      </div>
      <SelectionPopover pick={pick} setUp={shown && isUnstarted(shown) ? { id: shown.id, title: shown.title } : undefined} onAsk={(p) => onAsk(selection(p))} onWhat={(p) => onWhat(selection(p))} onDismiss={dismiss} />
    </section>
  );
}

/** One paragraph, its sentences each a target for a click. */
const Para = memo(function Para({ k, text, p, chunkId, brk, first }: { k: string; text: string; p: number; chunkId?: string; brk: boolean; first?: boolean }) {
  const sentences = useMemo(() => splitSentences(text), [text]);
  return (
    <div className={first ? "rblock story-first" : "rblock"} data-key={k} data-p={p} data-chunk-id={chunkId}>
      {brk && <hr className="scene-break" aria-label={READER.sceneBreak} />}
      <p>{sentences.map((s, i) => <span key={i} className="sent">{s}</span>)}</p>
    </div>
  );
});

const LABEL = /^(?:chapter|part|book|volume|letter|section)\s+[\divxlc]+\.?$/i;
/** The heading of a chapter that starts mid-section, from the short lines at its story start: a line that is only
 *  "Chapter N" takes the title line below it (which then leaves the body); a title line stands on its own. */
export function headingAt(paras: { text: string }[], k: number, fallback: string | null): { title: string | null; skip: number } {
  const here = paras[k].text.trim();
  if (!LABEL.test(here)) return { title: here, skip: 0 };
  const next = paras[k + 1]?.text.trim();
  return next && next.length < 80 ? { title: next, skip: 1 } : { title: fallback, skip: 0 };
}

/** A chapter with its heading, as it sits in the continuous text. */
const ChapterSection = memo(function ChapterSection({ chapter: c, pad = false }: { chapter: ChapterText; pad?: boolean }) {
  const paras = useMemo(() => c.paragraphs
    ? c.paragraphs.map((p, i) => ({ text: p.text, brk: p.scene_break, chunk: chunkOfParagraph(c, i) }))
    : c.blocks.map((b) => ({ text: b.text, brk: b.scene_break, chunk: b.chunk_id })), [c]);
  // A chapter that opens with a copyright page: the front matter first, then the chapter (its label and title, the
  // short line the story starts with) where the story begins.
  const k = c.paragraphs && (c.story_start ?? 0) > 0 ? c.story_start! : 0;
  const { title, skip } = k > 0 ? headingAt(paras, k, c.heading) : { title: c.heading, skip: 0 };
  const head = (
    <div className={k > 0 ? "chapter-head story-first" : "chapter-head"} {...(k > 0 ? { "data-p": k, "data-key": `${c.seq}:${k}` } : {})}>
      {c.number ? <span className="eyebrow">{READER.chapterEyebrow(c.number)}</span> : null}
      {title && <h2>{title}</h2>}
      <span className="orn" aria-hidden="true">{"\u2766"}</span>
    </div>
  );
  const row = (p: { text: string; brk: boolean; chunk?: string }, i: number) =>
    <Para key={i} k={`${c.seq}:${i}`} p={i} text={p.text} chunkId={p.chunk} brk={p.brk} />;
  return (
    <>
      {pad && <div className="col-spacer" aria-hidden="true" />}
      <section className="chapter" data-seq={c.seq} data-number={c.number ?? undefined} aria-label={READER.chapterTitle(c.number, c.heading)}>
        {k > 0 ? (<>
          <div className="chapter-head front"><span className="eyebrow">{READER.frontMatterEyebrow}</span></div>
          {paras.slice(0, k).map(row)}
          {head}
          {paras.slice(k + 1 + skip).map((p, i) => row(p, k + 1 + skip + i))}
        </>) : (<>
          {head}
          {paras.map(row)}
        </>)}
      </section>
    </>
  );
});

/** The passage a paragraph belongs to: the last one that starts at or before it (what a selection there is about). */
function chunkOfParagraph(c: ChapterText, i: number): string | undefined {
  let found: string | undefined;
  for (const a of c.anchors ?? []) { if (a.paragraph <= i) found = a.chunk_id; else break; }
  return found ?? c.anchors?.[0]?.chunk_id;
}

function TextSettingsPanel({ text, canSpread, onChange, onClose }: { text: TextSettings; canSpread: boolean; onChange: (p: Partial<TextSettings>) => void; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const touch = useTouchLayout();   // on a desktop pages turn at once: there is no animation to choose
  useEffect(() => { ref.current?.querySelector<HTMLElement>("input,button")?.focus(); }, []);
  const families: FontFamily[] = ["serif", "sans"];
  const widths: Width[] = ["narrow", "medium", "wide"];
  const modes: ReadMode[] = ["scroll", "pages"];
  return (
    <div className="aa-panel" role="dialog" aria-label={READER.textSettingsLabel} ref={ref} onKeyDown={(e) => { if (e.key === "Escape") onClose(); }}>
      <fieldset><legend>{READER.readingMode}</legend>
        {modes.map((m) => <label key={m}><input type="radio" name="reader-mode" checked={text.mode === m} onChange={() => onChange({ mode: m })} />{READER[m]}</label>)}
      </fieldset>
      {text.mode === "pages" && <p className="aa-hint">{READER.pagesHint}</p>}
      {text.mode === "pages" && touch && <label className="aa-check"><input type="checkbox" checked={text.turnAnim ?? coarsePointer()} onChange={(e) => onChange({ turnAnim: e.target.checked })} />{READER.turnAnim}</label>}
      {text.mode === "pages" && canSpread && <label className="aa-check"><input type="checkbox" checked={text.spread} onChange={(e) => onChange({ spread: e.target.checked })} />{READER.spread}</label>}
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

/** "You're reading chapter N, move your spoiler limit here?" when the chapter in view is past the saved reading position. */
function PositionPrompt({ chapter, worlds, onMoved }: { chapter: { book_id: string; seq: number; number: number | null }; worlds: World[]; onMoved?: () => void }) {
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
  }, [world?.id, chapter.book_id, chapter.seq, chapter.number]);  // eslint-disable-line react-hooks/exhaustive-deps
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

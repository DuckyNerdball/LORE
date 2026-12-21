// The Library's data and what can be done to it: the books and worlds with their reading progress, polling while any
// book is being processed, and the actions (Continue, process, move, delete, add the sample, manage worlds), on one
// book or several. One hook for the whole page; nothing else fetches or polls the library.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, isError } from "./api";
import { publishBookStatus } from "./bookStatus";
import { buildEntries, type LibraryEntry } from "./libraryModel";
import { LIBRARY, WORLDS } from "./messages";
import { loadPlace } from "./readerStore";
import type { LibraryBook, LibraryStatus, ReadingPositionData, World } from "./types";

export const POLL_MS = 3000;
export const TICK_MS = 30000;
const START_CYCLES = 10; // polls forced after a start, in case the first GET predates the worker

/** Where a move goes: an existing world's id, or a new world's name. */
export type MoveTarget = { world: number } | { newWorld: string };
/** What happened to a set of books: the ones done, and the ones refused with the server's reason. */
export interface BulkResult { ok: string[]; failed: { id: string; message: string }[] }

type Started = Record<string, { left: number; seen: boolean }>;
const without = <T,>(r: Record<string, T>, id: string) => { const { [id]: _drop, ...rest } = r; return rest; };

/** `focusBook`: a book just added; it is watched until its processing shows (a queued book may take a moment to appear).
 *  `onChange`: called once a world was renamed or deleted, a book was added, moved or deleted, and when a move or
 *  processing has run its course, so the rest of the app can refetch its worlds and the graph. */
export function useLibrary({ onChange, focusBook = null }: { onChange?: () => void; focusBook?: string | null } = {}) {
  const [data, setData] = useState<LibraryStatus | null>(null);
  const [worlds, setWorlds] = useState<World[]>([]);
  const [positions, setPositions] = useState<ReadingPositionData[]>([]);
  const [failed, setFailed] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const [busy, setBusy] = useState<Set<string>>(new Set());
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [started, setStarted] = useState<Started>({});
  // Books waiting to be processed one after another (the server runs one at a time when it is local).
  const [queue, setQueue] = useState<string[]>([]);
  const [addingSample, setAddingSample] = useState(false);
  const [sampleError, setSampleError] = useState<string | null>(null);
  const dirty = useRef(false); // something changed the graph: tell the app when it is over
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const notify = useRef(onChange);
  notify.current = onChange;

  const loadBooks = useCallback(async () => {
    const r = await api.books();
    if (!alive.current) return;
    if (isError(r)) setFailed(true); else { setFailed(false); setData(r); publishBookStatus(r); }
  }, []);
  const loadWorlds = useCallback(async () => {
    const w = await api.worlds();
    if (!alive.current || isError(w) || !Array.isArray(w)) return;
    setWorlds(w);
    const lists = await Promise.all(w.map((x) => api.readingPosition(String(x.id))));
    if (alive.current) setPositions(lists.filter((l): l is ReadingPositionData => !isError(l)));
  }, []);
  /** Books, worlds and reading progress again (after an action; a poll refetches only the books). */
  const load = useCallback(async () => { await Promise.all([loadBooks(), loadWorlds()]); }, [loadBooks, loadWorlds]);
  useEffect(() => { void load(); }, [load]);

  const watch = useCallback((id: string) => setStarted((cur) => ({ ...cur, [id]: { left: START_CYCLES, seen: false } })), []);
  useEffect(() => { if (focusBook) { watch(focusBook); dirty.current = true; } }, [focusBook, watch]);
  // Re-check the clock so a paused book's Continue enables itself when its time passes.
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), TICK_MS);
    return () => clearInterval(t);
  }, []);
  // A started book is watched until it has run and stopped, or ~10 polls pass without it showing.
  useEffect(() => {
    if (!data) return;
    setStarted((cur) => {
      let changed = false;
      const next: Started = {};
      for (const [id, st] of Object.entries(cur)) {
        const state = data.books.find((b) => b.id === id)?.job?.state;
        if (state === "running") { next[id] = st.seen ? st : { ...st, seen: true }; changed = changed || !st.seen; }
        else if (st.seen) changed = true; // ran, and has now stopped
        else next[id] = st;
      }
      return changed ? next : cur;
    });
  }, [data]);
  const anyRunning = !!data?.books.some((b) => b.job?.state === "running") || Object.keys(started).length > 0;
  const flush = useCallback(() => { if (dirty.current) { dirty.current = false; notify.current?.(); } }, []);
  useEffect(() => { if (!anyRunning) flush(); }, [anyRunning, flush]);
  useEffect(() => () => flush(), [flush]);
  useEffect(() => {
    if (!anyRunning) return;
    const t = setInterval(() => {
      setStarted((cur) => {
        const next: Started = {};
        for (const [id, st] of Object.entries(cur)) if (st.left > 1) next[id] = { ...st, left: st.left - 1 };
        return next;
      });
      void loadBooks();
    }, POLL_MS);
    return () => clearInterval(t);
  }, [anyRunning, loadBooks]);

  const mark = (id: string, on: boolean) => setBusy((s) => { const n = new Set(s); if (on) n.add(id); else n.delete(id); return n; });
  const fail = (id: string, message: string) => setErrors((e) => ({ ...e, [id]: message }));
  const clearError = (id: string) => setErrors((e) => without(e, id));

  /** Start (or Continue, or Retry) one book's processing. Resolves false when the server refused (the reason is on the book). */
  const go = useCallback(async (id: string): Promise<boolean> => {
    mark(id, true); clearError(id);
    const r = await api.continueBook(id);
    if (!alive.current) return false;
    if (isError(r)) fail(id, r.error.message || LIBRARY.startFailed); else watch(id);
    mark(id, false);
    await loadBooks();
    return !isError(r);
  }, [loadBooks, watch]);

  // The queue: the next book starts once nothing is running.
  const starting = useRef(false);
  useEffect(() => {
    if (anyRunning || starting.current || !queue.length || !data) return;
    const [id, ...rest] = queue;
    starting.current = true;
    setQueue(rest);
    void go(id).finally(() => { starting.current = false; });
  }, [anyRunning, queue, data, go]);
  /** Process several books, one after another. */
  const process = useCallback((ids: string[]) => setQueue((q) => [...q, ...ids.filter((id) => !q.includes(id))]), []);

  /** Move books to a world (a new one is made by the first move; the rest follow it). */
  const move = useCallback(async (ids: string[], target: MoveTarget): Promise<BulkResult> => {
    const result: BulkResult = { ok: [], failed: [] };
    let world: string | number = "world" in target ? target.world : target.newWorld;
    let create = "newWorld" in target;
    for (const id of ids) {
      mark(id, true); clearError(id);
      const r = await api.moveBook(id, world, create);
      if (!alive.current) return result;
      if (isError(r)) result.failed.push({ id, message: r.error.message || WORLDS.moveFailed });
      else if (!r.started) result.failed.push({ id, message: WORLDS.moveSame });
      else { result.ok.push(id); dirty.current = true; watch(id); world = r.world.id; create = false; }
      mark(id, false);
    }
    for (const f of result.failed) fail(f.id, f.message);
    await load();
    return result;
  }, [load, watch]);

  /** Delete books; the app's list, graph and progress refetch. Refused ones keep their reason on the book. */
  const remove = useCallback(async (ids: string[]): Promise<BulkResult> => {
    const result: BulkResult = { ok: [], failed: [] };
    for (const id of ids) {
      mark(id, true); clearError(id);
      const r = await api.deleteBook(id);
      if (!alive.current) return result;
      if (isError(r)) result.failed.push({ id, message: r.error.message || LIBRARY.deleteBookFailed }); else result.ok.push(id);
      mark(id, false);
    }
    for (const f of result.failed) fail(f.id, f.message);
    await load();
    if (result.ok.length) notify.current?.();
    return result;
  }, [load]);

  /** The sample book: copied in whole on the server (already processed), so everything refetches at once. */
  const addSample = useCallback(async () => {
    setAddingSample(true); setSampleError(null);
    const r = await api.addSample();
    if (!alive.current) return;
    setAddingSample(false);
    if (isError(r)) setSampleError(r.error.message || LIBRARY.sampleFailed);
    await load();
    if (!isError(r)) notify.current?.();
  }, [load]);

  /** A world change (create, rename, delete). Resolves the server's reason when refused, else null. */
  const changeWorld = useCallback(async (call: () => Promise<unknown>): Promise<string | null> => {
    const r = await call();
    if (!alive.current) return null;
    if (isError(r)) return r.error.message || WORLDS.changeFailed;
    await load();
    notify.current?.();
    return null;
  }, [load]);
  const worldActions = useMemo(() => ({
    create: (name: string) => changeWorld(() => api.createWorld(name)),
    rename: (id: number, name: string) => changeWorld(() => api.renameWorld(id, name)),
    remove: (id: number) => changeWorld(() => api.deleteWorld(id)),
  }), [changeWorld]);

  const active = useMemo(() => new Set([...Object.keys(started), ...queue]), [started, queue]);
  const entries: LibraryEntry[] = useMemo(
    () => buildEntries(data?.books ?? [], worlds, positions, (id) => loadPlace(id)?.at ?? null, active),
    [data, worlds, positions, active]);
  const books: LibraryBook[] = data?.books ?? [];
  return { data, books, entries, worlds, failed, now, busy, errors, queued: new Set(queue), active, go, process, move, remove,
    addSample, addingSample, sampleError, world: worldActions, reload: load };
}

export type Library = ReturnType<typeof useLibrary>;

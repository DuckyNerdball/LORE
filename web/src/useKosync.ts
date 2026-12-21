import { useCallback, useEffect, useRef, useState } from "react";
import { api, isError } from "./api";
import { loadPlace, saveSynced } from "./readerStore";

export interface Place { seq: number; frac: number }
export interface SyncedFrom extends Place { percentage: number; device: string | null }

const PUSH_AFTER_MS = 4000;  // the reader has been still this long: send the place
const SAME_FRAC = 0.05;      // places closer than this (within a chapter) count as the same

const same = (a: Place, b: Place) => a.seq === b.seq && Math.abs(a.frac - b.frac) < SAME_FRAC;

/**
 * KOReader sync for the book being read (lore.kosync): its place on the sync server is pulled when the book opens,
 * and the reader's own place is pushed (debounced) as it moves. Without sync, or a link for this book, it does nothing.
 * `remote` is a place newer than the one remembered here (or the first one, with nothing remembered); `auto` says
 * there was nothing to ask about: just go there.
 */
export function useKosync(bookId: string | null, here: Place | null) {
  const [remote, setRemote] = useState<{ place: SyncedFrom; auto: boolean } | null>(null);
  const linked = useRef(false);
  const sent = useRef<Place | null>(null);
  const hold = useRef(false);   // while the reader has not answered "Continue from...", their own place is not sent
  const latest = useRef<{ bookId: string; here: Place } | null>(null);   // the place that is waiting to be sent
  const asked = useRef<{ bookId: string; at: number | null } | null>(null);   // the server timestamp of the place on offer

  useEffect(() => {
    linked.current = false; sent.current = null; hold.current = false;
    setRemote(null);
    if (!bookId) return;
    let live = true;
    const local = loadPlace(bookId);
    void api.syncedPlace(bookId).then((r) => {
      if (!live || isError(r) || !r.linked) return;
      linked.current = true;
      const place: SyncedFrom = { seq: r.seq, frac: r.frac, percentage: r.percentage, device: r.device };
      // Compared with the sync server's own clock (its timestamp for the place it last had from this browser), never this
      // browser's; and only a place that differs meaningfully from the reader's own is offered.
      const seen = r.timestamp !== null && local?.synced !== undefined && r.timestamp <= local.synced;
      if (seen || (local && same({ seq: local.seq, frac: local.scroll }, place))) {
        sent.current = place;
        if (r.timestamp !== null) saveSynced(bookId, r.timestamp);
        return;
      }
      asked.current = { bookId, at: r.timestamp };
      hold.current = true;
      setRemote({ place, auto: !local });
    });
    return () => { live = false; };
  }, [bookId]);

  const done = useCallback((place: Place | null) => {
    hold.current = false;
    if (place) sent.current = place;
    // Either answer settles this server place: it is not offered again until the server has a newer one.
    if (asked.current && asked.current.at !== null) saveSynced(asked.current.bookId, asked.current.at);
    asked.current = null;
    setRemote(null);
  }, []);

  const push = useCallback((bookId: string, here: Place, keepalive = false) => {
    sent.current = here;
    void api.pushPlace(bookId, here.seq, here.frac, keepalive).then((r) => {
      if (!isError(r) && r.timestamp !== undefined) saveSynced(bookId, r.timestamp);
    });
  }, []);

  useEffect(() => {
    if (!bookId || !here || !linked.current || hold.current || (sent.current && same(sent.current, here))) return;
    latest.current = { bookId, here };
    const t = setTimeout(() => { latest.current = null; push(bookId, here); }, PUSH_AFTER_MS);
    return () => clearTimeout(t);
  }, [bookId, here?.seq, here?.frac]);  // eslint-disable-line react-hooks/exhaustive-deps

  // A place still waiting for the reader to be still is sent when they leave (the book changes, the reader closes, the
  // page is hidden), not dropped.
  useEffect(() => {
    const flush = (keepalive: boolean) => {
      const w = latest.current;
      if (w && !hold.current) push(w.bookId, w.here, keepalive);
      latest.current = null;
    };
    const hide = () => flush(true);
    window.addEventListener("pagehide", hide);
    return () => { window.removeEventListener("pagehide", hide); flush(false); };
  }, [bookId, push]);

  return { remote, accept: () => done(remote?.place ?? null), keep: () => done(null) };
}

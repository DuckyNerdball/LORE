import { useCallback, useEffect, useRef, useState } from "react";
import { api, isError } from "./api";
import { loadPlace } from "./readerStore";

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
      const newer = !local || (r.timestamp ?? 0) > (local.at ?? 0);
      if (!newer || (local && same({ seq: local.seq, frac: local.scroll }, place))) { sent.current = place; return; }
      hold.current = true;
      setRemote({ place, auto: !local });
    });
    return () => { live = false; };
  }, [bookId]);

  const done = useCallback((place: Place | null) => {
    hold.current = false;
    if (place) sent.current = place;
    setRemote(null);
  }, []);

  useEffect(() => {
    if (!bookId || !here || !linked.current || hold.current || (sent.current && same(sent.current, here))) return;
    const t = setTimeout(() => {
      sent.current = here;
      void api.pushPlace(bookId, here.seq, here.frac);
    }, PUSH_AFTER_MS);
    return () => clearTimeout(t);
  }, [bookId, here?.seq, here?.frac]);  // eslint-disable-line react-hooks/exhaustive-deps

  return { remote, accept: () => done(remote?.place ?? null), keep: () => done(null) };
}

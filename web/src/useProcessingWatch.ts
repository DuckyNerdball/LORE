// Watches books being set up, wherever the reader is: polls while any is, and calls `onReady` once each is done.
import { useCallback, useEffect, useRef } from "react";
import { api, isError } from "./api";
import { publishBookStatus } from "./bookStatus";
import type { LibraryBook, LibraryStatus } from "./types";

export const WATCH_MS = 5000;
export const isWorking = (b: LibraryBook) => Boolean(b.processing) || b.job?.state === "running";

/** `paused`: something else is polling (the Library). Returns a way to say a book was just started. */
export function useProcessingWatch(status: LibraryStatus | null, paused: boolean, onReady: (book: LibraryBook) => void) {
  const watched = useRef(new Set<string>());
  const ready = useRef(onReady);
  ready.current = onReady;
  useEffect(() => {
    for (const b of status?.books ?? []) {
      if (isWorking(b)) watched.current.add(b.id);
      else if (watched.current.has(b.id) && (b.status === "graphed" || b.job?.state === "done")) {
        watched.current.delete(b.id);
        ready.current(b);
      }
    }
  }, [status]);
  const refresh = useCallback(async () => {
    const r = await api.books();
    if (r && !isError(r) && Array.isArray(r.books)) publishBookStatus(r);
  }, []);
  const working = Boolean(status?.books.some(isWorking));
  useEffect(() => {
    if (!working || paused) return;
    const t = setInterval(() => void refresh(), WATCH_MS);
    return () => clearInterval(t);
  }, [working, paused, refresh]);
  return useCallback((bookId: string) => { watched.current.add(bookId); void refresh(); }, [refresh]);
}

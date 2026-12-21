// The Library page's address: `?view=library&…` (the filters live in the query, see libraryFilters.ts). The page is
// opened with a history entry, so Back returns to where the reader came from, and a link keeps its filters.
import { useCallback, useEffect, useMemo, useState } from "react";
import { isLibrarySearch, parseQuery, toSearch, type LibraryQuery } from "./libraryFilters";

export const LOCATION_EVENT = "lore-location";

const search = () => (typeof window === "undefined" ? "" : window.location.search);

/** Go to `?query` on this page; `replace` swaps the current entry (typing in the search box) instead of adding one. */
export function navigate(query: string, replace = false): void {
  const url = window.location.pathname + query + window.location.hash;
  if (url === window.location.pathname + window.location.search + window.location.hash) return;
  if (replace) history.replaceState(history.state, "", url); else history.pushState(history.state, "", url);
  window.dispatchEvent(new Event(LOCATION_EVENT));
}

export const openLibrary = (query: LibraryQuery | Partial<LibraryQuery> = {}) => navigate(toSearch({ ...parseQuery(""), ...query }));
/** Leave the page for the app's views. */
export const closeLibrary = () => { if (isLibrarySearch(search())) navigate(""); };

/** The address's query string, kept current across Back, Forward and our own navigation. */
export function useSearch(): string {
  const [value, setValue] = useState(search);
  useEffect(() => {
    const sync = () => setValue(search());
    window.addEventListener("popstate", sync);
    window.addEventListener(LOCATION_EVENT, sync);
    sync();
    return () => { window.removeEventListener("popstate", sync); window.removeEventListener(LOCATION_EVENT, sync); };
  }, []);
  return value;
}

export const useIsLibrary = () => isLibrarySearch(useSearch());

/** The Library page's query, read from the address; `set` changes part of it (a search typed is `replace`d, so it
 *  does not fill the history). */
export function useLibraryQuery(): [LibraryQuery, (patch: Partial<LibraryQuery>, replace?: boolean) => void] {
  const current = useSearch();
  const query = useMemo(() => parseQuery(current), [current]);
  const set = useCallback((patch: Partial<LibraryQuery>, replace = false) => {
    navigate(toSearch({ ...parseQuery(search()), ...patch }), replace);
  }, []);
  return [query, set];
}

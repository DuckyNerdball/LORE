// Setting a book up, from anywhere: the offer (components/ProcessOffer) asks the app to open the one flow
// (components/ProcessFlow). Also what the Read card remembers in this browser: how often each book was opened and
// read on in, and which offers the reader has put away.
import { createContext, useContext } from "react";
import type { LibraryBook } from "./types";

/** The book an offer is about. `processed`: already set up (the sample), so only a key is missing. */
export interface OfferBook { id: string; title: string; processed?: boolean }

export const offerBookOf = (b: { id: string; title: string; status: string }): OfferBook =>
  ({ id: b.id, title: b.title, processed: b.status === "graphed" });

/** Never set up and not being set up: what the offers are about. */
export const isUnstarted = (b: LibraryBook) => b.status !== "graphed" && !b.job && !b.processing;

/** Opens the set-up flow: for a book, or (null) only to connect a model. */
export const SetUpContext = createContext<(book: OfferBook | null) => void>(() => {});
export const useSetUp = () => useContext(SetUpContext);

export const OFFER_KEY = "lore.offer";
export const DUE_OPENS = 2;
export const DUE_PAGES = 10;
const NOT_NOW_MS = 7 * 24 * 60 * 60 * 1000;

interface Seen { opens?: number; pages?: number; until?: number | "never" }
const load = (): Record<string, Seen> => {
  try { return JSON.parse(localStorage.getItem(OFFER_KEY) ?? "{}") ?? {}; } catch { return {}; }
};
function change(id: string, f: (s: Seen) => Seen): void {
  const all = load();
  all[id] = f(all[id] ?? {});
  try { localStorage.setItem(OFFER_KEY, JSON.stringify(all)); } catch { /* private mode: not remembered */ }
}

// An opening counts once per visit to the app, however often the reader is redrawn.
const opened = new Set<string>();
export function recordOpen(id: string): void {
  if (opened.has(id)) return;
  opened.add(id);
  change(id, (s) => ({ ...s, opens: (s.opens ?? 0) + 1 }));
}
export const recordPage = (id: string) => change(id, (s) => ({ ...s, pages: (s.pages ?? 0) + 1 }));
/** "Not now" hides the card for a week; "Don't suggest for this book" for good. */
export const dismissOffer = (id: string, forever: boolean) =>
  change(id, (s) => ({ ...s, until: forever ? "never" : Date.now() + NOT_NOW_MS }));

/** Whether the Read card shows: after some page turns or on a later opening, never the first, unless put away. */
export function offerDue(id: string, now = Date.now()): boolean {
  const s = load()[id] ?? {};
  if (s.until === "never" || (typeof s.until === "number" && now < s.until)) return false;
  return (s.opens ?? 0) >= DUE_OPENS || (s.pages ?? 0) >= DUE_PAGES;
}

// Only for tests: a new visit.
export function resetOpened(): void { opened.clear(); }

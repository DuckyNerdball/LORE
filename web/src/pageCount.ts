import type { Entry } from "./components/Reader";

// A page is the text column's width by the reading height; a character is about half the text size wide and a line
// about 1.7 times its height (the reader's own type).
const CHAR_EM = 0.5, LINE_EM = 1.7;

/** Characters per page for a text column of `width` by `height` pixels at font `size`. */
export const estimateCharsPerPage = (width: number, height: number, size: number): number =>
  Math.max(200, Math.floor((width / (size * CHAR_EM)) * (height / (size * LINE_EM))));

/** The book's place as a page number, and its page count, from the chapters' character counts. */
export function bookPage(order: Pick<Entry, "seq" | "chars">[], seq: number, frac: number, charsPerPage: number): { page: number; pages: number } | null {
  const total = order.reduce((n, e) => n + (e.chars ?? 0), 0);
  if (!total || charsPerPage <= 0) return null;
  let before = 0;
  for (const e of order) {
    if (e.seq === seq) return { page: Math.floor((before + frac * (e.chars ?? 0)) / charsPerPage) + 1, pages: Math.ceil(total / charsPerPage) };
    before += e.chars ?? 0;
  }
  return null;
}

/** The page holding `fraction` (0-1) of the book's text. */
export const pageAtFraction = (total: number, fraction: number): number => Math.min(total, Math.floor(fraction * total) + 1);

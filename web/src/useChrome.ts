import { useCallback, useEffect, useState } from "react";

/** How long the reader's bar stays up with nothing happening. */
export const IDLE_MS = 3000;

const test = (el: Element | null, selector: string) => { try { return !!el?.matches(selector); } catch { return false; } };
/** Whether a menu or popover opened from the bar (the book's contents, Aa, the scope, the navigation) is open. */
const popoverOpen = () => document.querySelector("header [aria-expanded='true']") !== null;

/** The reader's bar, the way an ebook app has it: hidden while reading, and up when asked for (a middle tap, the
 *  pointer at the top edge, a scroll up, keyboard focus). It goes away again on a page turn, a scroll down or a click
 *  in the text, and after `IDLE_MS` of nothing, unless the pointer is over it. While a popover is open it stays.
 *  `active` is whether the reader is on screen. */
export function useChrome(active: boolean) {
  const [hidden, setHidden] = useState(true);
  const [touched, setTouched] = useState(0);
  const set = useCallback((h: boolean) => { if (!h || !popoverOpen()) setHidden(h); }, []);
  const reset = useCallback(() => setHidden(true), []);
  useEffect(() => {
    if (!active || hidden) return;
    let timer = 0;
    const check = () => { timer = test(document.querySelector("header"), ":hover") || popoverOpen() ? window.setTimeout(check, 1000) : (setHidden(true), 0); };
    timer = window.setTimeout(check, IDLE_MS);
    return () => window.clearTimeout(timer);
  }, [active, hidden, touched]);
  useEffect(() => {
    if (!active) return;
    const inBar = (e: Event) => (e.target as Element | null)?.closest?.("header") ?? null;
    const focus = (e: FocusEvent) => { if (inBar(e) && test(e.target as Element, ":focus-visible")) setHidden(false); };
    const use = (e: Event) => { if (inBar(e)) setTouched((n) => n + 1); };   // using the bar keeps it up a while longer
    document.addEventListener("focusin", focus);
    document.addEventListener("pointerdown", use);
    document.addEventListener("keydown", use);
    return () => { document.removeEventListener("focusin", focus); document.removeEventListener("pointerdown", use); document.removeEventListener("keydown", use); };
  }, [active]);
  return { hidden, setHidden: set, reset };
}

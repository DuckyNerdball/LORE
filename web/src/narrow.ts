import { useEffect, useState } from "react";

/** Phone-sized screens, where the graph names only its key nodes. Matches the CSS breakpoint. */
export const NARROW_QUERY = "(max-width: 640px)";
export const isNarrow = () => typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia(NARROW_QUERY).matches;
const matches = (query: string) => typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia(query).matches;
/** Whether a media query holds, kept up to date as the window changes. */
export function useMedia(query: string): boolean {
  const [on, setOn] = useState(() => matches(query));
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia(query);
    const update = () => setOn(mq.matches);
    mq.addEventListener?.("change", update);
    return () => mq.removeEventListener?.("change", update);
  }, [query]);
  return on;
}
export const useNarrow = () => useMedia(NARROW_QUERY);
/** A touch screen or a phone-sized window: where pages are turned by hand, so how they turn is a choice. */
export const useTouchLayout = () => useMedia("(pointer: coarse), (max-width: 640px)");

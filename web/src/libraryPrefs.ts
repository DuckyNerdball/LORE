// The Library page's remembered choice: grid or list. With none, a phone gets the list and a larger screen the grid.
import { isNarrow } from "./narrow";

export type Layout = "grid" | "list";
export const LAYOUT_KEY = "lore.library.layout";

export function loadLayout(): Layout {
  try {
    const v = localStorage.getItem(LAYOUT_KEY);
    if (v === "grid" || v === "list") return v;
  } catch { /* not remembered */ }
  return isNarrow() ? "list" : "grid";
}
export function saveLayout(layout: Layout): void {
  try { localStorage.setItem(LAYOUT_KEY, layout); } catch { /* not remembered */ }
}

import { useEffect, useRef, useState, type RefObject } from "react";
import { READER } from "../messages";

export interface Selected { quote: string; chunkId?: string; left: number; top: number }

const MAX_QUOTE = 1500;

/** Watches the text selection inside `area`; the popover offers to ask about it. It sits above the selection (below,
 *  when there is no room above), and the buttons keep the selection (mousedown does not take focus away). */
export function SelectionPopover({ area, onAsk, onWhat }:
  { area: RefObject<HTMLElement | null>; onAsk: (s: Selected) => void; onWhat: (s: Selected) => void }) {
  const [sel, setSel] = useState<Selected | null>(null);
  const first = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const read = () => {
      const root = area.current;
      const s = document.getSelection();
      if (!root || !s || s.rangeCount === 0 || s.isCollapsed) { setSel(null); return; }
      const range = s.getRangeAt(0);
      if (!root.contains(range.commonAncestorContainer)) { setSel(null); return; }
      const quote = s.toString().replace(/\s+/g, " ").trim().slice(0, MAX_QUOTE);
      if (!quote) { setSel(null); return; }
      const start = range.startContainer instanceof Element ? range.startContainer : range.startContainer.parentElement;
      const rect = range.getBoundingClientRect?.() ?? { left: 0, top: 0, width: 0, bottom: 0 };
      const top = rect.top > 52 ? rect.top - 44 : rect.bottom + 8;
      setSel({ quote, chunkId: start?.closest("[data-chunk-id]")?.getAttribute("data-chunk-id") ?? undefined,
        left: Math.max(8, Math.min(window.innerWidth - 300, rect.left + rect.width / 2 - 140)), top });
    };
    document.addEventListener("selectionchange", read);
    return () => document.removeEventListener("selectionchange", read);
  }, [area]);
  if (!sel) return null;
  const done = (f: (s: Selected) => void) => () => { f(sel); setSel(null); document.getSelection()?.removeAllRanges(); };
  return (
    <div className="sel-pop" role="toolbar" aria-label={READER.selectionLabel} style={{ left: sel.left, top: sel.top }}
      onMouseDown={(e) => e.preventDefault()} onKeyDown={(e) => { if (e.key === "Escape") setSel(null); }}>
      <button ref={first} type="button" className="primary" onClick={done(onAsk)}>{READER.askAbout}</button>
      <button type="button" onClick={done(onWhat)}>{READER.whatIsThis}</button>
    </div>
  );
}

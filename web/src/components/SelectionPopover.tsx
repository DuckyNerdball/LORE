import { useEffect, useState } from "react";
import { READER } from "../messages";
import type { OfferBook } from "../offer";
import { ProcessOffer } from "./ProcessOffer";

/** A passage the reader picked, by selecting text or clicking a sentence, and where it sits on screen: the rectangle of
 *  its first and last line (viewport pixels), so the popover can stay clear of it. */
export interface Pick {
  quote: string; chunkId?: string; seq?: number; number?: number | null;
  first: { left: number; top: number; right: number }; last: { bottom: number };
}

const HEIGHT = 40;
const WIDTH = 280;
const TOP_LIMIT = 8;

/** Where the popover goes: below the passage by default (so it never covers the line above it), and above, with a line
 *  of space kept clear, only when there is no room below. */
export function placePopover(p: Pick, viewport: { width: number; height: number }): { left: number; top: number } {
  const below = p.last.bottom + 10;
  const above = p.first.top - HEIGHT - 28;
  const top = below + HEIGHT <= viewport.height - 8 ? below : Math.max(TOP_LIMIT, above);
  const left = Math.max(8, Math.min(viewport.width - WIDTH - 8, p.first.left));
  return { left, top };
}

/** The popover over a picked passage: ask about it, or ask what it is. The buttons keep the selection (mousedown does not
 *  take focus away). Esc dismisses it. `setUp`: the book isn't set up, so either button makes way for the offer. */
export function SelectionPopover({ pick, onAsk, onWhat, onDismiss, setUp }:
  { pick: Pick | null; onAsk: (p: Pick) => void; onWhat: (p: Pick) => void; onDismiss: () => void; setUp?: OfferBook }) {
  const [offering, setOffering] = useState(false);
  useEffect(() => { setOffering(false); }, [pick?.quote]);
  if (!pick) return null;
  const at = placePopover(pick, { width: window.innerWidth, height: window.innerHeight });
  const done = (f: (p: Pick) => void) => () => {
    if (setUp) { setOffering(true); return; }
    f(pick); onDismiss(); document.getSelection()?.removeAllRanges();
  };
  if (offering && setUp) return (
    // Opening the flow puts the popover away.
    <div className="sel-pop offering" style={{ ...at, left: Math.max(8, Math.min(at.left, window.innerWidth - 328)) }}
      onMouseDown={(e) => e.preventDefault()} onClick={(e) => { if ((e.target as HTMLElement).closest("button")) onDismiss(); }}>
      <ProcessOffer context="select" book={setUp} />
    </div>
  );
  return (
    <div className="sel-pop" role="toolbar" aria-label={READER.selectionLabel} style={at}
      onMouseDown={(e) => e.preventDefault()} onKeyDown={(e) => { if (e.key === "Escape") onDismiss(); }}>
      <button type="button" className="primary" onClick={done(onAsk)}>{READER.askAbout}</button>
      <button type="button" onClick={done(onWhat)}>{READER.whatIsThis}</button>
    </div>
  );
}

import { useEffect, useId, useRef, useState } from "react";
import { SCOPE } from "../messages";
import { scopeChip, scopeGroups } from "../scope";
import type { Book, World } from "../types";
import { BooksPicker } from "./BooksPicker";
import { Icon } from "./icons";
import { ProgressSection, useReadingProgress } from "./ReadingProgress";
import { WorldSelector } from "./WorldSelector";

/** The one control for "what am I looking at": the world, which of its books are used, and how far the reader has
 *  got in them (the spoiler limit). The chip says it in a line; it opens all three. */
export function ScopeMenu({ books, hiddenBooks, onBooksChange, worlds, world, onWorldChange, focusBook = null, refreshKey = 0, onPositionChange, onLimited }:
  { books: Book[]; hiddenBooks: Set<string>; onBooksChange: (s: Set<string>) => void; worlds: World[]; world: string; onWorldChange: (w: string) => void;
    focusBook?: string | null; refreshKey?: number | string; onPositionChange?: () => void; onLimited?: (limited: boolean) => void }) {
  const progress = useReadingProgress({ world, worlds, refreshKey, onChange: onPositionChange, onLimited });
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const dialog = useRef<HTMLDivElement>(null);
  const uid = useId();
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { setOpen(false); trigger.current?.focus(); } };
    document.addEventListener("mousedown", close); document.addEventListener("keydown", esc);
    dialog.current?.focus();
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", esc); };
  }, [open]);
  const focused = focusBook ? progress.lists.flatMap((l) => l.books).find((b) => b.id === focusBook) : null;
  const chip = scopeChip({ world, worlds, books, hidden: hiddenBooks, lists: progress.loaded ? progress.lists : [], focused });
  return (
    <div className="pop" ref={root}>
      <button ref={trigger} className={`tbtn scope-btn${chip.limited ? " on" : ""}`} type="button" aria-haspopup="dialog" aria-expanded={open}
        aria-label={`${SCOPE.open}: ${chip.full}`} onClick={() => setOpen(!open)}>
        <Icon name="scope" size={16} />
        <span className="scope-text" aria-hidden="true">
          <span className="s-full">{chip.full}</span><span className="s-mid">{chip.mid}</span><span className="s-short">{chip.short}</span>
        </span>
        <span className="caret" aria-hidden="true">{"\u25be"}</span>
      </button>
      {open && (
        <div className="menu scope-menu" role="dialog" aria-label={SCOPE.dialog} ref={dialog} tabIndex={-1}>
          <section aria-labelledby={`${uid}-w`}>
            <h4 id={`${uid}-w`}>{SCOPE.worldHeading}</h4>
            <WorldSelector worlds={worlds} world={world} onChange={onWorldChange} />
          </section>
          <section aria-labelledby={`${uid}-b`}>
            <h4 id={`${uid}-b`}>{SCOPE.booksHeading}</h4>
            <BooksPicker groups={scopeGroups(books, worlds, world)} hidden={hiddenBooks} onChange={onBooksChange} />
          </section>
          <ProgressSection world={world} progress={progress} />
        </div>
      )}
    </div>
  );
}

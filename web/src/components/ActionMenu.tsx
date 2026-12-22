import { useEffect, useId, useRef, useState } from "react";
import { Icon } from "./icons";

export interface MenuItem {
  id: string;
  label: string;
  onSelect: () => void;
  /** Greyed out but still readable and focusable, so its `hint` (why) can be found. */
  disabled?: boolean;
  hint?: string;
  danger?: boolean;
}

/** A "⋯" button and the menu it opens: arrow keys move, Home and End jump, Enter or Space chooses, Escape and Tab close
 *  it, and focus returns to the button. */
export function ActionMenu({ label, items }: { label: string; items: MenuItem[] }) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const id = useId();
  const options = () => Array.from(menu.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? []);
  useEffect(() => {
    if (!open) return;
    options()[0]?.focus();
    menu.current?.scrollIntoView?.({ block: "nearest" });
    const outside = (e: MouseEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", outside);
    return () => document.removeEventListener("mousedown", outside);
  }, [open]);
  const close = (refocus: boolean) => { setOpen(false); if (refocus) trigger.current?.focus(); };
  const key = (e: React.KeyboardEvent) => {
    const all = options();
    const at = all.indexOf(document.activeElement as HTMLElement);
    const move = (to: number) => { e.preventDefault(); all[(to + all.length) % all.length]?.focus(); };
    if (e.key === "ArrowDown") move(at + 1);
    else if (e.key === "ArrowUp") move(at - 1);
    else if (e.key === "Home") move(0);
    else if (e.key === "End") move(all.length - 1);
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(true); }
    else if (e.key === "Tab") close(false);
  };
  return (
    <div className="amenu" ref={root}>
      <button ref={trigger} type="button" className="tbtn icon amenu-btn" aria-label={label} aria-haspopup="menu" aria-expanded={open}
        aria-controls={open ? id : undefined} onClick={() => setOpen(!open)}
        onKeyDown={(e) => { if (e.key === "ArrowDown" && !open) { e.preventDefault(); setOpen(true); } }}><Icon name="more" /></button>
      {open && (
        <div className="menu amenu-list" role="menu" id={id} aria-label={label} ref={menu} onKeyDown={key}>
          {items.map((i) => (
            <button key={i.id} type="button" role="menuitem" tabIndex={-1} className={`amenu-item${i.danger ? " danger" : ""}`}
              aria-disabled={i.disabled || undefined} title={i.disabled ? i.hint : undefined}
              onClick={() => { if (i.disabled) return; close(true); i.onSelect(); }}>{i.label}</button>
          ))}
        </div>
      )}
    </div>
  );
}

import { useEffect, useId, useRef, type ReactNode } from "react";

const FOCUSABLE = 'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** A dialog's focus: it moves in on opening (to `[data-autofocus]`, else the first control), stays inside on Tab, Escape
 *  closes, and it goes back to what had it when the dialog closes. */
export function useDialogFocus(onClose: () => void) {
  const root = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    const el = root.current;
    (el?.querySelector<HTMLElement>("[data-autofocus]") ?? el?.querySelector<HTMLElement>(FOCUSABLE) ?? el)?.focus();
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.stopPropagation(); close.current(); return; }
      if (e.key !== "Tab" || !el) return;
      const items = Array.from(el.querySelectorAll<HTMLElement>(FOCUSABLE));
      if (!items.length) { e.preventDefault(); return; }
      const first = items[0], last = items[items.length - 1];
      if (e.shiftKey && (document.activeElement === first || document.activeElement === el)) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener("keydown", key, true);
    return () => { document.removeEventListener("keydown", key, true); opener?.focus?.(); };
  }, []);
  return root;
}

/** A modal dialog over the page, or (`sheet`) a sheet that slides up from the bottom of a phone. One component for the
 *  Library's confirmations, the move form and the filters sheet. */
export function Modal({ title, onClose, sheet = false, alert = false, className = "", children }:
  { title: string; onClose: () => void; sheet?: boolean; alert?: boolean; className?: string; children: ReactNode }) {
  const id = useId();
  const root = useDialogFocus(onClose);
  return (
    <div className={`overlay${sheet ? " sheet-overlay" : ""}`} onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div ref={root} className={`dialog${sheet ? " sheet" : ""} ${className}`.trim()} role={alert ? "alertdialog" : "dialog"} aria-modal="true"
        aria-labelledby={id} tabIndex={-1}>
        <h2 id={id}>{title}</h2>
        {children}
      </div>
    </div>
  );
}

import type { ReactNode } from "react";
import { createPortal } from "react-dom";

/** The backdrop every dialog sits on; pressing it (not the dialog) asks to close. It is drawn at the end of the page,
 *  not where it is opened from: the reader's bar slides away with a transform, which would take a dialog inside it along. */
export function Overlay({ onDismiss, className = "", children }: { onDismiss: () => void; className?: string; children: ReactNode }) {
  return createPortal(
    <div className={`overlay ${className}`.trim()} onMouseDown={(e) => { if (e.target === e.currentTarget) onDismiss(); }}>{children}</div>,
    document.body);
}

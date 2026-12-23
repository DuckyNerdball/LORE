import "./offer.css";
import type { ReactNode } from "react";

/** Where a note about setting a book up sits (the offer, the progress chip, "Ready"): in the page's layout, so it
 *  never covers anything. In Read it is under the text; elsewhere under the app bar. */
export function NoteSlot({ children }: { children: ReactNode }) {
  return <div className="note-slot">{children}</div>;
}

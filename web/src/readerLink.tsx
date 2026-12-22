import { createContext, useContext } from "react";
import { READER } from "./messages";

/** Where a citation points in a book: the chapter's raw section number (`seq`), the passage, and its quote.
 *  Without a `seq`, the book just opens where the reader left it (at the start, the first time). */
export interface ReaderTarget { bookId: string; seq?: number; chunkId?: string; quote?: string; nonce?: number }

/** Set by the app shell: switches to Read at a target. Absent (a bare component), citations just show their passage. */
export const ReaderLinkContext = createContext<((t: ReaderTarget) => void) | null>(null);

/** "Open in Read": under a cited passage, jumps to it in the book. Renders nothing outside the app shell. */
export function OpenInReader({ bookId, seq, chunkId, quote }: ReaderTarget & { seq: number }) {
  const open = useContext(ReaderLinkContext);
  if (!open) return null;
  return (
    <button className="cite open-read" type="button" aria-label={READER.openCitationLabel}
      onClick={() => open({ bookId, seq, chunkId, quote })}>{READER.openCitation}</button>
  );
}

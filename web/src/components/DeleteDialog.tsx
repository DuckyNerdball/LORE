import { useState } from "react";
import { LIBRARY, LIBPAGE } from "../messages";
import type { LibraryBook } from "../types";
import { Modal } from "./Modal";

/** Deleting books is confirmed first, naming the book or the count. A book being processed can't be deleted: it is
 *  left out, and the dialog says so. `onConfirm` resolves once the server has answered. */
export function DeleteDialog({ books, blocked, onConfirm, onClose }:
  { books: LibraryBook[]; blocked: Set<string>; onConfirm: (ids: string[]) => Promise<void>; onClose: () => void }) {
  const [deleting, setDeleting] = useState(false);
  const ok = books.filter((b) => !blocked.has(b.id));
  const skipped = books.length - ok.length;
  return (
    <Modal title={LIBPAGE.deleteTitle(ok.length || books.length)} alert onClose={() => { if (!deleting) onClose(); }}>
      {ok.length > 0 && <p>{ok.length === 1 ? LIBRARY.deleteBookConfirm(ok[0].title) : LIBPAGE.deleteMany(ok.length)}</p>}
      {skipped > 0 && <p className="hint" role="status">{ok.length ? LIBPAGE.deleteSkipped(skipped) : LIBRARY.deleteBookBusy}</p>}
      <div className="row-end">
        <button className="tbtn" type="button" disabled={deleting} onClick={onClose} data-autofocus>{LIBPAGE.cancel}</button>
        <button className="tbtn primary" type="button" disabled={deleting || !ok.length}
          onClick={async () => { setDeleting(true); await onConfirm(ok.map((b) => b.id)); }}>
          {deleting ? LIBPAGE.deleting : LIBPAGE.deleteButton(ok.length)}</button>
      </div>
    </Modal>
  );
}

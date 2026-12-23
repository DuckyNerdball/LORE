import "./offer.css";
import { useEffect, useState } from "react";
import { LIBRARY, OFFER } from "../messages";
import { isUnstarted, offerDue, recordOpen, recordPage, useSetUp } from "../offer";
import type { LibraryBook } from "../types";
import { isWorking } from "../useProcessingWatch";
import { ProcessOffer } from "./ProcessOffer";

/** Under the page (in the layout, so it covers no text and the app bar never covers it), for a book that isn't set up: the offer (once it is due), or how setting it up is going.
 *  `page` counts the reader's page turns in this book. */
export function ReaderOffer({ book, page }: { book: LibraryBook; page: number }) {
  const unstarted = isUnstarted(book);
  const [due, setDue] = useState(false);
  // An opening, and each page read on: what decides when the card may show.
  useEffect(() => { recordOpen(book.id); setDue(offerDue(book.id)); }, [book.id]);
  useEffect(() => {
    if (!page) return;
    recordPage(book.id);
    setDue(offerDue(book.id));
  }, [page]);  // eslint-disable-line react-hooks/exhaustive-deps
  if (unstarted) return due ? <ProcessOffer key={book.id} context="read" book={{ id: book.id, title: book.title }} /> : null;
  return book.status === "graphed" || book.job?.state === "done" ? null : <BookChip book={book} />;
}

/** A book being set up: how far it is, or what stopped it. */
export function BookChip({ book }: { book: LibraryBook }) {
  const setUp = useSetUp();
  const job = book.job;
  let text: string = OFFER.chipQueued;
  if (job?.state === "running")
    text = OFFER.chip(LIBRARY.stage(job.stage), job.total > 1 ? Math.min(100, Math.round((job.done / job.total) * 100)) : null);
  else if (!isWorking(book) && job?.state === "waiting_key") text = LIBRARY.chipKey;
  else if (!isWorking(book) && job?.state === "failed") text = OFFER.chipFailed;
  else if (!isWorking(book) && job) text = OFFER.chipPaused;
  const key = !isWorking(book) && job?.state === "waiting_key";
  return (
    <div className={`book-chip${key ? " warn" : ""}`} role="status">
      <span>{text}</span>
      {key && <button className="tbtn" type="button" onClick={() => setUp(null)}>{OFFER.fixKey}</button>}
    </div>
  );
}

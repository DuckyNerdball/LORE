import { useState } from "react";
import { useChapterNumber } from "../chapters";
import { OpenInReader } from "../readerLink";
import { highlightQuote } from "../highlight";
import { EXPLORE } from "../messages";
import type { SearchResult } from "../types";

const short = (title: string | null | undefined) => (title ?? "Book").replace(/^(A|An|The) /, "").split(" ")[0];

export function Claims({ result, onHoverChunks }: { result: SearchResult; onHoverChunks: (chunks: string[]) => void }) {
  const [open, setOpen] = useState<number | null>(null);
  const chapterNumber = useChapterNumber();
  const byN = new Map(result.passages.map((p) => [p.n, p]));
  return (
    <ul className="claims">
      {result.claims.map((c, i) => {
        const p = byN.get(c.passage);
        return (
          <li key={i} className="claim" onMouseEnter={() => onHoverChunks(p ? [p.chunk_id] : [])} onMouseLeave={() => onHoverChunks([])}>
            <p>{c.text}
              {p && <button className="cite" type="button" aria-expanded={open === i} onClick={() => setOpen(open === i ? null : i)}>
                {`${EXPLORE.chip(short(p.book_title), chapterNumber(p.book_id, p.chapter_seq))} · [${c.passage}]`}</button>}
            </p>
            {p && open === i && (
              <blockquote className="passage">
                <span className="src">{`${EXPLORE.passageSource(p.book_title ?? p.book_id, chapterNumber(p.book_id, p.chapter_seq))} · ${p.chunk_id}`}</span>
                <OpenInReader bookId={p.book_id} seq={p.chapter_seq} chunkId={p.chunk_id} quote={c.quote} />
                {highlightQuote(p.text, c.quote).map((s, j) => s.mark ? <mark key={j}>{s.text}</mark> : <span key={j}>{s.text}</span>)}
              </blockquote>
            )}
          </li>
        );
      })}
    </ul>
  );
}

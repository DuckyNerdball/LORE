import { useId, useState } from "react";
import { useChapterNumber } from "../chapters";
import { OpenInReader } from "../readerLink";
import { highlightQuote } from "../highlight";
import { EXPLORE, UI } from "../messages";
import { cap } from "../text";
import type { ProseSentence, SearchResult } from "../types";

type Kind = "fact" | "reading" | "counter" | "limit";
// Answers saved before judgements folded into readings may still say "judgement"; it is a reading now.
const kindOf = (s: ProseSentence): Kind => {
  const k = s.kind as string | undefined;
  return k === "reading" || k === "judgement" ? "reading" : k === "counter" ? "counter" : k === "limit" ? "limit" : "fact";
};
// A sentence shows at most this many citation chips (a handful is what a reader can take in); the rest sit behind
// a "+N" chip. Every cited claim stays on the sentence: only the display is capped.
export const MAX_CHIPS = 4;
const words = (t: string) => new Set((t.toLowerCase().match(/[a-z0-9]{3,}/g) ?? []));
// The passages of a sentence in the order they are shown: the `MAX_CHIPS` whose claims share the most words with
// the sentence first picked (ties go to the earlier), then shown in their own order; `rest` are the others.
export function chipPassages(s: ProseSentence, claims: SearchResult["claims"]) {
  if (s.passages.length <= MAX_CHIPS) return { shown: s.passages, rest: [] as number[] };
  const mine = words(s.text);
  const score = (n: number) => Math.max(0, ...s.claims.map((k) => claims[k - 1]).filter((c) => c && c.passage === n)
    .map((c) => { const w = words(`${c.text} ${c.quote}`); let hit = 0; mine.forEach((x) => { if (w.has(x)) hit++; }); return hit; }));
  const best = new Set([...s.passages].map((n, at) => ({ n, at, v: score(n) }))
    .sort((a, b) => b.v - a.v || a.at - b.at).slice(0, MAX_CHIPS).map((x) => x.n));
  return { shown: s.passages.filter((n) => best.has(n)), rest: s.passages.filter((n) => !best.has(n)) };
}
const NOTE = { reading: UI.readingNote, counter: UI.counterNote, limit: UI.limitNote } as const;

// `prose` shows other sentences than the result's own (a section's, or the overview's), cited from the result's
// claims and passages. `showMissing` is off for those: the unanswered line belongs to the whole answer.
// A paragraph whose first sentence has a `label` (a short answer part) opens with it, capitalised, as its own muted element followed by a colon and a space.
// `labels` is off inside the short answer block, whose own heading already says what its sentences are.
export function Prose({ result, prose: given, showMissing = true, labels = true, onHoverChunks }:
  { result: SearchResult; prose?: ProseSentence[]; showMissing?: boolean; labels?: boolean; onHoverChunks: (chunks: string[]) => void }) {
  const [open, setOpen] = useState<string | null>(null);   // "<sentence>:<passage>"
  const [expanded, setExpanded] = useState<Set<number>>(new Set());   // sentences showing every chip
  const chapterNumber = useChapterNumber();
  const uid = useId();
  const noteId = (kind: Exclude<Kind, "fact">) => `${uid}-note-${kind}`;
  const byN = new Map(result.passages.map((p) => [p.n, p]));
  const prose = given ?? result.prose ?? [];
  // A change between facts, readings, the other side and limits starts a paragraph, so each run can carry its label.
  const paragraphs: { s: ProseSentence; i: number }[][] = [[]];
  prose.forEach((s, i) => {
    const last = paragraphs[paragraphs.length - 1];
    const changed = last.length > 0 && kindOf(last[last.length - 1].s) !== kindOf(s);
    if ((s.new_paragraph || changed) && last.length) paragraphs.push([]);
    paragraphs[paragraphs.length - 1].push({ s, i });
  });
  // Whole parts the passages do not answer, then aspects within a part: one line.
  // One hidden description per kind used, for assistive technology: the sentences point to it, so the note is
  // never part of the text a reader selects and copies.
  const kinds = (["reading", "counter", "limit"] as const).filter((k) => prose.some((s) => kindOf(s) === k));
  const missing = showMissing ? [...(result.unanswered ?? []), ...(result.gaps ?? [])] : [];
  return (
    <div className="prose-answer">
      {paragraphs.map((para, pi) => (
        <div key={pi}>
          <p className={para[0] && kindOf(para[0].s) !== "fact" ? `prose ${kindOf(para[0].s)}` : "prose"}>
            {labels && para[0] && kindOf(para[0].s) !== "fact" && (
              <span className="kind-label">{UI.kindLabel[kindOf(para[0].s) as Exclude<Kind, "fact">]}</span>
            )}
            {para[0]?.s.label && <><span className="part-label">{cap(para[0].s.label)}:</span>{" "}</>}
            {para.map(({ s, i }) => {
              const chunks = s.passages.map((n) => byN.get(n)?.chunk_id).filter(Boolean) as string[];
              const kind = kindOf(s);
              const note = kind === "fact" ? undefined : NOTE[kind];
              return (
                <span key={i} className={kind === "fact" ? "sentence" : `sentence ${kind}`}
                  title={note} aria-describedby={kind === "fact" ? undefined : noteId(kind)}
                  onMouseEnter={() => onHoverChunks(chunks)} onMouseLeave={() => onHoverChunks([])}>
                  {s.text}{" "}
                  {(expanded.has(i) ? s.passages : chipPassages(s, result.claims).shown).map((n) => (
                    <button key={n} className="cite" type="button" aria-expanded={open === `${i}:${n}`}
                      onClick={() => setOpen(open === `${i}:${n}` ? null : `${i}:${n}`)}>{`[${n}]`}</button>
                  ))}{" "}
                  {!expanded.has(i) && chipPassages(s, result.claims).rest.length > 0 && (
                    <>
                      <button className="cite more" type="button" aria-expanded={false}
                        onClick={() => setExpanded(new Set(expanded).add(i))}>{`+${chipPassages(s, result.claims).rest.length}`}</button>{" "}
                    </>
                  )}
                </span>
              );
            })}
          </p>
          {para.map(({ s, i }) => s.passages.map((n) => {
            if (open !== `${i}:${n}`) return null;
            const p = byN.get(n);
            if (!p) return null;
            const quote = s.claims.map((k) => result.claims[k - 1]).find((c) => c && c.passage === n)?.quote ?? "";
            return (
              <blockquote key={`${i}:${n}`} className="passage">
                <span className="src">{`${EXPLORE.passageSource(p.book_title ?? p.book_id, chapterNumber(p.book_id, p.chapter_seq))} · ${p.chunk_id}`}</span>
                <OpenInReader bookId={p.book_id} seq={p.chapter_seq} chunkId={p.chunk_id} quote={quote} />
                {highlightQuote(p.text, quote).map((x, j) => x.mark ? <mark key={j}>{x.text}</mark> : <span key={j}>{x.text}</span>)}
              </blockquote>
            );
          }))}
        </div>
      ))}
      {kinds.map((k) => <span key={k} id={noteId(k)} hidden>{NOTE[k]}</span>)}
      {missing.length > 0 && (
        <p className="unanswered">{`${UI.unanswered} ${missing.join("; ")}`}</p>
      )}
    </div>
  );
}

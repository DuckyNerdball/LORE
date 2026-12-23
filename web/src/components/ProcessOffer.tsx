import "./offer.css";
import { useState } from "react";
import { OFFER } from "../messages";
import { dismissOffer, useSetUp, type OfferBook } from "../offer";

export type OfferContextName = "read" | "explore" | "chat" | "select" | "library";

/** The one offer to set a book up, wherever a feature needs a processed one: the card under the reader's bar (`read`,
 *  which can be put away), the empty graph (`explore`), the answer's place (`chat`), the selection popover (`select`)
 *  and the Library card's button (`library`). `book` null or processed: only the reader's key is missing. */
export function ProcessOffer({ context, book, busy = false, onDismiss }:
  { context: OfferContextName; book: OfferBook | null; busy?: boolean; onDismiss?: () => void }) {
  const setUp = useSetUp();
  const [hidden, setHidden] = useState(false);
  const open = () => setUp(book);
  if (context === "library")
    return <button className="tbtn" type="button" disabled={busy} aria-label={book ? `${OFFER.process} ${book.title}` : undefined}
      onClick={open}>{OFFER.process}</button>;
  if (hidden) return null;
  const keyOnly = !book || book.processed;
  const text = !book ? OFFER.askAnyNeedsKey : book.processed ? OFFER.askNeedsKey
    : context === "read" ? OFFER.read : context === "explore" ? OFFER.explore : context === "chat" ? OFFER.chat(book.title) : OFFER.select;
  const putAway = (forever: boolean) => () => {
    if (book) dismissOffer(book.id, forever);
    setHidden(true);
    onDismiss?.();
  };
  return (
    <div className={`offer offer-${context}`} role="region" aria-label={OFFER.label}>
      {context === "explore" && <><ExampleGraph /><h2>{OFFER.exploreTitle}</h2></>}
      <p>{text}</p>
      <div className="offer-actions">
        <button className="tbtn primary" type="button" onClick={open}>{keyOnly ? OFFER.addKey : OFFER.setUp}</button>
        {context === "read" && (<>
          <button className="tbtn" type="button" onClick={putAway(false)}>{OFFER.notNow}</button>
          <button className="linkbtn" type="button" onClick={putAway(true)}>{OFFER.never}</button>
        </>)}
      </div>
    </div>
  );
}

// A small made-up graph, to show what setting a book up gives.
const NODES: [number, number, number][] = [[150, 70, 13], [52, 36, 9], [248, 34, 10], [76, 118, 9], [226, 114, 8]];
const EDGES: [number, number][] = [[0, 1], [0, 2], [0, 3], [0, 4], [1, 3], [2, 4]];

function ExampleGraph() {
  return (
    <svg className="offer-graph" viewBox="0 0 300 150" role="img" aria-label={OFFER.exampleGraph}>
      {EDGES.map(([a, b]) => <line key={`${a}-${b}`} x1={NODES[a][0]} y1={NODES[a][1]} x2={NODES[b][0]} y2={NODES[b][1]} />)}
      {NODES.map(([x, y, r], i) => (
        <g key={OFFER.exampleNames[i]}>
          <circle cx={x} cy={y} r={r} className={i === 0 ? "hub" : undefined} />
          <text x={x} y={y + r + 13}>{OFFER.exampleNames[i]}</text>
        </g>
      ))}
    </svg>
  );
}

import { useState } from "react";
import { SCOPE } from "../messages";
import type { BookGroup } from "../scope";

const SEARCH_FROM = 8;  // a short list needs no filter box

/** Which of the shown books LORE uses (the rest are hidden from the graph, the panels and the answers). The groups are
 *  the shown world's books, or one group per world under "All worlds". `hidden` holds the ids switched off. */
export function BooksPicker({ groups, hidden, onChange }: { groups: BookGroup[]; hidden: Set<string>; onChange: (s: Set<string>) => void }) {
  const [q, setQ] = useState("");
  const all = groups.flatMap((g) => g.books);
  const graphed = all.filter((b) => b.status === "graphed");
  const toggle = (id: string, on: boolean) => { const next = new Set(hidden); if (on) next.delete(id); else next.add(id); onChange(next); };
  const match = (b: { title: string; author: string | null }) => !q || `${b.title} ${b.author ?? ""}`.toLowerCase().includes(q.toLowerCase());
  const named = groups.length > 1 || groups[0]?.world == null;
  const matching = groups.map((g) => ({ ...g, books: g.books.filter(match) })).filter((g) => g.books.length);
  return (
    <div className="books-picker">
      {all.length >= SEARCH_FROM && <input type="search" placeholder={`${SCOPE.filter}\u2026`} aria-label={SCOPE.filter} value={q} onChange={(e) => setQ(e.target.value)} />}
      {graphed.length > 1 && (
        <div className="linkrow">
          <button type="button" onClick={() => onChange(new Set())}>{SCOPE.selectAll}</button>
          <button type="button" onClick={() => onChange(new Set(graphed.map((b) => b.id)))}>{SCOPE.clear}</button>
        </div>
      )}
      <ul className="booklist">
        {matching.map((g) => (
          <li key={g.world?.id ?? "none"} className="book-group">
            {named && g.world && <h4>{g.world.name}</h4>}
            <ul>
              {g.books.map((b) => {
                const ok = b.status === "graphed";
                return (
                  <li key={b.id}><label className={ok ? "" : "off"}>
                    <input type="checkbox" disabled={!ok} checked={ok && !hidden.has(b.id)} onChange={(e) => toggle(b.id, e.target.checked)} />
                    <span>{b.title}<span className="meta">{[b.author, !ok ? SCOPE.notGraphed : b.not_started ? SCOPE.notStarted : SCOPE.entities(b.entity_count ?? "?")].filter(Boolean).join(" \u00b7 ")}</span></span>
                  </label></li>
                );
              })}
            </ul>
          </li>
        ))}
        {!matching.length && <li className="hint">{q ? SCOPE.filterNone(q) : SCOPE.noBooks}</li>}
      </ul>
      {graphed.length < all.length && <p className="hint">{SCOPE.onlyGraphed}</p>}
    </div>
  );
}

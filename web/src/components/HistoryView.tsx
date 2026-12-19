import { useEffect, useMemo, useRef, useState } from "react";
import type { HistoryItem } from "../history";
import { filterHistory, groupHistory, isDeep, timeLabel } from "../historyView";
import { HISTORY, QUICK } from "../messages";
import type { World } from "../types";

export const isMac = () => typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform ?? "");

/** Earlier questions, grouped by day, searchable: the view the chat panel shows in place of the conversation.
 *  Back (or Escape) returns to the conversation. */
export function HistoryView({ items, current, world = "all", worlds = [], now, onReplay, onDelete, onClear, onNew, onClose }:
  { items: HistoryItem[]; current: string | null; world?: string; worlds?: World[]; now?: Date;
    onReplay: (id: string) => void; onDelete: (id: string) => void; onClear: () => void; onNew: () => void; onClose: () => void }) {
  const [query, setQuery] = useState("");
  const [confirming, setConfirming] = useState(false);
  const root = useRef<HTMLElement>(null);
  const shown = useMemo(() => filterHistory(items, query), [items, query]);
  const groups = useMemo(() => groupHistory(shown, now ?? new Date()), [shown, now]);
  const mac = isMac();
  // A badge only for an entry from a different world than the one selected now.
  const worldName = (w?: string) => (!w || w === world ? null : w === "all" ? HISTORY.allWorlds : worlds.find((x) => String(x.id) === w)?.name ?? null);
  useEffect(() => { if (items.length === 0) setConfirming(false); }, [items.length]);
  useEffect(() => { root.current?.querySelector<HTMLElement>(".hist-back")?.focus(); }, []);
  const onKeyDown = (e: React.KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } };
  return (
    <section ref={root} id="history-panel" className="hist" aria-label={HISTORY.title} onKeyDown={onKeyDown}>
      <div className="hist-head">
        <button className="tbtn hist-back" type="button" onClick={onClose}>{"\u2190 "}{HISTORY.back}</button>
        <h2>{HISTORY.title}</h2>
      </div>
      <button className="btn-new" type="button" title={HISTORY.newQuestionHint} onClick={onNew}>{HISTORY.newQuestion}</button>
      <div className="hist-hint" title={HISTORY.quickHintLabel(mac)}><span>{QUICK.title}</span><kbd className="kbd" aria-label={HISTORY.quickHintLabel(mac)}>{HISTORY.quickHint(mac)}</kbd></div>
      {items.length > 0 && (
        <input type="search" className="hist-search" aria-label={HISTORY.search} placeholder={HISTORY.searchPlaceholder} autoComplete="off"
          value={query} onChange={(e) => setQuery(e.target.value)} />
      )}
      <div className="hist-list">
        {items.length === 0 && <p className="hint">{HISTORY.empty}</p>}
        {items.length > 0 && groups.length === 0 && <p className="hint" role="status">{HISTORY.noMatch(query.trim())}</p>}
        {groups.map((g) => (
          <section key={g.key} aria-label={HISTORY.groups[g.key]}>
            <h3>{HISTORY.groups[g.key]}</h3>
            <ul>
              {g.items.map((h) => {
                const world = worldName(h.world);
                const metaId = `hist-meta-${h.id}`;
                return (
                  <li key={h.id} className={h.id === current ? "cur" : undefined}>
                    <button className="hist-item" type="button" title={h.question} aria-label={h.question} aria-describedby={metaId}
                      aria-current={h.id === current ? "true" : undefined} onClick={() => onReplay(h.id)}>
                      <span className="hist-q">{h.question}</span>
                      <span className="hist-meta" id={metaId}>
                        {timeLabel(h.askedAt, now ?? new Date()) && <span className="mono">{timeLabel(h.askedAt, now ?? new Date())}</span>}
                        {world && <span className="hist-badge">{world}</span>}
                        {isDeep(h) && <span className="hist-deep" role="img" aria-label={HISTORY.deep} title={HISTORY.deep}><DeepIcon /></span>}
                      </span>
                    </button>
                    <button className="hist-del" type="button" aria-label={HISTORY.delete(h.question)} title={HISTORY.delete(h.question)} onClick={() => onDelete(h.id)}>{HISTORY.deleteShort}</button>
                  </li>
                );
              })}
            </ul>
          </section>
        ))}
      </div>
      {items.length > 0 && (
        <div className="hist-foot">
          {confirming ? (
            <div role="group" aria-label={HISTORY.clearConfirmLabel} className="hist-confirm">
              <p>{HISTORY.clearConfirm(items.length)}</p>
              <div className="row-end">
                <button className="tbtn" type="button" onClick={() => setConfirming(false)}>{HISTORY.clearNo}</button>
                <button className="tbtn danger" type="button" autoFocus onClick={() => { setConfirming(false); onClear(); }}>{HISTORY.clearYes}</button>
              </div>
            </div>
          ) : <button className="linkbtn" type="button" onClick={() => setConfirming(true)}>{HISTORY.clear}</button>}
        </div>
      )}
    </section>
  );
}

function DeepIcon() {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
      <path d="M2 4h12M2 8h9M2 12h6" />
    </svg>
  );
}

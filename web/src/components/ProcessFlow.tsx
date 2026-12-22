import "./offer.css";
import { useCallback, useEffect, useState } from "react";
import { api, isError } from "../api";
import { LIBRARY, OFFER, ONBOARD } from "../messages";
import type { OfferBook } from "../offer";
import { isMulti } from "../routing";
import type { Prefs, ProcessEstimate } from "../types";
import { LocalModelSettings } from "./LocalModelSettings";
import { ProviderSetup } from "./ProviderSetup";

/** Setting a book up, inside a dialog: connect a model if there is none to use, see what it takes, start. With no
 *  book, or one already set up, it only connects the model. The reader stays where they were. */
export function ProcessFlow({ book, onClose, onStarted }:
  { book: OfferBook | null; onClose: () => void; onStarted: (book: OfferBook) => void }) {
  const [prefs, setPrefs] = useState<Prefs | null>(null);
  const [problem, setProblem] = useState("");
  const load = useCallback(async () => {
    const r = await api.prefs();
    if (isError(r)) setProblem(r.error.message || LIBRARY.startFailed); else setPrefs(r);
    return isError(r) ? null : r;
  }, []);
  useEffect(() => { void load(); }, [load]);
  const toProcess = book && !book.processed ? book : null;
  const ready = prefs?.provider === "ready";
  // Connected, and nothing to process: done.
  useEffect(() => { if (ready && !toProcess) onClose(); }, [ready, toProcess, onClose]);

  if (problem) return <p className="hint" role="alert">{problem}</p>;
  if (!prefs) return <p className="hint" role="status">{OFFER.checking}</p>;
  if (ready) return toProcess ? <Estimate book={toProcess} asked={prefs.asked} onClose={onClose} onStarted={onStarted} /> : null;
  if (isMulti())
    return <ProviderSetup reason={prefs.provider === "invalid" ? "invalid" : "missing"} onDone={() => void load()}
      doneLabel={toProcess ? ONBOARD.continue : undefined} />;
  return <LocalProvider prefs={prefs} onContinue={load} />;
}

// Local mode keeps its models in Settings and lore.toml: the same local-model form, then look again.
function LocalProvider({ prefs, onContinue }: { prefs: Prefs; onContinue: () => Promise<Prefs | null> }) {
  const [still, setStill] = useState(false);
  const off = prefs.provider === "unreachable";
  return (
    <div className="flow-body">
      {off ? <p role="alert">{OFFER.unreachable(prefs.server, prefs.address ?? "")}</p> : <p>{OFFER.localLead}</p>}
      <LocalModelSettings />
      {still && !off && <p className="hint" role="alert">{OFFER.localMissing}</p>}
      <div className="row-end">
        <button className="tbtn primary" type="button"
          onClick={() => void onContinue().then((p) => setStill(p?.provider !== "ready"))}>{OFFER.localContinue}</button>
      </div>
    </div>
  );
}

function estimateText(e: ProcessEstimate): string {
  const time = LIBRARY.duration(e.seconds ?? 0).replace(/^~/, "");
  if (e.mode === "local") return OFFER.local(time);
  if (e.mode === "free" && e.per_day) return OFFER.free(e.requests ?? 0, time, e.per_day);
  return OFFER.paid(e.requests ?? 0, time, e.estimated_cost_usd);
}

function Estimate({ book, asked, onClose, onStarted }:
  { book: OfferBook; asked: boolean; onClose: () => void; onStarted: (book: OfferBook) => void }) {
  const [estimate, setEstimate] = useState<ProcessEstimate | "failed" | null>(null);
  const [future, setFuture] = useState(false);
  const [starting, setStarting] = useState(false);
  const [problem, setProblem] = useState("");
  useEffect(() => {
    let live = true;
    api.estimate(book.id).then((r) => { if (live) setEstimate(isError(r) ? "failed" : r); });
    return () => { live = false; };
  }, [book.id]);
  const start = async () => {
    setStarting(true); setProblem("");
    // Asked once: the answer is kept, so later books follow it (Settings, Reading changes it).
    if (!asked) await api.setAutoProcess(future);
    const r = await api.continueBook(book.id);
    if (isError(r)) { setStarting(false); setProblem(r.error.message || LIBRARY.startFailed); return; }
    onStarted(book);
    onClose();
  };
  return (
    <div className="flow-body">
      <p><strong>{book.title}</strong></p>
      <p role="status">{estimate === null ? OFFER.checking : estimate === "failed" ? OFFER.estimateFailed : estimateText(estimate)}</p>
      {!asked && (
        <label className="flow-check"><input type="checkbox" checked={future} onChange={(e) => setFuture(e.target.checked)} />{OFFER.future}</label>
      )}
      {problem && <p className="hint" role="alert">{problem}</p>}
      <div className="row-end">
        <button className="tbtn" type="button" onClick={onClose}>{OFFER.cancel}</button>
        <button className="tbtn primary" type="button" disabled={starting || estimate === null} onClick={() => void start()}>
          {starting ? OFFER.starting : OFFER.start}</button>
      </div>
    </div>
  );
}

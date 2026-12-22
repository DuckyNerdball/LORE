import "./offer.css";
import { useEffect, useState } from "react";
import { openAddBook } from "../addBook";
import { api, isError } from "../api";
import { LIBPAGE, LIBRARY } from "../messages";

/** "Try the sample book": put it in the library, in a world of its own. */
export function SampleButton({ onAdded, lead = true }: { onAdded: () => void; lead?: boolean }) {
  const [adding, setAdding] = useState(false);
  const [problem, setProblem] = useState("");
  const add = async () => {
    setAdding(true); setProblem("");
    const r = await api.addSample();
    setAdding(false);
    if (isError(r)) setProblem(r.error.message || LIBRARY.sampleFailed); else onAdded();
  };
  return (
    <div className="lib-sample">
      {lead && <p className="hint">{LIBRARY.sampleLead}</p>}
      <button className="tbtn" type="button" disabled={adding} onClick={() => void add()}>{adding ? LIBRARY.addingSample : LIBRARY.addSample}</button>
      {problem && <p className="hint" role="alert">{problem}</p>}
    </div>
  );
}

/** A library with no books (Read and the Library show the same): add one, pick a free classic, or try the sample. */
export function EmptyShelf({ sample = false, onSampleAdded, className = "" }:
  { sample?: boolean; onSampleAdded: () => void; className?: string }) {
  const [classics, setClassics] = useState(false);
  useEffect(() => {
    let live = true;
    // A failed read only leaves the free-classics entry out.
    void Promise.resolve().then(() => api.classics()).then((r) => { if (live && r && !isError(r) && r.enabled) setClassics(true); }).catch(() => {});
    return () => { live = false; };
  }, []);
  return (
    <div className={`shelf-empty ${className}`.trim()}>
      <h2>{LIBPAGE.emptyTitle}</h2>
      <p>{LIBPAGE.emptyLead}</p>
      <div className="row-start">
        <button className="tbtn primary" type="button" onClick={() => openAddBook()}>{LIBPAGE.add}</button>
        {classics && <button className="tbtn" type="button" onClick={() => openAddBook("classics")}>{LIBPAGE.emptyFreeButton}</button>}
      </div>
      {classics && <p className="hint">{LIBPAGE.emptyFree}</p>}
      {sample && <SampleButton onAdded={onSampleAdded} />}
    </div>
  );
}

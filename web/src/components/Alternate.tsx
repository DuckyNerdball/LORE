import type { AlternateReading } from "../types";
import { ALTERNATE } from "../messages";

// The other reading of a question whose book title is also a name in the story: how it was answered, and a button
// that asks it the other way as the chat's next question. The server's label is "<how it was answered> · <the
// other way>"; the second half is the button.
export function Alternate({ alternate, onAsk, busy = false }:
  { alternate: AlternateReading; onAsk: (question: string) => void; busy?: boolean }) {
  const cut = alternate.label.indexOf(ALTERNATE.separator);
  const said = cut >= 0 ? alternate.label.slice(0, cut) : "";
  const offer = cut >= 0 ? alternate.label.slice(cut + ALTERNATE.separator.length) : alternate.label;
  return (
    <p className="alternate-note" role="note" aria-label={ALTERNATE.noteLabel}>
      {said && <span>{said} · </span>}
      <button className="linkbtn" type="button" disabled={busy} title={alternate.question}
        onClick={() => onAsk(alternate.question)}>{offer}</button>
    </p>
  );
}

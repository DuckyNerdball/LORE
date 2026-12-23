import "./offer.css";
import { OFFER } from "../messages";

/** A book just set up: say so, and offer to ask about it. */
export function ReadyToast({ title, onAsk, onClose }: { title: string; onAsk: () => void; onClose: () => void }) {
  return (
    <div className="ready-toast" role="status">
      <span>{OFFER.ready(title)}</span>
      <button className="tbtn primary" type="button" onClick={onAsk}>{OFFER.readyAsk}</button>
      <button className="tbtn" type="button" onClick={onClose}>{OFFER.readyDismiss}</button>
    </div>
  );
}

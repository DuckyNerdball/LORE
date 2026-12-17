import type { Mode } from "../readerStore";
import { SHELL } from "../messages";

/** Explore | Read: two radio-like buttons (a toggle group); the arrow keys move between them. */
export function ModeSwitch({ mode, onChange }: { mode: Mode; onChange: (m: Mode) => void }) {
  const items: { id: Mode; label: string; hint: string }[] = [
    { id: "explore", label: SHELL.explore, hint: SHELL.exploreHint },
    { id: "read", label: SHELL.read, hint: SHELL.readHint },
  ];
  return (
    <div className="mode-switch" role="radiogroup" aria-label={SHELL.modeLabel}
      onKeyDown={(e) => {
        if (e.key === "ArrowLeft" || e.key === "ArrowRight" || e.key === "ArrowUp" || e.key === "ArrowDown") {
          e.preventDefault();
          const next: Mode = mode === "explore" ? "read" : "explore";
          onChange(next);
          requestAnimationFrame(() => document.getElementById(`mode-${next}`)?.focus());
        }
      }}>
      {items.map((m) => (
        <button key={m.id} id={`mode-${m.id}`} type="button" role="radio" aria-checked={mode === m.id} title={m.hint}
          tabIndex={mode === m.id ? 0 : -1} className={mode === m.id ? "on" : undefined} onClick={() => onChange(m.id)}>{m.label}</button>
      ))}
    </div>
  );
}

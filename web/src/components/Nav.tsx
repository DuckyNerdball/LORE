import { useEffect, useRef, type ReactNode } from "react";
import { AUTH, SETTINGS, SHELL } from "../messages";
import type { Mode } from "../readerStore";
import { openSettings } from "../settings";
import { Icon, type IconName } from "./icons";
import { SETTINGS_BUTTON_ID } from "./SettingsDialog";
import { signOut } from "./settings/AccountTab";

interface Item { id: string; icon: IconName; label: string; hint?: string; current?: boolean; run: () => void }

/** The app's navigation, one component in two shapes: a slim rail of icons on a wide screen, and a drawer from the left
 *  everywhere else (a phone; the reader, which keeps the whole page for the text). The drawer closes on Escape, on a tap
 *  outside it and on choosing anything. `children` are extra read-only lines (the quota), shown in the drawer. */
export function Nav({ variant, open = false, onClose = () => {}, mode, onMode, onLibrary, onAdd, multi, children }:
  { variant: "rail" | "drawer"; open?: boolean; onClose?: () => void; mode?: Mode; onMode?: (m: Mode) => void;
    onLibrary: () => void; onAdd: () => void; multi: boolean; children?: ReactNode }) {
  const root = useRef<HTMLElement>(null);
  const drawer = variant === "drawer";
  const shown = !drawer || open;
  useEffect(() => {
    if (!drawer || !open) return;
    root.current?.querySelector<HTMLElement>("button")?.focus();
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [drawer, open, onClose]);
  if (!shown) return null;
  const go = (f: () => void) => () => { if (drawer) onClose(); f(); };
  const top: Item[] = [
    ...(mode && onMode ? [
      { id: "explore", icon: "explore", label: SHELL.explore, hint: SHELL.exploreHint, current: mode === "explore", run: () => onMode("explore") },
      { id: "read", icon: "read", label: SHELL.read, hint: SHELL.readHint, current: mode === "read", run: () => onMode("read") }] as Item[] : []),
    { id: "library", icon: "library", label: SHELL.library, run: onLibrary },
    { id: "add", icon: "add", label: SHELL.addBook, run: onAdd },
  ];
  const bottom: Item[] = [
    { id: "settings", icon: "gear", label: SETTINGS.open, run: () => openSettings() },
    ...(multi ? [{ id: "out", icon: "out", label: AUTH.signOut, run: signOut } as Item] : []),
  ];
  const row = (i: Item) => (
    <button key={i.id} type="button" className={`nav-item${i.current ? " on" : ""}`} title={i.hint ?? i.label} aria-current={i.current ? "page" : undefined}
      id={i.id === "settings" && !drawer ? SETTINGS_BUTTON_ID : undefined} onClick={go(i.run)}>
      <Icon name={i.icon} size={20} /><span>{i.label}</span>
    </button>
  );
  const nav = (
    <nav ref={root} className={`nav ${variant}`} aria-label={SHELL.navLabel}>
      {top.map(row)}
      <span className="grow" />
      {bottom.map(row)}
      {drawer && children}
    </nav>
  );
  return drawer ? <><div className="nav-backdrop" onMouseDown={onClose} />{nav}</> : nav;
}

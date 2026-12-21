import { useEffect, useRef, type ReactNode } from "react";
import { AUTH, SETTINGS, SHELL } from "../messages";
import type { Mode } from "../readerStore";
import { openSettings } from "../settings";
import type { NavState } from "../useNav";
import { Icon, type IconName } from "./icons";
import { signOut } from "./settings/AccountTab";

interface Item { id: string; icon: IconName; label: string; hint?: string; current?: boolean; run: () => void }

/** The app's side navigation, the same in every view and on every screen: a drawer that slides over the page (which
 *  does not move), with icons, labels and a close button. It closes on its button, Escape, a tap outside it and on
 *  choosing anything. `children` are extra read-only lines (the quota). */
export function Nav({ nav, mode, onMode, library = false, onLibrary, onAdd, multi, children }:
  { nav: NavState; mode?: Mode; onMode?: (m: Mode) => void; library?: boolean; onLibrary: () => void; onAdd: () => void; multi: boolean; children?: ReactNode }) {
  const { open, setOpen } = nav;
  const root = useRef<HTMLElement>(null);
  const close = () => setOpen(false);
  useEffect(() => {
    if (!open) return;
    root.current?.querySelector<HTMLElement>("button")?.focus();
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [open, setOpen]);
  if (!open) return null;
  const go = (f: () => void) => () => { close(); f(); };
  const top: Item[] = [
    ...(mode && onMode ? [
      { id: "explore", icon: "explore", label: SHELL.explore, hint: SHELL.exploreHint, current: !library && mode === "explore", run: () => onMode("explore") },
      { id: "read", icon: "read", label: SHELL.read, hint: SHELL.readHint, current: !library && mode === "read", run: () => onMode("read") }] as Item[] : []),
    { id: "library", icon: "library", label: SHELL.library, current: library, run: onLibrary },
    { id: "add", icon: "add", label: SHELL.addBook, run: onAdd },
  ];
  const bottom: Item[] = [
    { id: "settings", icon: "gear", label: SETTINGS.open, run: () => openSettings() },
    ...(multi ? [{ id: "out", icon: "out", label: AUTH.signOut, run: signOut } as Item] : []),
  ];
  const row = (i: Item) => (
    <button key={i.id} type="button" className={`nav-item${i.current ? " on" : ""}`} title={i.hint ?? i.label} aria-current={i.current ? "page" : undefined} onClick={go(i.run)}>
      <Icon name={i.icon} size={20} /><span>{i.label}</span>
    </button>
  );
  const sheet = (
    <nav ref={root} className="nav" aria-label={SHELL.navLabel}>
      <button type="button" className="nav-close" aria-label={SHELL.navClose} title={SHELL.navClose} onClick={close}><Icon name="close" size={18} /></button>
      {top.map(row)}
      <span className="grow" />
      {bottom.map(row)}
      {children}
    </nav>
  );
  return <><div className="nav-backdrop" onMouseDown={close} />{sheet}</>;
}

import { useEffect, useRef, type ReactNode } from "react";
import { AUTH, SETTINGS, SHELL } from "../messages";
import type { Mode } from "../readerStore";
import { openSettings } from "../settings";
import type { NavState } from "../useNav";
import { Icon, type IconName } from "./icons";
import { signOut } from "./settings/AccountTab";

interface Item { id: string; icon: IconName; label: string; hint?: string; current?: boolean; run: () => void }

/** The app's side navigation, the same in every view: icons with labels and a close button. On a wide screen it docks
 *  beside the content (which makes room for it) and stays open while the reader works; on a phone it is a drawer over
 *  the page that closes on Escape, on a tap outside it and on choosing anything. `children` are extra read-only lines
 *  (the quota). */
export function Nav({ nav, mode, onMode, onLibrary, onAdd, multi, children }:
  { nav: NavState; mode?: Mode; onMode?: (m: Mode) => void; onLibrary: () => void; onAdd: () => void; multi: boolean; children?: ReactNode }) {
  const { open, docked, setOpen } = nav;
  const root = useRef<HTMLElement>(null);
  const close = () => setOpen(false);
  useEffect(() => {
    if (docked || !open) return;
    root.current?.querySelector<HTMLElement>("button")?.focus();
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [docked, open, setOpen]);
  if (!open) return null;
  const go = (f: () => void) => () => { if (!docked) close(); f(); };
  const top: Item[] = [
    ...(mode && onMode ? [
      { id: "explore", icon: "explore", label: SHELL.explore, hint: SHELL.exploreHint, current: mode === "explore", run: () => { nav.carryTo("explore"); onMode("explore"); } },
      { id: "read", icon: "read", label: SHELL.read, hint: SHELL.readHint, current: mode === "read", run: () => { nav.carryTo("read"); onMode("read"); } }] as Item[] : []),
    { id: "library", icon: "library", label: SHELL.library, run: onLibrary },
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
    <nav ref={root} className={`nav ${docked ? "docked" : "overlay"}`} aria-label={SHELL.navLabel}>
      <button type="button" className="nav-close" aria-label={SHELL.navClose} title={SHELL.navClose} onClick={close}><Icon name="close" size={18} /></button>
      {top.map(row)}
      <span className="grow" />
      {bottom.map(row)}
      {!docked && children}
    </nav>
  );
  return docked ? sheet : <><div className="nav-backdrop" onMouseDown={close} />{sheet}</>;
}

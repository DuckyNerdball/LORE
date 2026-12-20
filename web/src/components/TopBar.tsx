import { useEffect, useState } from "react";
import { api, isError } from "../api";
import { SHELL } from "../messages";
import { SETTINGS_BUTTON_ID } from "./SettingsDialog";
import type { Mode } from "../readerStore";
import type { Book, Quota, World } from "../types";
import { AddBookDialog } from "./AddBookDialog";
import { Nav } from "./Nav";
import { Icon } from "./icons";
import { LibraryPanel } from "./LibraryPanel";
import { ScopeMenu } from "./ScopeMenu";
import { SettingsDialog } from "./SettingsDialog";
import { QuotaChip } from "./QuotaChip";
import { SampleNotice } from "./SampleNotice";
import { isMulti } from "../routing";
import type { Depth } from "../types";

export function TopBar({ books, hiddenBooks, onBooksChange, showInternals, refreshKey, worlds = [], world = "all", onWorldChange = () => {}, onLibraryChange, onPositionChange, onLimited, libraryKey = 0,
  depth, onDepth, onShowInternals, mode, onMode, chatOpen, onToggleChat, readBook = null, rail = true }:
  { books: Book[]; hiddenBooks: Set<string>; onBooksChange: (s: Set<string>) => void; showInternals: boolean; refreshKey: number;
    worlds?: World[]; world?: string; onWorldChange?: (w: string) => void; onLibraryChange?: () => void; onPositionChange?: () => void;
    onLimited?: (limited: boolean) => void; libraryKey?: number;
    depth?: Depth; onDepth?: (d: Depth) => void; onShowInternals?: (on: boolean) => void;
    readBook?: string | null; rail?: boolean; mode?: Mode; onMode?: (m: Mode) => void; chatOpen?: boolean; onToggleChat?: () => void }) {
  const multi = isMulti();
  const [adding, setAdding] = useState(false);
  const [library, setLibrary] = useState(false);
  // Without the rail (a phone, or the reader) the navigation is a drawer the menu button opens.
  const [drawer, setDrawer] = useState(false);
  // The book the Library opens at (just uploaded): it is scrolled to and watched until its processing shows.
  const [focusBook, setFocusBook] = useState<string | null>(null);
  const [quota, setQuota] = useState<Quota | null>(null);
  useEffect(() => { api.quota().then((q) => { if (!isError(q)) setQuota(q); }); }, [refreshKey]);
  return (
    <>
    <header>
      {!rail && (
        <button className="tbtn icon" type="button" id={SETTINGS_BUTTON_ID} aria-label={SHELL.navOpen} aria-haspopup="dialog" aria-expanded={drawer}
          onClick={() => setDrawer(true)}><Icon name="menu" /></button>
      )}
      <span className="mark"><LoreMark /><span className="word">LORE</span></span>
      <span className="spacer" />
      <ScopeMenu books={books} hiddenBooks={hiddenBooks} onBooksChange={onBooksChange} worlds={worlds} world={world} onWorldChange={onWorldChange}
        focusBook={readBook} refreshKey={libraryKey} onPositionChange={onPositionChange} onLimited={onLimited} />
      {onToggleChat && (
        <button className="tbtn" type="button" aria-label={SHELL.chat} aria-pressed={chatOpen} aria-keyshortcuts="Control+\ Meta+\"
          title={SHELL.chatToggleHint(Boolean(chatOpen))} onClick={onToggleChat}><Icon name="chat" size={16} /><span className="lbl">{SHELL.chat}</span></button>
      )}
      <SettingsDialog worlds={worlds} world={world} onWorldChange={onWorldChange} depth={depth} onDepth={onDepth}
        showInternals={showInternals} onShowInternals={onShowInternals}
        onPositionSynced={() => { onLibraryChange?.(); onPositionChange?.(); }} />
      <LibraryPanel open={library} onClose={() => { setLibrary(false); setFocusBook(null); }} showInternals={showInternals} onChange={onLibraryChange} focusBook={focusBook} />
      {multi && <SampleNotice refreshKey={libraryKey} onAdd={() => setAdding(true)} />}
      <AddBookDialog open={adding} onClose={() => setAdding(false)} worlds={worlds} multi={multi}
        onUploaded={() => onLibraryChange?.()}
        onOpenBook={(id) => { setAdding(false); setFocusBook(id); setLibrary(true); }} />
    </header>
    <Nav variant={rail ? "rail" : "drawer"} open={drawer} onClose={() => setDrawer(false)} mode={mode} onMode={onMode} multi={multi}
      onLibrary={() => { setFocusBook(null); setLibrary(true); }} onAdd={() => setAdding(true)}>
      <QuotaChip quota={quota} showInternals={showInternals} />
    </Nav>
    </>
  );
}

// The LORE mark: an open book whose spine fans out into a small graph, one node
// glowing. Colours come from the theme, so it follows the chosen theme.
function LoreMark() {
  return (
    <svg className="mark-icon" width="26" height="26" viewBox="0 0 64 64" aria-hidden="true">
      <path d="M32 56 C24 51 14 50 6 52 V30 C14 28 24 29 32 34 C40 29 50 28 58 30 V52 C50 50 40 51 32 56 Z" fill="none" stroke="var(--accent)" strokeWidth="3.4" strokeLinejoin="round" />
      <path d="M32 34 V56" stroke="var(--accent)" strokeWidth="3.4" />
      <path d="M32 30 L16 14 M32 30 L32 8 M32 30 L48 14 M16 14 L32 8 L48 14" fill="none" stroke="var(--accent)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
      <circle cx="32" cy="30" r="3.2" fill="var(--accent)" />
      <circle cx="16" cy="14" r="3.4" fill="var(--accent)" />
      <circle cx="32" cy="8" r="3.8" fill="var(--glow)" />
      <circle cx="48" cy="14" r="3.4" fill="var(--accent)" />
    </svg>
  );
}

import { useEffect, useState } from "react";
import { api, isError } from "../api";
import { HISTORY, LIBRARY, SHELL } from "../messages";
import { ModeSwitch } from "./ModeSwitch";
import type { Mode } from "../readerStore";
import type { Book, Quota, World } from "../types";
import { AddBookDialog } from "./AddBookDialog";
import { LibraryPanel } from "./LibraryPanel";
import { BooksDropdown } from "./BooksDropdown";
import { QuotaChip } from "./QuotaChip";
import { SampleNotice } from "./SampleNotice";
import { ReadingProgress } from "./ReadingProgress";
import { WorldSelector } from "./WorldSelector";
import { AccountMenu } from "./AccountMenu";
import { SETTINGS_BUTTON_ID, SettingsDialog } from "./SettingsDialog";
import { SETTINGS } from "../messages";
import { isMulti } from "../routing";
import { openSettings } from "../settings";
import type { Depth, Me } from "../types";

export function TopBar({ books, hiddenBooks, onBooksChange, showInternals, refreshKey, worlds = [], world = "all", onWorldChange = () => {}, onLibraryChange, onPositionChange, onLimited, libraryKey = 0, historyOpen = false, onToggleHistory,
  depth, onDepth, onShowInternals, me = null, mode, onMode, chatOpen, onToggleChat, readBook = null }:
  { books: Book[]; hiddenBooks: Set<string>; onBooksChange: (s: Set<string>) => void; showInternals: boolean; refreshKey: number;
    worlds?: World[]; world?: string; onWorldChange?: (w: string) => void; onLibraryChange?: () => void; onPositionChange?: () => void;
    onLimited?: (limited: boolean) => void; libraryKey?: number;
    historyOpen?: boolean; onToggleHistory?: () => void; depth?: Depth; onDepth?: (d: Depth) => void; onShowInternals?: (on: boolean) => void; me?: Me | null;
    readBook?: string | null; mode?: Mode; onMode?: (m: Mode) => void; chatOpen?: boolean; onToggleChat?: () => void }) {
  const multi = isMulti();
  const [adding, setAdding] = useState(false);
  const [library, setLibrary] = useState(false);
  // Narrow screens: the tools fold into a menu under the bar.
  const [menu, setMenu] = useState(false);
  // The book the Library opens at (just uploaded): it is scrolled to and watched until its processing shows.
  const [focusBook, setFocusBook] = useState<string | null>(null);
  const [quota, setQuota] = useState<Quota | null>(null);
  useEffect(() => { api.quota().then((q) => { if (!isError(q)) setQuota(q); }); }, [refreshKey]);
  return (
    <header className={menu ? "menu-open" : undefined}>
      {onToggleHistory && (
        <button className="tbtn hist-btn" type="button" aria-label={HISTORY.open} aria-expanded={historyOpen} aria-controls="history-panel" title={HISTORY.toggleLabel(historyOpen)} onClick={onToggleHistory}>
          <span className="lbl">{HISTORY.open}</span><span className="ico" aria-hidden="true">{"\u2630"}</span>
        </button>
      )}
      <span className="mark"><LoreMark />LORE<small>Reader</small></span>
      {mode && onMode && <ModeSwitch mode={mode} onChange={onMode} />}
      <span className="spacer" />
      {onToggleChat && (
        <button className="tbtn chat-m" type="button" aria-pressed={chatOpen} title={SHELL.chatToggleHint(Boolean(chatOpen))} onClick={onToggleChat}>{SHELL.chat}</button>
      )}
      <button className="tbtn menu-m" type="button" aria-label={SHELL.menu} aria-expanded={menu} aria-controls="top-tools" onClick={() => setMenu((o) => !o)}>{"\u22ef"}</button>
      <div className="tools" id="top-tools" onClickCapture={(e) => { if ((e.target as HTMLElement).closest(".closes-menu")) setMenu(false); }}>
        <WorldSelector worlds={worlds} world={world} onChange={onWorldChange} />
        <ReadingProgress focusBook={readBook} world={world} worlds={worlds} refreshKey={libraryKey} onChange={onPositionChange} onLimited={onLimited} />
        <BooksDropdown books={books} hiddenBooks={hiddenBooks} onChange={onBooksChange} onOpenLibrary={() => setLibrary(true)} />
        <button className="tbtn closes-menu" type="button" onClick={() => { setFocusBook(null); setLibrary(true); }}>{LIBRARY.open}</button>
        <button className="tbtn primary closes-menu" type="button" onClick={() => setAdding(true)}>+ Add book</button>
        {onToggleChat && (
          <button className="tbtn chat-d" type="button" aria-pressed={chatOpen} aria-keyshortcuts="Control+\ Meta+\" title={SHELL.chatToggleHint(Boolean(chatOpen))}
            onClick={onToggleChat}>{SHELL.chat}</button>
        )}
        <QuotaChip quota={quota} showInternals={showInternals} />
        <button id={SETTINGS_BUTTON_ID} className="tbtn icon closes-menu" type="button" aria-label={SETTINGS.open} aria-haspopup="dialog"
          onClick={() => openSettings()}>⚙</button>
        {multi && <AccountMenu me={me?.user ?? null} />}
      </div>
      <SettingsDialog worlds={worlds} world={world} onWorldChange={onWorldChange} depth={depth} onDepth={onDepth}
        showInternals={showInternals} onShowInternals={onShowInternals}
        onPositionSynced={() => { onLibraryChange?.(); onPositionChange?.(); }} />
      <LibraryPanel open={library} onClose={() => { setLibrary(false); setFocusBook(null); }} showInternals={showInternals} onChange={onLibraryChange} focusBook={focusBook} />
      {multi && <SampleNotice refreshKey={libraryKey} onAdd={() => setAdding(true)} />}
      <AddBookDialog open={adding} onClose={() => setAdding(false)} worlds={worlds} multi={multi}
        onUploaded={() => onLibraryChange?.()}
        onOpenBook={(id) => { setAdding(false); setFocusBook(id); setLibrary(true); }} />
    </header>
  );
}

// The LORE mark: an open book whose spine fans out into a small graph, one node
// glowing. Colours come from the theme, so it follows the chosen theme.
function LoreMark() {
  return (
    <svg className="mark-icon" viewBox="0 0 64 64" aria-hidden="true">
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

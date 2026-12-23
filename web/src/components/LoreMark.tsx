/** The LORE mark: an open book with its graph rising from it. */
export function LoreMark() {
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

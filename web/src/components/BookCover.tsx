import { useState } from "react";
import { LIBPAGE } from "../messages";

// A colour taken from the title, so the same book's card always looks the same.
const hue = (s: string) => { let h = 0; for (const c of s) h = (h * 31 + c.charCodeAt(0)) % 360; return h; };
const initials = (title: string) => title.replace(/^(the|a|an)\s+/i, "").split(/\s+/).filter((w) => /^[\p{L}\p{N}]/u.test(w))
  .slice(0, 3).map((w) => [...w][0].toUpperCase()).join("");

/** The book's own cover, from its EPUB; for a book without one, a coloured spine with its initials (the title is
 *  written beside it, so it is not repeated here). */
export function BookCover({ id, title }: { id: string; title: string }) {
  const [missing, setMissing] = useState(false);
  if (!missing) {
    return <img className="cover" src={`/api/books/${encodeURIComponent(id)}/cover`} alt={LIBPAGE.coverLabel(title)} loading="lazy" onError={() => setMissing(true)} />;
  }
  const h = hue(title);
  return (
    <div className="cover plain" role="img" aria-label={LIBPAGE.coverLabel(title)}
      style={{ background: `linear-gradient(155deg, hsl(${h} 34% 38%), hsl(${(h + 24) % 360} 38% 22%))` }}>
      <span aria-hidden="true">{initials(title)}</span>
    </div>
  );
}

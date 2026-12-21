import { LIBPAGE } from "../messages";

// The server has no cover images (nothing extracts them yet), so a book gets a title card: a colour taken from its title,
// so the same book always looks the same, with its title and author in the book face.
const hue = (s: string) => { let h = 0; for (const c of s) h = (h * 31 + c.charCodeAt(0)) % 360; return h; };

export function BookCover({ title, author }: { title: string; author: string | null }) {
  const h = hue(title);
  return (
    <div className="cover" role="img" aria-label={LIBPAGE.coverLabel(title)}
      style={{ background: `linear-gradient(155deg, hsl(${h} 34% 38%), hsl(${(h + 24) % 360} 38% 22%))` }}>
      <span className="cover-title" aria-hidden="true">{title}</span>
      {author && <span className="cover-author" aria-hidden="true">{author}</span>}
    </div>
  );
}

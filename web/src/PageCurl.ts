// The page curl: a page turning like paper. Two layers and a back face, all moved by clip-path and transform only.
//   under: the real page strip, shifted so the page being revealed shows (nothing is scrolled, nothing reflows)
//   front: a snapshot of the turning page, taken once when the gesture starts, clipped to the part not yet turned
//   back:  the underside of the turned part, plain paper, clipped to the mirror image of that part
// Every frame is a fold line: the perpendicular bisector of the page's corner `A` and the finger `P`. The part of the
// page beyond it folds over to the other side of the line.

export interface Pt { x: number; y: number }
export type Poly = Pt[];

export interface Fold {
  mid: Pt;       // a point on the fold line
  u: Pt;         // unit vector across it, pointing to the folded side
  front: Poly;   // the page's part still lying flat
  revealed: Poly; // the part of the page the fold has left, where what is beneath shows
  back: Poly;    // the underside of the folded part, mirrored onto the flat side
}

/** The part of a convex polygon on one side of the line through `m`: where (X - m) . u is >= 0 (or <= 0 when `flip`). */
export function clipHalf(poly: Poly, m: Pt, u: Pt, flip = false): Poly {
  const side = (p: Pt) => ((p.x - m.x) * u.x + (p.y - m.y) * u.y) * (flip ? -1 : 1);
  const out: Poly = [];
  poly.forEach((p, i) => {
    const q = poly[(i + 1) % poly.length], sp = side(p), sq = side(q);
    if (sp >= 0) out.push(p);
    if ((sp >= 0) !== (sq >= 0)) { const t = sp / (sp - sq); out.push({ x: p.x + (q.x - p.x) * t, y: p.y + (q.y - p.y) * t }); }
  });
  return out;
}

/** The fold of a `w` x `h` page whose corner `a` has been pulled to `p`. No fold while they are together. */
export function foldGeometry(a: Pt, p: Pt, w: number, h: number): Fold {
  const rect: Poly = [{ x: 0, y: 0 }, { x: w, y: 0 }, { x: w, y: h }, { x: 0, y: h }];
  const d = Math.hypot(a.x - p.x, a.y - p.y);
  const mid = { x: (a.x + p.x) / 2, y: (a.y + p.y) / 2 };
  if (d < 1) return { mid, u: { x: 1, y: 0 }, front: rect, revealed: [], back: [] };
  const u = { x: (a.x - p.x) / d, y: (a.y - p.y) / d };
  const reflect = (q: Pt): Pt => { const s = (q.x - mid.x) * u.x + (q.y - mid.y) * u.y; return { x: q.x - 2 * s * u.x, y: q.y - 2 * s * u.y }; };
  const folded = clipHalf(rect, mid, u);
  return { mid, u, front: clipHalf(rect, mid, u, true), revealed: folded, back: folded.map(reflect) };
}

const path = (poly: Poly) => (poly.length > 2 ? `polygon(${poly.map((q) => `${q.x.toFixed(1)}px ${q.y.toFixed(1)}px`).join(",")})` : "polygon(0 0,0 0,0 0)");
const div = (cls: string, parent: HTMLElement) => { const e = document.createElement("div"); e.className = cls; parent.appendChild(e); return e; };

/** One page turn on screen: built when a gesture starts, driven with `fold`, removed with `destroy`.
 *  `dir` 1 turns the current page away to reveal the next; -1 brings the previous page back over the current one. */
export class PageCurl {
  readonly w: number;
  readonly h: number;
  private box: HTMLElement;
  private shadow: HTMLElement; private shadowEdge: HTMLElement;
  private front: HTMLElement;
  private back: HTMLElement; private backEdge: HTMLElement;
  private strip: HTMLElement | null;

  constructor(wrap: HTMLElement, clip: HTMLElement, readonly dir: 1 | -1, step: number) {
    this.w = clip.clientWidth; this.h = clip.clientHeight;
    this.strip = clip.firstElementChild as HTMLElement | null;
    const snapshot = clip.cloneNode(true) as HTMLElement;   // once per gesture
    snapshot.querySelectorAll("[id]").forEach((e) => e.removeAttribute("id"));
    snapshot.setAttribute("aria-hidden", "true");
    this.box = document.createElement("div");
    this.box.className = "page-curl";
    Object.assign(this.box.style, { left: `${clip.offsetLeft}px`, top: `${clip.offsetTop}px`, width: `${this.w}px`, height: `${this.h}px` });
    this.shadow = div("curl-shadow", this.box); this.shadowEdge = div("curl-edge", this.shadow);
    this.front = div("curl-front", this.box); this.front.appendChild(snapshot);
    this.back = div("curl-back", this.box); this.backEdge = div("curl-edge", this.back);
    const long = `${2 * Math.hypot(this.w, this.h)}px`;
    this.shadowEdge.style.height = long; this.backEdge.style.height = long;
    wrap.appendChild(this.box);
    snapshot.scrollLeft = clip.scrollLeft - (dir < 0 ? step : 0);   // the page that turns: the current one, or the previous
    if (dir > 0 && this.strip) { this.strip.style.willChange = "transform"; this.strip.style.transform = `translate3d(${-step}px,0,0)`; }   // under it: the next
  }

  /** Where the finger must be, for `progress` (0 flat ... 1 turned) of the way through the turn, with the finger's own
   *  sideways wobble `dy`. The corner being pulled is the bottom outer one, so the fold is a diagonal, as a hand makes it. */
  finger(progress: number, dy = 0): Pt {
    const p = this.dir > 0 ? progress : 1 - progress;
    return { x: this.w - 2 * this.w * p, y: this.h + dy - this.h * 0.3 * Math.min(1, Math.sin(Math.PI * Math.min(1, p)) * 1.2) };
  }

  fold(progress: number, dy = 0) {
    const f = foldGeometry({ x: this.w, y: this.h }, this.finger(progress, dy), this.w, this.h);
    this.front.style.clipPath = path(f.front);
    this.shadow.style.clipPath = path(f.revealed);
    this.back.style.clipPath = path(f.back);
    const angle = Math.atan2(f.u.y, f.u.x);
    const at = (turns: number) => `translate3d(${f.mid.x}px,${f.mid.y}px,0) rotate(${angle + turns}rad) translateY(-50%)`;
    this.shadowEdge.style.transform = at(0);          // a shadow on what is beneath, fading away from the fold
    this.backEdge.style.transform = at(Math.PI);      // the underside, dark at the fold and lighter away from it
  }

  destroy() {
    this.box.remove();
    if (this.strip) { this.strip.style.transform = ""; this.strip.style.willChange = ""; }
  }
}

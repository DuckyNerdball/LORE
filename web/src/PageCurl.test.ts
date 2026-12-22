import { clipHalf, foldGeometry, type Poly } from "./PageCurl";

const area = (p: Poly) => Math.abs(p.reduce((s, q, i) => { const r = p[(i + 1) % p.length]; return s + (q.x * r.y - r.x * q.y); }, 0)) / 2;
const W = 400, H = 600, A = { x: W, y: H };

test("no fold while the corner is where it started: the whole page lies flat", () => {
  const f = foldGeometry(A, A, W, H);
  expect(area(f.front)).toBe(W * H);
  expect(f.revealed).toEqual([]);
  expect(f.back).toEqual([]);
});

test("the fold is the perpendicular bisector of the corner and the finger, and the page is split between flat and folded", () => {
  const P = { x: 100, y: 500 };
  const f = foldGeometry(A, P, W, H);
  expect(f.mid).toEqual({ x: 250, y: 550 });
  expect(Math.hypot(f.u.x, f.u.y)).toBeCloseTo(1);
  for (const q of [...f.front.filter((x) => Math.abs((x.x - f.mid.x) * f.u.x + (x.y - f.mid.y) * f.u.y) < 1e-6)]) expect(q).toBeDefined();
  expect(area(f.front) + area(f.revealed)).toBeCloseTo(W * H);                       // every part of the page is flat or folded
  expect(area(f.back)).toBeCloseTo(area(f.revealed));                                // folding mirrors the part, it keeps its size
  expect(f.revealed.every((q) => (q.x - f.mid.x) * f.u.x + (q.y - f.mid.y) * f.u.y >= -1e-6)).toBe(true);
});

test("the more the corner is pulled across, the more of the page is turned; all of it, when the corner has crossed the page", () => {
  const turned = (x: number) => area(foldGeometry(A, { x, y: H - 60 }, W, H).revealed) / (W * H);
  expect(turned(300)).toBeLessThan(turned(100));
  expect(turned(100)).toBeLessThan(turned(-200));
  expect(turned(-W)).toBeGreaterThan(0.9);
});

test("a polygon clipped by a half-plane keeps the right side", () => {
  const sq: Poly = [{ x: 0, y: 0 }, { x: 10, y: 0 }, { x: 10, y: 10 }, { x: 0, y: 10 }];
  expect(area(clipHalf(sq, { x: 4, y: 0 }, { x: 1, y: 0 }))).toBe(60);
  expect(area(clipHalf(sq, { x: 4, y: 0 }, { x: 1, y: 0 }, true))).toBe(40);
});

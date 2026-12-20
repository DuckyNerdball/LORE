// Touch page turning for the reader's Pages mode: a swipe the page follows (it completes past 30% of the width or on a
// flick, else snaps back), a tap on the left or right third that plays the same turn, and a tap in the middle for the
// chrome. Only transforms are animated: the content strip slides under the clip, so the next page is already there, and
// a soft shade rides the seam. The real turn (the scroll position, the saved place) happens once, when the slide ends.
import { useEffect, useRef, type RefObject } from "react";

const DRAG_PX = 10;       // movement before a touch is a swipe, not a tap
const TAP_MS = 350;       // longer than this is a press (a text selection), not a tap
const COMPLETE = 0.3;     // the share of the width a slow swipe must cover
const FLICK = 0.5;        // px per ms that completes a short swipe
const SLIDE_MS = 260;

export const coarsePointer = () => typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia("(pointer: coarse)").matches;
const reducedMotion = () => typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

export interface PageTurn {
  /** Turns the page for real (the reader's own `turn`). */
  turn: (dir: 1 | -1) => void;
  /** Whether there is a page that way. */
  can: (dir: 1 | -1) => boolean;
  /** One page's travel in px (page plus gap). */
  step: (clip: HTMLElement) => number;
  /** A tap in the middle third. */
  onMiddle: () => void;
  /** Slide the page (follow the finger); off: a swipe or tap just turns. */
  animate: boolean;
}

/** `root` holds the Pages view (its `.pages-wrap` is re-made now and then, so the listeners sit on the stable parent). */
export function usePageTurn(root: RefObject<HTMLElement | null>, enabled: boolean, opts: PageTurn) {
  const o = useRef(opts);
  o.current = opts;
  useEffect(() => {
    const el = root.current;
    if (!enabled || !el) return;
    const wrap = () => el.querySelector<HTMLElement>(".pages-wrap");
    const clip = () => el.querySelector<HTMLElement>(".pages-clip");
    const strip = () => clip()?.firstElementChild as HTMLElement | null;
    const shadeOf = () => {
      const w = wrap();
      let s = w?.querySelector<HTMLElement>(".turn-shade") ?? null;
      if (w && !s) { s = document.createElement("div"); s.className = "turn-shade"; w.appendChild(s); }
      return s ?? document.createElement("div");
    };
    let down: { x: number; y: number; t: number; id: number } | null = null;
    let drag = false, busy = false, swallow = false;
    const slide = (dx: number, dir: 1 | -1, ms: number) => {
      const s = strip(), c = clip(), shade = shadeOf();
      if (!s || !c) return;
      s.style.willChange = "transform";
      s.style.transition = ms ? `transform ${ms}ms cubic-bezier(.22,.61,.36,1)` : "none";
      s.style.transform = dx ? `translate3d(${dx}px,0,0)` : "";
      const seam = dir > 0 ? c.clientWidth + dx : dx;   // where the turning page's edge is, from the clip's left
      shade.style.transition = s.style.transition.replace("transform", "opacity");
      shade.style.opacity = dx ? "1" : "0";
      shade.style.transform = `translate3d(${c.offsetLeft + seam - 14}px,0,0)`;
    };
    const settle = (dir: 1 | -1, complete: boolean, from: number) => {
      const s = strip(), c = clip(), shade = shadeOf();
      if (!s || !c) return;
      const target = complete ? -dir * o.current.step(c) : 0;
      busy = true;
      let done = false;
      const end = () => {
        if (done) return;
        done = true; busy = false;
        s.removeEventListener("transitionend", end);
        s.style.transition = ""; s.style.transform = ""; s.style.willChange = ""; shade.style.opacity = "0"; shade.style.transition = "";
        if (complete) o.current.turn(dir);   // same task: no frame shows the strip jump back
      };
      if (!o.current.animate || reducedMotion() || from === target) { end(); return; }
      s.addEventListener("transitionend", end);
      window.setTimeout(end, SLIDE_MS + 80);
      requestAnimationFrame(() => slide(target, dir, SLIDE_MS));
    };
    const onDown = (e: PointerEvent) => {
      if (e.pointerType === "mouse" || !e.isPrimary || busy || !(e.target as Element).closest?.(".pages-wrap")) return;
      down = { x: e.clientX, y: e.clientY, t: e.timeStamp, id: e.pointerId };
      drag = false; swallow = false;
    };
    const onMove = (e: PointerEvent) => {
      if (!down || e.pointerId !== down.id) return;
      const dx = e.clientX - down.x, dy = e.clientY - down.y;
      if (!drag) {
        if (Math.abs(dx) < DRAG_PX || Math.abs(dx) < Math.abs(dy) * 1.2) return;
        drag = true; swallow = true;
        document.getSelection()?.removeAllRanges();
        try { el.setPointerCapture(e.pointerId); } catch { /* not capturable */ }
      }
      if (!o.current.animate || reducedMotion()) return;
      const dir: 1 | -1 = dx < 0 ? 1 : -1;
      slide(o.current.can(dir) ? dx : dx * 0.25, dir, 0);   // no page that way: it only gives a little
    };
    const onUp = (e: PointerEvent) => {
      const d = down; down = null;
      if (!d || e.pointerId !== d.id) return;
      const c = clip(); if (!c) return;
      const dx = e.clientX - d.x, dy = e.clientY - d.y, dt = Math.max(1, e.timeStamp - d.t);
      if (drag) {
        drag = false;
        const dir: 1 | -1 = dx < 0 ? 1 : -1;
        const fast = Math.abs(dx) / dt > FLICK && Math.abs(dx) > 24;
        settle(dir, o.current.can(dir) && (Math.abs(dx) > c.clientWidth * COMPLETE || fast), o.current.can(dir) ? dx : dx * 0.25);
        return;
      }
      if (Math.abs(dx) > DRAG_PX || Math.abs(dy) > DRAG_PX || dt > TAP_MS) return;   // a press: the text selection's
      const s = document.getSelection();
      if (s && !s.isCollapsed) return;
      swallow = true;
      const r = (wrap() ?? el).getBoundingClientRect(), at = (e.clientX - r.left) / r.width;
      if (at > 1 / 3 && at < 2 / 3) { o.current.onMiddle(); return; }
      const dir: 1 | -1 = at >= 2 / 3 ? 1 : -1;
      if (o.current.can(dir)) settle(dir, true, 0);
    };
    const onCancel = () => { if (drag) settle(1, false, 1); down = null; drag = false; };
    // The click a tap or swipe ends with is not a tap on a sentence.
    const onClick = (e: MouseEvent) => { if (swallow) { swallow = false; e.stopPropagation(); e.preventDefault(); } };
    el.addEventListener("pointerdown", onDown);
    el.addEventListener("pointermove", onMove);
    el.addEventListener("pointerup", onUp);
    el.addEventListener("pointercancel", onCancel);
    el.addEventListener("click", onClick, true);
    return () => {
      el.removeEventListener("pointerdown", onDown); el.removeEventListener("pointermove", onMove);
      el.removeEventListener("pointerup", onUp); el.removeEventListener("pointercancel", onCancel);
      el.removeEventListener("click", onClick, true);
      wrap()?.querySelector(".turn-shade")?.remove();
      const s = strip(); if (s) { s.style.transition = ""; s.style.transform = ""; }
    };
  }, [root, enabled]);
}

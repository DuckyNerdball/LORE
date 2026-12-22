// Touch page turning for the reader's Pages mode: a swipe the page curls with (the fold follows the finger; it completes
// past 30% of the width or on a flick, else the page uncurls), a tap on the left or right third that plays the same turn,
// and a tap in the middle for the chrome. The curl itself is PageCurl. The real turn (the scroll position, the saved
// place) happens once, when the curl ends.
import { useEffect, useRef, type RefObject } from "react";
import { PageCurl } from "./PageCurl";

const DRAG_PX = 10;       // movement before a touch is a swipe, not a tap
const TAP_MS = 350;       // longer than this is a press (a text selection), not a tap
const COMPLETE = 0.3;     // the share of the width a slow swipe must cover
const FLICK = 0.5;        // px per ms that completes a short swipe
const CURL_MS = 300;
const CLICK_MS = 400;     // a tap's click comes within this; later, the flag is stale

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
  /** Curl the page (follow the finger); off: a swipe or tap just turns. */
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
    const animated = () => o.current.animate && !reducedMotion();
    let down: { x: number; y: number; t: number; id: number } | null = null;
    let drag = false, busy = false, swallow = false;
    let curl: PageCurl | null = null, progress = 0, wobble = 0, frame = 0;
    const start = (dir: 1 | -1) => {
      const w = wrap(), c = clip();
      if (!w || !c) return false;
      curl = new PageCurl(w, c, dir, o.current.step(c));
      progress = 0; wobble = 0;
      curl.fold(0);
      return true;
    };
    const stop = () => { cancelAnimationFrame(frame); curl?.destroy(); curl = null; };
    // Run the curl on to its end (turned, or flat again), then do the real turn.
    const settle = (dir: 1 | -1, complete: boolean) => {
      const from = progress, to = complete ? 1 : 0, t0 = performance.now();
      busy = true;
      const done = () => { stop(); busy = false; if (complete) o.current.turn(dir); };   // same task: no frame shows a jump
      const run = () => {
        const k = Math.min(1, (performance.now() - t0) / (CURL_MS * Math.max(0.35, Math.abs(to - from))));
        progress = from + (to - from) * (1 - (1 - k) ** 3);
        curl?.fold(progress, wobble * (1 - k));
        if (k < 1) frame = requestAnimationFrame(run); else done();
      };
      if (!curl) { done(); return; }
      frame = requestAnimationFrame(run);
    };
    let release = 0;
    // The click a tap or swipe ends with comes straight after its pointerup; one that does not (a mouse click, a tap the
    // browser did not click for) must not be eaten later.
    const swallowOnce = () => { swallow = true; window.clearTimeout(release); release = window.setTimeout(() => { swallow = false; }, CLICK_MS); };
    const onDown = (e: PointerEvent) => {
      swallow = false; window.clearTimeout(release);
      if (e.pointerType === "mouse" || !e.isPrimary || busy || !(e.target as Element).closest?.(".pages-wrap")) return;
      down = { x: e.clientX, y: e.clientY, t: e.timeStamp, id: e.pointerId };
      drag = false;
    };
    const onMove = (e: PointerEvent) => {
      if (!down || e.pointerId !== down.id) return;
      const dx = e.clientX - down.x, dy = e.clientY - down.y;
      if (!drag) {
        if (Math.abs(dx) < DRAG_PX || Math.abs(dx) < Math.abs(dy) * 1.2) return;
        drag = true; swallowOnce();
        document.getSelection()?.removeAllRanges();
        try { el.setPointerCapture(e.pointerId); } catch { /* not capturable */ }
        const dir: 1 | -1 = dx < 0 ? 1 : -1;
        if (animated() && o.current.can(dir)) start(dir);
      }
      if (!curl) return;
      progress = Math.max(0, Math.min(1, (-curl.dir * dx) / curl.w));
      wobble = dy * 0.5;
      curl.fold(progress, wobble);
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
        const complete = o.current.can(dir) && (Math.abs(dx) > c.clientWidth * COMPLETE || fast);
        if (curl) settle(curl.dir, complete); else if (complete) o.current.turn(dir);
        return;
      }
      if (Math.abs(dx) > DRAG_PX || Math.abs(dy) > DRAG_PX || dt > TAP_MS) return;   // a press: the text selection's
      const s = document.getSelection();
      if (s && !s.isCollapsed) return;
      swallowOnce();
      const r = (wrap() ?? el).getBoundingClientRect(), at = (e.clientX - r.left) / r.width;
      if (at > 1 / 3 && at < 2 / 3) { o.current.onMiddle(); return; }
      const dir: 1 | -1 = at >= 2 / 3 ? 1 : -1;
      if (!o.current.can(dir)) return;
      if (animated() && start(dir)) settle(dir, true); else o.current.turn(dir);
    };
    const onCancel = () => { if (drag && curl) settle(curl.dir, false); down = null; drag = false; };
    // The click a tap or swipe ends with is not a tap on a sentence.
    const onClick = (e: MouseEvent) => { if (swallow) { swallow = false; window.clearTimeout(release); e.stopPropagation(); e.preventDefault(); } };
    el.addEventListener("pointerdown", onDown);
    el.addEventListener("pointermove", onMove);
    el.addEventListener("pointerup", onUp);
    el.addEventListener("pointercancel", onCancel);
    el.addEventListener("click", onClick, true);
    return () => {
      el.removeEventListener("pointerdown", onDown); el.removeEventListener("pointermove", onMove);
      el.removeEventListener("pointerup", onUp); el.removeEventListener("pointercancel", onCancel);
      el.removeEventListener("click", onClick, true);
      window.clearTimeout(release);
      stop();
    };
  }, [root, enabled]);
}

import { fireEvent, render } from "@testing-library/react";
import { useRef } from "react";
import { usePageTurn } from "./usePageTurn";

const turn = vi.fn();
function Host({ onSentence }: { onSentence: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  usePageTurn(ref, true, { turn, can: () => true, step: () => 100, onMiddle: () => {}, animate: false });
  return <div ref={ref} data-testid="root"><div className="pages-clip"><div className="pages-wrap"><span data-testid="sentence" onClick={onSentence}>A sentence.</span></div></div></div>;
}

// jsdom has no PointerEvent: the fields the handling reads are put on a plain event.
const pointer = (el: Element, type: string, kind: string, x = 10, y = 10, id = 1) =>
  fireEvent(el, Object.defineProperties(new Event(type, { bubbles: true }), Object.fromEntries(
    Object.entries({ pointerType: kind, isPrimary: true, pointerId: id, clientX: x, clientY: y, timeStamp: 0 }).map(([k, value]) => [k, { value }]))));
const touch = (el: Element, x: number) => { pointer(el, "pointerdown", "touch", x); pointer(el, "pointerup", "touch", x); };

beforeEach(() => {
  turn.mockReset(); vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  Element.prototype.getBoundingClientRect = () => ({ left: 0, top: 0, right: 300, bottom: 400, width: 300, height: 400, x: 0, y: 0, toJSON: () => ({}) });
});
afterEach(() => vi.useRealTimers());

test("the click a tap ends with is eaten", () => {
  const onSentence = vi.fn();
  const { getByTestId } = render(<Host onSentence={onSentence} />);
  touch(getByTestId("sentence"), 290);        // right third: turns the page
  expect(turn).toHaveBeenCalledWith(1);
  fireEvent.click(getByTestId("sentence"));
  expect(onSentence).not.toHaveBeenCalled();
});

test("a tap with no click after it does not eat the next mouse click", () => {
  const onSentence = vi.fn();
  const { getByTestId } = render(<Host onSentence={onSentence} />);
  touch(getByTestId("sentence"), 290);
  pointer(getByTestId("sentence"), "pointerdown", "mouse", 5, 5, 2);   // a mouse does not reset on its own
  fireEvent.click(getByTestId("sentence"));
  expect(onSentence).toHaveBeenCalledTimes(1);
});

test("a stale flag is gone shortly after the pointer goes up", () => {
  const onSentence = vi.fn();
  const { getByTestId } = render(<Host onSentence={onSentence} />);
  touch(getByTestId("sentence"), 290);
  vi.advanceTimersByTime(1000);
  fireEvent.click(getByTestId("sentence"));
  expect(onSentence).toHaveBeenCalledTimes(1);
});

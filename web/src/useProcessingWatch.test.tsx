import { renderHook } from "@testing-library/react";
import { useProcessingWatch } from "./useProcessingWatch";
import type { LibraryBook, LibraryStatus } from "./types";

const status = (book: Partial<LibraryBook>) => ({ books: [{ id: "a", title: "Dracula", ...book } as LibraryBook] }) as LibraryStatus;

test("a book seen being set up is reported ready once, when it is done", () => {
  const onReady = vi.fn();
  const { rerender } = renderHook(({ s }) => useProcessingWatch(s, true, onReady),
    { initialProps: { s: status({ status: "chunked", processing: true }) } });
  expect(onReady).not.toHaveBeenCalled();
  rerender({ s: status({ status: "graphed" }) });
  rerender({ s: status({ status: "graphed" }) });
  expect(onReady).toHaveBeenCalledTimes(1);
});

test("a book that was ready all along is not announced", () => {
  const onReady = vi.fn();
  renderHook(() => useProcessingWatch(status({ status: "graphed" }), true, onReady));
  expect(onReady).not.toHaveBeenCalled();
});

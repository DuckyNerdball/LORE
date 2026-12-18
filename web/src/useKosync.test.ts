import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "./api";
import { savePlace } from "./readerStore";
import { useKosync } from "./useKosync";

const linked = (seq: number, frac: number, timestamp: number | null = 2_000_000_000) =>
  ({ linked: true as const, seq, frac, percentage: 0.5, device: "Kobo", timestamp });

describe("KOReader sync in the reader", () => {
  beforeEach(() => { localStorage.clear(); vi.useRealTimers(); });
  afterEach(() => vi.restoreAllMocks());

  it("does nothing without a link for the book", async () => {
    const pull = vi.spyOn(api, "syncedPlace").mockResolvedValue({ linked: false });
    const push = vi.spyOn(api, "pushPlace").mockResolvedValue({ linked: false });
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const { result } = renderHook(() => useKosync("b1", { seq: 1, frac: 0.3 }));
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(pull).toHaveBeenCalledWith("b1");
    expect(result.current.remote).toBeNull();
    expect(push).not.toHaveBeenCalled();
  });

  it("goes straight to the server's place when nothing is remembered here", async () => {
    vi.spyOn(api, "syncedPlace").mockResolvedValue(linked(4, 0.2));
    const { result } = renderHook(() => useKosync("b1", null));
    await waitFor(() => expect(result.current.remote?.auto).toBe(true));
    expect(result.current.remote?.place).toMatchObject({ seq: 4, frac: 0.2, device: "Kobo" });
  });

  it("offers a newer place and keeps the reader's own until they answer", async () => {
    savePlace("b1", { seq: 1, scroll: 0.1 });
    vi.spyOn(Date, "now").mockReturnValue(1_000_000);  // saved long before the server's record
    savePlace("b1", { seq: 1, scroll: 0.1 });
    vi.spyOn(api, "syncedPlace").mockResolvedValue(linked(4, 0.2));
    const push = vi.spyOn(api, "pushPlace").mockResolvedValue({ linked: true });
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const { result } = renderHook(() => useKosync("b1", { seq: 1, frac: 0.1 }));
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    expect(result.current.remote?.auto).toBe(false);
    await act(async () => { await vi.advanceTimersByTimeAsync(6000); });
    expect(push).not.toHaveBeenCalled();
    act(() => result.current.keep());
    expect(result.current.remote).toBeNull();
  });

  it("pushes the place once the reader is still, and only when it has moved", async () => {
    savePlace("b1", { seq: 2, scroll: 0.5 });  // remembered here after the server's record (100)
    vi.spyOn(api, "syncedPlace").mockResolvedValue(linked(2, 0.5, 100));
    const push = vi.spyOn(api, "pushPlace").mockResolvedValue({ linked: true });
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const { rerender } = renderHook(({ at }) => useKosync("b1", at), { initialProps: { at: { seq: 2, frac: 0.5 } } });
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(push).not.toHaveBeenCalled();           // the same place as the server's
    rerender({ at: { seq: 3, frac: 0.2 } });
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(push).not.toHaveBeenCalled();           // not yet still
    await act(async () => { await vi.advanceTimersByTimeAsync(4000); });
    expect(push).toHaveBeenCalledTimes(1);
    expect(push).toHaveBeenCalledWith("b1", 3, 0.2);
  });
});

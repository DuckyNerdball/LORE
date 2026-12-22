import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "./api";
import { loadPlace, savePlace, saveSynced } from "./readerStore";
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
    expect(push).toHaveBeenCalledWith("b1", 3, 0.2, false);
  });

  it("compares with the server's own timestamp, not this browser's clock", async () => {
    vi.spyOn(Date, "now").mockReturnValue(1_000_000);   // this browser's clock is hours behind the sync server's
    savePlace("b1", { seq: 1, scroll: 0.1 });
    saveSynced("b1", 2_000_000_000);                    // the server stamped what this browser last sent
    vi.spyOn(api, "syncedPlace").mockResolvedValue(linked(4, 0.9, 2_000_000_000));   // the same record: nothing new
    const { result } = renderHook(() => useKosync("b1", { seq: 1, frac: 0.1 }));
    await act(async () => { await Promise.resolve(); });
    expect(result.current.remote).toBeNull();
    vi.restoreAllMocks();
    vi.spyOn(api, "syncedPlace").mockResolvedValue(linked(4, 0.9, 2_000_000_050));   // a later record from another device
    const again = renderHook(() => useKosync("b1", { seq: 1, frac: 0.1 }));
    await waitFor(() => expect(again.result.current.remote?.auto).toBe(false));
  });

  it("does not offer a place that is the reader's own, however new it is", async () => {
    savePlace("b1", { seq: 4, scroll: 0.21 });
    vi.spyOn(api, "syncedPlace").mockResolvedValue(linked(4, 0.2, 2_000_000_000));
    const { result } = renderHook(() => useKosync("b1", { seq: 4, frac: 0.21 }));
    await act(async () => { await Promise.resolve(); });
    expect(result.current.remote).toBeNull();
  });

  it("stores the server's timestamp of a push, so the next pull of it is not news", async () => {
    savePlace("b1", { seq: 2, scroll: 0.5 });
    vi.spyOn(api, "syncedPlace").mockResolvedValue(linked(2, 0.5, 100));
    vi.spyOn(api, "pushPlace").mockResolvedValue({ linked: true, pushed: true, timestamp: 300 });
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const { rerender } = renderHook(({ at }) => useKosync("b1", at), { initialProps: { at: { seq: 2, frac: 0.5 } } });
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    rerender({ at: { seq: 3, frac: 0.2 } });
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(loadPlace("b1")?.synced).toBe(300);
    savePlace("b1", { seq: 3, scroll: 0.2 });          // saving the place again keeps it
    expect(loadPlace("b1")?.synced).toBe(300);
  });

  it("sends the place that is still waiting when the reader leaves, and when the page is hidden", async () => {
    savePlace("b1", { seq: 2, scroll: 0.5 });
    vi.spyOn(api, "syncedPlace").mockResolvedValue(linked(2, 0.5, 100));
    const push = vi.spyOn(api, "pushPlace").mockResolvedValue({ linked: true, pushed: true, timestamp: 300 });
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const first = renderHook(({ at }) => useKosync("b1", at), { initialProps: { at: { seq: 2, frac: 0.5 } } });
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    first.rerender({ at: { seq: 3, frac: 0.2 } });
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });   // not yet still
    expect(push).not.toHaveBeenCalled();
    first.unmount();
    expect(push).toHaveBeenCalledWith("b1", 3, 0.2, false);

    push.mockClear();
    const second = renderHook(({ at }) => useKosync("b1", at), { initialProps: { at: { seq: 3, frac: 0.2 } } });
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    second.rerender({ at: { seq: 5, frac: 0.4 } });
    window.dispatchEvent(new Event("pagehide"));
    expect(push).toHaveBeenCalledWith("b1", 5, 0.4, true);
  });
});

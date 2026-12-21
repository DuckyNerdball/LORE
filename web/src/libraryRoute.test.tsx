import { act, render, screen } from "@testing-library/react";
import { closeLibrary, openLibrary, useIsLibrary, useLibraryQuery } from "./libraryRoute";

function Probe() {
  const [query, set] = useLibraryQuery();
  const inLibrary = useIsLibrary();
  return (
    <div>
      <span data-testid="in">{String(inLibrary)}</span>
      <span data-testid="q">{JSON.stringify([query.q, query.world, query.reading])}</span>
      <button onClick={() => set({ world: "3" })}>world</button>
      <button onClick={() => set({ q: "ab" }, true)}>type</button>
    </div>
  );
}

beforeEach(() => window.history.replaceState(null, "", "/"));

test("opening the page adds a history entry and the query is read from the address; closing leaves it", () => {
  render(<Probe />);
  expect(screen.getByTestId("in")).toHaveTextContent("false");
  const before = history.length;
  act(() => openLibrary({ world: "2", reading: ["reading"] }));
  expect(window.location.search).toBe("?view=library&world=2&reading=reading");
  expect(history.length).toBe(before + 1);
  expect(screen.getByTestId("in")).toHaveTextContent("true");
  expect(screen.getByTestId("q")).toHaveTextContent('["","2",["reading"]]');
  act(() => closeLibrary());
  expect(window.location.search).toBe("");
  expect(screen.getByTestId("in")).toHaveTextContent("false");
});

test("changing a filter adds an entry (Back undoes it); typing a search replaces the entry instead", async () => {
  render(<Probe />);
  act(() => openLibrary());
  const start = history.length;
  await act(async () => screen.getByText("world").click());
  expect(window.location.search).toBe("?view=library&world=3");
  expect(history.length).toBe(start + 1);
  await act(async () => screen.getByText("type").click());
  expect(window.location.search).toBe("?view=library&q=ab&world=3");
  expect(history.length).toBe(start + 1);
});

test("Back and Forward bring the filters back", async () => {
  render(<Probe />);
  act(() => openLibrary());
  await act(async () => screen.getByText("world").click());
  expect(screen.getByTestId("q")).toHaveTextContent('"3"');
  await act(async () => { history.back(); await new Promise((r) => setTimeout(r, 50)); });
  expect(window.location.search).toBe("?view=library");
  expect(screen.getByTestId("q")).toHaveTextContent('["","all",[]]');
});

test("the hash is left alone: the Settings popup keeps its place beside the page", () => {
  window.history.replaceState(null, "", "/#settings/account");
  act(() => openLibrary());
  expect(window.location.hash).toBe("#settings/account");
  expect(window.location.search).toBe("?view=library");
});

test("going to the address it is already at does nothing", () => {
  act(() => openLibrary());
  const n = history.length;
  act(() => openLibrary());
  expect(history.length).toBe(n);
});

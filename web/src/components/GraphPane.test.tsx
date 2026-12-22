import { render, waitFor } from "@testing-library/react";
import { askReducer, initialState } from "../askReducer";
import type { GraphView } from "../graphView";
import type { AskEvent, Edge } from "../types";
import { GraphPane } from "./GraphPane";
import { UI, UNSTARTED } from "../messages";
import { ReaderLinkContext } from "../readerLink";

const views: GraphView[] = [];
const entities = vi.fn((ids: string[], _world?: string) => Promise.resolve({ entities: ids.filter((i) => i === "x").map((id) => ({ id, name: "X", kind: "Place", books: ["b1"] })) }));
vi.mock("./GraphCanvas", () => ({ GraphCanvas: ({ view }: { view: GraphView }) => { views.push(view); return <div />; } }));
vi.mock("../api", () => ({
  api: { entities: (ids: string[], w?: string) => entities(ids, w) },
  isError: (x: unknown) => typeof x === "object" && x !== null && "error" in x,
}));

const edge = (s: string, o: string, chunk: string): Edge => ({ subject: s, predicate: "KNOWS", predicate_raw: "", object: o, evidence: "",
  confidence: 1, book_id: "b1", chapter_seq: 1, chunk_id: chunk, subject_id: s, object_id: o });
const events: AskEvent[] = [
  { type: "parts", t: 0, sub_questions: ["a"] },
  { type: "seeds", t: 0, part: 0, entities: [{ id: "h", name: "Hope", kind: "Character", books: ["b1"], score: 0 }] },
  { type: "edges", t: 0, part: 0, template: "neighbours", total: 2, edges: [edge("h", "x", "c1"), edge("h", "y", "c2")] },
];

test("node kinds the search did not carry are fetched once, in one batch, and applied", async () => {
  const state = events.reduce(askReducer, initialState("q"));
  const props = { hiddenBooks: new Set<string>(), hoverChunks: [], noBooks: false };
  const { rerender } = render(<GraphPane state={state} {...props} />);
  await waitFor(() => expect(views.at(-1)!.nodes.find((n) => n.id === "x")!.kind).toBe("Place"));
  rerender(<GraphPane state={state} {...props} hoverChunks={["c1"]} />);
  await new Promise((r) => setTimeout(r, 250));
  expect(entities).toHaveBeenCalledTimes(1);
  expect(entities.mock.calls[0][0].sort()).toEqual(["x", "y"]);
  expect(views.at(-1)!.nodes.find((n) => n.id === "y")!.kind).toBe("Other"); // unknown to the graph: stays Other
});

test("before any question the overview is drawn under the overview stage text", () => {
  const overview = { truncated: false, depth: 0, nodes: [{ id: "h", name: "Holmes", kind: "Character", books: ["b1"] },
    { id: "w", name: "Watson", kind: "Character", books: ["b1"] }],
    edges: [{ subject: "Holmes", subject_id: "h", object: "Watson", object_id: "w", count: 1, predicates: { KNOWS: 1 } }] };
  const props = { hiddenBooks: new Set<string>(), hoverChunks: [], noBooks: false };
  const { getByText, unmount } = render(<GraphPane state={initialState()} overview={overview} {...props} />);
  expect(getByText(UI.overviewStage)).toBeInTheDocument();
  expect(views.at(-1)!.nodes.map((n) => n.id)).toEqual(["h", "w"]);
  unmount();
  // A question replaces it.
  render(<GraphPane state={events.reduce(askReducer, initialState("q"))} overview={overview} {...props} />);
  expect(views.at(-1)!.nodes.some((n) => n.id === "w")).toBe(false);
});

test("with no overview the idle text and a hint show, never an error", () => {
  const { getByText } = render(<GraphPane state={initialState()} overview={null} hiddenBooks={new Set()} hoverChunks={[]} noBooks={false} />);
  expect(getByText(UI.graphIdle)).toBeInTheDocument();
  expect(getByText(UI.overviewHint)).toBeInTheDocument();
});

const A = { id: 1, name: "Alpha Saga" }, B = { id: 2, name: "Beta Realm" };

test("all-worlds: the overview's nodes carry their world and the legend names each world", () => {
  const overview = { truncated: false, depth: 0, edges: [], nodes: [
    { id: "a_zed", name: "Zed Quill", kind: "Character", books: ["a1"], world: A },
    { id: "b_zed", name: "Zed Quill", kind: "Character", books: ["b1"], world: B }] };
  const props = { hiddenBooks: new Set<string>(), hoverChunks: [], noBooks: false };
  const { getByRole } = render(<GraphPane state={initialState()} overview={overview} world="all" {...props} />);
  expect(views.at(-1)!.nodes.map((n) => n.world?.name)).toEqual(["Alpha Saga", "Beta Realm"]);
  const legend = getByRole("group", { name: "Worlds" });
  expect(legend).toHaveTextContent("Alpha Saga");
  expect(legend).toHaveTextContent("Beta Realm");
});

test("one world: no world legend", () => {
  const overview = { truncated: false, depth: 0, edges: [], nodes: [{ id: "a_zed", name: "Zed Quill", kind: "Character", books: ["a1"] }] };
  const props = { hiddenBooks: new Set<string>(), hoverChunks: [], noBooks: false };
  const { queryByRole } = render(<GraphPane state={initialState()} overview={overview} world="1" {...props} />);
  expect(queryByRole("group", { name: "Worlds" })).toBeNull();
});

test("the world is passed to the kind lookup", async () => {
  entities.mockClear();
  const state = events.reduce(askReducer, initialState("q"));
  render(<GraphPane state={state} hiddenBooks={new Set()} hoverChunks={[]} noBooks={false} world="2" />);
  await waitFor(() => expect(entities).toHaveBeenCalled());
  expect(entities.mock.calls[0][1]).toBe("2");
});

test("with only books still to be started, the empty graph says why and links to reading it", () => {
  const open = vi.fn();
  const books = [{ id: "b1", title: "Scarlet", author: null, status: "graphed", chunk_count: 1, entity_count: 3, not_started: true }];
  const { getByText, getByRole, queryByText } = render(<ReaderLinkContext.Provider value={open}>
    <GraphPane state={initialState()} overview={null} books={books} hiddenBooks={new Set()} hoverChunks={[]} noBooks={false} />
  </ReaderLinkContext.Provider>);
  expect(getByText(UNSTARTED.one, { exact: false })).toBeInTheDocument();
  expect(queryByText(UI.overviewHint)).toBeNull();
  getByRole("button", { name: UNSTARTED.start }).click();
  expect(open).toHaveBeenCalledWith({ bookId: "b1" });
});

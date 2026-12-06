import { fireEvent, render, screen } from "@testing-library/react";
import single from "../fixtures/single-part.json";
import { askReducer, initialState } from "../askReducer";
import { Alternate } from "./Alternate";
import { ChatPane } from "./ChatPane";
import { ALTERNATE } from "../messages";
import type { AskEvent } from "../types";

const toNamesake = { label: "Answered about the book · Ask about the Lord of Ashmere instead",
  question: "Tell me everything about the Lord of Ashmere" };

test("the label says how it was answered and the button asks the other reading", () => {
  const onAsk = vi.fn();
  render(<Alternate alternate={toNamesake} onAsk={onAsk} />);
  const note = screen.getByRole("note", { name: ALTERNATE.noteLabel });
  expect(note).toHaveTextContent("Answered about the book ·");
  fireEvent.click(screen.getByRole("button", { name: "Ask about the Lord of Ashmere instead" }));
  expect(onAsk).toHaveBeenCalledWith("Tell me everything about the Lord of Ashmere");
});

test("the button waits while another question is being answered", () => {
  render(<Alternate alternate={toNamesake} onAsk={vi.fn()} busy />);
  expect(screen.getByRole("button", { name: "Ask about the Lord of Ashmere instead" })).toBeDisabled();
});

test("a label with no separator is all button", () => {
  render(<Alternate alternate={{ label: "Recap the book instead", question: "Catch me up on X" }} onAsk={vi.fn()} />);
  expect(screen.getByRole("button", { name: "Recap the book instead" })).toBeInTheDocument();
});

const askWith = (events: AskEvent[]) => ({
  state: events.reduce(askReducer, initialState("q")), history: [], current: null, run: 1,
  ask: vi.fn(), replay: vi.fn(), retry: vi.fn(), clear: vi.fn(), depth: "auto" as const, setDepth: vi.fn(), busy: false });

test("an answer with an alternate offers it in the chat and asks it as the next question; one without does not", () => {
  const withAlt = (single as AskEvent[]).map((e) => e.type === "answer"
    ? { ...e, result: { ...e.result, alternate: toNamesake } } : e) as AskEvent[];
  const ask = askWith(withAlt);
  const { unmount } = render(<ChatPane ask={ask} showInternals onHoverChunks={() => {}} />);
  fireEvent.click(screen.getByRole("button", { name: "Ask about the Lord of Ashmere instead" }));
  expect(ask.ask).toHaveBeenCalledWith("Tell me everything about the Lord of Ashmere");
  unmount();
  render(<ChatPane ask={askWith(single as AskEvent[])} showInternals onHoverChunks={() => {}} />);
  expect(screen.queryByRole("note", { name: ALTERNATE.noteLabel })).toBeNull();
});

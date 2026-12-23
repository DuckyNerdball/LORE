import { render, screen } from "@testing-library/react";
import { StoryChaptersContext } from "../chapters";
import type { SearchResult } from "../types";
import { Claims } from "./Claims";
import { QuoteChip } from "./QuoteChip";

// Four sections of front matter: the story's first chapter is raw section 5.
const chapters = new Map([["b1", [5, 6]]]);
const titles = new Map([["b1", "A Study in Scarlet"]]);
const chip = (bookId: string, seq: number) => render(
  <StoryChaptersContext.Provider value={chapters}>
    <QuoteChip chunkId={`${bookId}:${seq}:0`} quote="q" bookId={bookId} chapter={seq} bookTitles={titles} />
  </StoryChaptersContext.Provider>);

test("a quote chip names the chapter as the reader counts it", () => {
  chip("b1", 5);
  expect(screen.getByRole("button", { name: "Open the passage from A Study in Scarlet, chapter 1" })).toHaveTextContent("A Study in Scarlet ch.1");
});

test.each([["front matter", "b1", 2], ["a book that isn't listed", "b2", 5]])("%s gets no chapter, never the raw number", (_what, bookId, seq) => {
  chip(bookId as string, seq as number);
  expect(screen.getByRole("button")).not.toHaveTextContent(/ch\./);
});

test("an answer's citations are numbered the same way", () => {
  const result = { claims: [{ text: "They met.", passage: 1, quote: "q" }],
    passages: [{ n: 1, chunk_id: "b1:6:0", book_id: "b1", book_title: "A Study in Scarlet", chapter_seq: 6, text: "q" }] } as unknown as SearchResult;
  render(<StoryChaptersContext.Provider value={chapters}><Claims result={result} onHoverChunks={() => {}} /></StoryChaptersContext.Provider>);
  expect(screen.getByRole("button")).toHaveTextContent("Study ch.2 · [1]");
});

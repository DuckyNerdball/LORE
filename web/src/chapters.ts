import { createContext, useCallback, useContext } from "react";
import type { Book } from "./types";

/** Each book's story chapters, as the raw section numbers (`chapter_seq`) that passages, beats and edges carry. */
export type StoryChapters = ReadonlyMap<string, readonly number[]>;

export const storyChaptersOf = (books: Book[]): StoryChapters =>
  new Map(books.map((b) => [b.id, b.story_chapters ?? []]));

/** Set by the app shell from the library. */
export const StoryChaptersContext = createContext<StoryChapters>(new Map());

/** The chapter as the reader counts it (front matter is not counted), from a raw section number. Null when the section
 *  is outside the story or the book isn't listed: name no chapter then, never the raw number. */
export function useChapterNumber(): (bookId: string, seq: number) => number | null {
  const chapters = useContext(StoryChaptersContext);
  return useCallback((bookId, seq) => {
    const i = chapters.get(bookId)?.indexOf(seq) ?? -1;
    return i < 0 ? null : i + 1;
  }, [chapters]);
}

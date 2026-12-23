import type { ReactNode } from "react";
import { StoryChaptersContext } from "../chapters";

/** A render wrapper for books without front matter: each one's raw section numbers are its chapter numbers. */
export function chaptersOf(...bookIds: string[]) {
  const seqs = Array.from({ length: 99 }, (_, i) => i + 1);
  const chapters = new Map(bookIds.map((id) => [id, seqs]));
  return ({ children }: { children: ReactNode }) =>
    <StoryChaptersContext.Provider value={chapters}>{children}</StoryChaptersContext.Provider>;
}

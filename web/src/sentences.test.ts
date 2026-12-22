import { splitSentences } from "./sentences";

test("splits at sentence ends, keeping every character", () => {
  const t = "He ran. “Stop!” she cried. Mr. Holmes smiled; Dr. Watson did not... Then it ended.";
  const s = splitSentences(t);
  expect(s.join("")).toBe(t);
  expect(s).toEqual(["He ran. ", "“Stop!” she cried. ", "Mr. Holmes smiled; Dr. Watson did not... ", "Then it ended."]);
  expect(splitSentences("one piece only")).toEqual(["one piece only"]);
});

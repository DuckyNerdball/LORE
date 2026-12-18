import { describe, expect, it } from "vitest";
import { bookPage, estimateCharsPerPage, pageAtFraction } from "./pageCount";

const order = [{ seq: 1, chars: 3000 }, { seq: 2, chars: 6000 }, { seq: 3, chars: 1000 }];

describe("estimated page numbers", () => {
  it("counts the whole book's pages and where the reader is in them", () => {
    expect(bookPage(order, 1, 0, 1000)).toEqual({ page: 1, pages: 10 });
    expect(bookPage(order, 2, 0.5, 1000)).toEqual({ page: 7, pages: 10 });
    expect(bookPage(order, 3, 0.99, 1000)).toEqual({ page: 10, pages: 10 });
  });
  it("says nothing without sizes or for a chapter the book lacks", () => {
    expect(bookPage([{ seq: 1 }], 1, 0, 1000)).toBeNull();
    expect(bookPage(order, 9, 0, 1000)).toBeNull();
  });
  it("holds fewer characters on a page at a bigger text size", () => {
    expect(estimateCharsPerPage(600, 800, 20)).toBeLessThan(estimateCharsPerPage(600, 800, 16));
  });
  it("finds the page of a fraction of the book", () => {
    expect(pageAtFraction(200, 0.5)).toBe(101);
    expect(pageAtFraction(200, 1)).toBe(200);
  });
});

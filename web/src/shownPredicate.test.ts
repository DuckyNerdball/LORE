import { describe, expect, it } from "vitest";
import { EXPLORE, shownPredicate } from "./messages";

describe("shownPredicate", () => {
  it("shows an uncategorized edge by its own extracted verb", () => {
    expect(shownPredicate("UNCATEGORIZED", "RESEMBLES")).toBe("RESEMBLES");
    expect(EXPLORE.edgeStatement("Ann Vole", "UNCATEGORIZED", "Bo Tarn", "RESEMBLES")).toBe("Ann Vole resembles Bo Tarn");
  });
  it("keeps a named predicate, and the catch-all when there is no verb", () => {
    expect(shownPredicate("LOVES", "ADORES")).toBe("LOVES");
    expect(shownPredicate("UNCATEGORIZED", "")).toBe("UNCATEGORIZED");
  });
});

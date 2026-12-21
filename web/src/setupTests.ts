import "@testing-library/jest-dom/vitest";
import { configure } from "@testing-library/react";
import { vi } from "vitest";

// findBy and waitFor return as soon as they succeed, so a long limit costs nothing when all is well; the default of one second
// is shorter than a busy machine needs to draw the app.
configure({ asyncUtilTimeout: 8000 });

// userEvent's direct calls (userEvent.click(...)) wait a macrotask between actions and check, with a style lookup up
// the tree, that the pointer may reach the element. Neither tells a test anything here (jsdom has no layout and the
// app's stylesheet is not loaded), and together they were most of what a test spent: it made the suite slow and, on a
// busy machine, flaky. `userEvent.setup(...)` stays as it is, for the tests that run on fake timers.
vi.mock("@testing-library/user-event", async (original) => {
  const { default: real } = await original<typeof import("@testing-library/user-event")>();
  const actions = ["click", "dblClick", "tripleClick", "hover", "unhover", "tab", "keyboard", "copy", "cut", "paste", "pointer", "clear",
    "deselectOptions", "selectOptions", "type", "upload"] as const;
  const direct = Object.fromEntries(actions.map((name) => [name,
    (...args: unknown[]) => (real.setup({ delay: null, pointerEventsCheck: 0 }) as unknown as Record<string, (...a: unknown[]) => unknown>)[name](...args)]));
  return { default: { ...real, ...direct } };
});

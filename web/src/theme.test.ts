import { applyTheme, loadTheme, saveTheme } from "./theme";

beforeEach(() => { localStorage.clear(); document.documentElement.removeAttribute("data-theme"); });

test("with nothing chosen the default is light, and applying it stores nothing", () => {
  expect(loadTheme()).toBe("light");
  applyTheme(loadTheme());
  expect(document.documentElement.dataset.theme).toBe("light");
  expect(localStorage.length).toBe(0);
});

test("a saved choice sets data-theme and persists under lore-theme-v3; System is saved as a choice too", () => {
  saveTheme("tokyo-night");
  expect(document.documentElement.dataset.theme).toBe("tokyo-night");
  expect(localStorage.getItem("lore-theme-v3")).toBe("tokyo-night");
  expect(loadTheme()).toBe("tokyo-night");
  saveTheme("system");
  expect(document.documentElement.dataset.theme).toBe("system");
  expect(loadTheme()).toBe("system");
});

test.each(["lore-theme-v2", "lore-theme"])("a real theme in %s carries over", (key) => {
  localStorage.setItem(key, "dark");
  expect(loadTheme()).toBe("dark");
  expect(localStorage.getItem("lore-theme-v3")).toBe("dark");
});

test("an old stored system was written on first visit, not chosen, so it becomes light", () => {
  localStorage.setItem("lore-theme-v2", "system");
  expect(loadTheme()).toBe("light");
  expect(localStorage.getItem("lore-theme-v3")).toBeNull();
});

test("an unknown id falls back to light; v3 wins over older keys", () => {
  localStorage.setItem("lore-theme-v3", "no-such-theme");
  expect(loadTheme()).toBe("light");
  localStorage.setItem("lore-theme-v3", "nord");
  localStorage.setItem("lore-theme-v2", "dark");
  expect(loadTheme()).toBe("nord");
  applyTheme("bogus");
  expect(document.documentElement.dataset.theme).toBe("light");
});

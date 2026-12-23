import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { TopBar } from "./TopBar";
import { useNav } from "../useNav";
import type { Mode } from "../readerStore";
import { typeInto } from "../testUtils";

vi.mock("../api", () => ({
  api: { quota: () => Promise.resolve({ error: { code: "x", message: "x" } }), mcp: () => Promise.resolve({ error: { code: "x", message: "x" } }),
    readingPosition: () => Promise.resolve({ error: { code: "x", message: "x" } }),
    books: () => Promise.resolve({ error: { code: "x", message: "x" } }), worlds: () => Promise.resolve({ error: { code: "x", message: "x" } }) },
  authApi: { me: () => Promise.resolve({ error: { code: "x", message: "x" } }), logout: () => Promise.resolve({ ok: true }),
    providers: () => Promise.resolve({ error: { code: "x", message: "x" } }) },
  nav: { to: () => {} },
  isError: (x: unknown) => typeof x === "object" && x !== null && "error" in x,
}));

const worlds = [
  { id: 1, name: "Alpha Saga", books: [{ id: "a1", title: "Alpha One", series: "Alpha Saga", series_index: 1 }] },
  { id: 2, name: "Beta Realm", books: [] },
];
const openNav = { open: true, setOpen: () => {} };
const bar = (extra = {}) => render(<TopBar books={[]} hiddenBooks={new Set()} onBooksChange={() => {}} showInternals={false} refreshKey={0}
  worlds={worlds} world="all" onWorldChange={() => {}} nav={openNav} {...extra} />);
beforeEach(() => { document.documentElement.removeAttribute("data-theme"); localStorage.clear(); window.history.replaceState(null, "", "/"); });

test("add dialog: zone focused on open, keyboard opens picker, Escape returns focus", async () => {
  bar();
  const add = screen.getByRole("button", { name: /Add book/ });
  await userEvent.click(add);
  const zone = screen.getByRole("button", { name: /Drop an EPUB or PDF/ });
  expect(zone).toHaveFocus();
  const input = document.getElementById("add-file") as HTMLInputElement;
  const click = vi.spyOn(input, "click");
  await userEvent.keyboard("{Enter}");
  expect(click).toHaveBeenCalled();
  await userEvent.keyboard("{Escape}");
  expect(add).toHaveFocus();
});

test("dialog shows a safely quoted command", async () => {
  bar();
  await userEvent.click(screen.getByRole("button", { name: /Add book/ }));
  const input = document.getElementById("add-file") as HTMLInputElement;
  await userEvent.upload(input, new File(["x"], "it's.epub"));
  await userEvent.type(screen.getByRole("textbox", { name: "New world name" }), "it's");
  expect(screen.getByText(`lore ingest 'it'\\''s.epub' --world 'it'\\''s'`)).toBeInTheDocument();
});

test("⚙ opens the Settings popup, whose Appearance tab sets the theme; Escape returns focus to ⚙", async () => {
  bar();
  expect(screen.queryByRole("button", { name: "Theme" })).toBeNull();  // the old dropdown is gone: themes live in Settings
  await userEvent.click(screen.getByRole("button", { name: "Settings" }));
  expect(screen.getByRole("dialog", { name: "Settings" })).toHaveAttribute("aria-modal", "true");
  await userEvent.click(screen.getByRole("tab", { name: "Appearance" }));
  await userEvent.click(screen.getByRole("radio", { name: /Neon/ }));
  expect(document.documentElement.dataset.theme).toBe("neon");
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByRole("button", { name: "Settings" })).toHaveFocus();
});

test("local mode has no Sign out; multi-user mode's navigation has Settings and Sign out", async () => {
  const local = bar();
  expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
  local.unmount();
  document.head.innerHTML = '<meta name="lore-multi" content="1">';
  try {
    render(<TopBar books={[]} hiddenBooks={new Set()} onBooksChange={() => {}} showInternals={false} refreshKey={0} nav={openNav} />);
    expect(screen.getByRole("button", { name: "Sign out" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Settings" }));
    expect(screen.getByRole("dialog", { name: "Settings" })).toBeInTheDocument();
  } finally {
    document.head.innerHTML = "";
    history.replaceState(null, "", window.location.pathname);
  }
});

test("the navigation names Explore, Read, Library, Add book and Settings, marks the current view and changes it", async () => {
  const onMode = vi.fn();
  bar({ mode: "explore", onMode });
  const nav = screen.getByRole("navigation", { name: "Main" });
  expect(within(nav).getAllByRole("button").map((b) => b.textContent)).toEqual(["", "Explore", "Read", "Library", "Add book", "Settings"]);
  expect(within(nav).getByRole("button", { name: "Explore" })).toHaveAttribute("aria-current", "page");
  await userEvent.click(within(nav).getByRole("button", { name: "Read" }));
  expect(onMode).toHaveBeenCalledWith("read");
});

// The app's own state for the navigation: the hook, with the view as a prop.
const Shell = ({ mode, onMode = () => {} }: { mode: Mode; onMode?: (m: Mode) => void }) => {
  const nav = useNav();
  return <TopBar books={[]} hiddenBooks={new Set()} onBooksChange={() => {}} showInternals={false} refreshKey={0} nav={nav} mode={mode} onMode={onMode} />;
};

test("the navigation is a drawer, closed at first: the menu button opens it; choosing, its close button, Escape or a tap outside close it", async () => {
  const onMode = vi.fn();
  const { container } = render(<Shell mode="read" onMode={onMode} />);
  expect(screen.queryByRole("navigation")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Menu" }));
  const nav = screen.getByRole("navigation", { name: "Main" });
  expect(document.querySelector(".nav-backdrop")).not.toBeNull();
  expect(within(nav).getByRole("button", { name: "Read" })).toHaveAttribute("aria-current", "page");
  await userEvent.click(within(nav).getByRole("button", { name: "Explore" }));
  expect(onMode).toHaveBeenCalledWith("explore");
  expect(screen.queryByRole("navigation")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Menu" }));
  await userEvent.click(within(screen.getByRole("navigation")).getByRole("button", { name: "Close menu" }));
  expect(screen.queryByRole("navigation")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Menu" }));
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("navigation")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Menu" }));
  await userEvent.pointer({ keys: "[MouseLeft]", target: container.ownerDocument.querySelector(".nav-backdrop") as Element });
  expect(screen.queryByRole("navigation")).toBeNull();
});

test("every icon in the bar has an explicit size", async () => {
  const { container } = bar({ mode: "explore", onMode: () => {}, onToggleChat: () => {} });
  const svgs = Array.from(container.querySelectorAll("svg"));
  expect(svgs.length).toBeGreaterThan(5);
  for (const s of svgs) { expect(s).toHaveAttribute("width"); expect(s).toHaveAttribute("height"); }
});

test("the world selector sits in the scope chip's popover: it lists each world and All worlds and reports a choice", async () => {
  const onWorldChange = vi.fn();
  bar({ onWorldChange, world: "2" });
  await userEvent.click(screen.getByRole("button", { name: /World, books and spoiler limit/ }));
  const select = screen.getByRole("combobox", { name: "World" });
  expect(select).toHaveValue("2");
  expect(Array.from((select as HTMLSelectElement).options).map((o) => [o.value, o.textContent])).toEqual(
    [["all", "All worlds"], ["1", "Alpha Saga"], ["2", "Beta Realm"]]);
  await userEvent.selectOptions(select, "Alpha Saga");
  expect(onWorldChange).toHaveBeenCalledWith("1");
});

const addFile = async (name: string, extra = {}) => {
  bar(extra);
  await userEvent.click(screen.getByRole("button", { name: /Add book/ }));
  await userEvent.upload(document.getElementById("add-file") as HTMLInputElement, new File(["x"], name));
};

test("add dialog: a file named after an existing world defaults to that world and says so in the command", async () => {
  await addFile("Alpha_Saga_3.epub");
  expect(screen.getByRole("combobox", { name: "World for this book" })).toHaveValue("1");
  expect(screen.getByText("lore ingest 'Alpha_Saga_3.epub' --world 'Alpha Saga'")).toBeInTheDocument();
  expect(screen.queryByRole("textbox", { name: "New world name" })).toBeNull();
});

test("add dialog: an unfamiliar file defaults to a new world the book names, unless one is typed", async () => {
  await addFile("Gamma_Isles.epub");
  expect(screen.getByRole("combobox", { name: "World for this book" })).toHaveValue("new");
  expect(screen.getByText("lore ingest 'Gamma_Isles.epub'")).toBeInTheDocument();
  const name = screen.getByRole("textbox", { name: "New world name" });
  expect(name).toHaveValue("");
  typeInto(name, "Gamma Lands");
  expect(screen.getByText("lore ingest 'Gamma_Isles.epub' --world 'Gamma Lands'")).toBeInTheDocument();
});

test("add dialog: choosing another world changes the command", async () => {
  await addFile("Gamma_Isles.epub");
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "World for this book" }), "Beta Realm");
  expect(screen.getByText("lore ingest 'Gamma_Isles.epub' --world 'Beta Realm'")).toBeInTheDocument();
});

test("after an upload the page refetches, and the success link opens the Library", async () => {
  const sent: { onload?: () => void; status?: number; responseText?: string }[] = [];
  vi.stubGlobal("XMLHttpRequest", class {
    upload = { onprogress: null }; status = 0; responseText = ""; onload: (() => void) | null = null;
    constructor() { sent.push(this as never); }
    open() {} setRequestHeader() {} send() {} abort() {}
  });
  const onLibraryChange = vi.fn();
  await addFile("Gamma_Isles.epub", { onLibraryChange });
  await userEvent.click(screen.getByRole("button", { name: "Upload" }));
  const xhr = sent[0];
  xhr.status = 202;
  xhr.responseText = JSON.stringify({ book_id: "b9", title: "Gamma", world: { id: 3, name: "Gamma Isles" }, filename: "Gamma_Isles.epub",
    processing: { state: "processing" } });
  await act(async () => xhr.onload!());
  expect(onLibraryChange).toHaveBeenCalled();
  await userEvent.click(screen.getByRole("button", { name: "Open it in the Library" }));
  // The Library is a page now: the address says so, and names the book to watch.
  expect(window.location.search).toBe("?view=library&focus=b9");
  expect(screen.queryByRole("dialog", { name: "Add a book" })).toBeNull();
  vi.unstubAllGlobals();
});

test("Library in the navigation opens the Library page and is marked as the current view; Explore returns", async () => {
  const onMode = vi.fn();
  bar({ mode: "explore", onMode });
  const nav = screen.getByRole("navigation", { name: "Main" });
  await userEvent.click(within(nav).getByRole("button", { name: "Library" }));
  expect(window.location.search).toBe("?view=library");
  expect(within(nav).getByRole("button", { name: "Library" })).toHaveAttribute("aria-current", "page");
  expect(within(nav).getByRole("button", { name: "Explore" })).not.toHaveAttribute("aria-current");
  await userEvent.click(within(nav).getByRole("button", { name: "Explore" }));
  expect(window.location.search).toBe("");
  expect(onMode).toHaveBeenCalledWith("explore");
});

test("a dialog opened from the bar is drawn outside it, so it doesn't slide away with the bar", async () => {
  bar();
  await userEvent.click(screen.getByRole("button", { name: /Add book/ }));
  expect(screen.getByRole("dialog", { name: "Add a book" }).closest("header")).toBeNull();
});

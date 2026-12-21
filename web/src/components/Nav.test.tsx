import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { Nav } from "./Nav";
import { SHELL } from "../messages";

vi.mock("../settings", () => ({ openSettings: () => {} }));
vi.mock("./settings/AccountTab", () => ({ signOut: () => {} }));

function Host({ onEscape = () => {} }: { onEscape?: () => void }) {
  const [open, setOpen] = useState(false);
  return <>
    <button type="button" onClick={() => setOpen(true)}>opener</button>
    <button type="button">behind</button>
    <Nav nav={{ open, setOpen }} onLibrary={() => {}} onAdd={() => {}} multi />
    <Esc on={onEscape} />
  </>;
}
// Stands for the reader: it listens for Escape on the window.
function Esc({ on }: { on: () => void }) {
  window.onkeydown = (e) => { if (e.key === "Escape") on(); };
  return null;
}

test("Escape closes the drawer, hands focus back to the opener and is not seen by the reader", async () => {
  const escaped = vi.fn();
  render(<Host onEscape={escaped} />);
  const opener = screen.getByRole("button", { name: "opener" });
  await userEvent.click(opener);
  expect(screen.getByRole("navigation", { name: SHELL.navLabel })).toBeInTheDocument();
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("navigation", { name: SHELL.navLabel })).toBeNull();
  expect(opener).toHaveFocus();
  expect(escaped).not.toHaveBeenCalled();
});

test("Tab stays inside the open drawer, forwards and backwards", async () => {
  render(<Host />);
  await userEvent.click(screen.getByRole("button", { name: "opener" }));
  const drawer = screen.getByRole("navigation", { name: SHELL.navLabel });
  const buttons = Array.from(drawer.querySelectorAll("button"));
  expect(buttons[0]).toHaveFocus();
  buttons[buttons.length - 1].focus();
  await userEvent.tab();
  expect(buttons[0]).toHaveFocus();
  await userEvent.tab({ shift: true });
  expect(buttons[buttons.length - 1]).toHaveFocus();
  expect(screen.getByRole("button", { name: "behind" })).not.toHaveFocus();
});

test("choosing an item closes the drawer and focus goes back to the opener", async () => {
  render(<Host />);
  const opener = screen.getByRole("button", { name: "opener" });
  await userEvent.click(opener);
  await userEvent.click(screen.getByRole("button", { name: SHELL.library }));
  expect(screen.queryByRole("navigation", { name: SHELL.navLabel })).toBeNull();
  expect(opener).toHaveFocus();
});

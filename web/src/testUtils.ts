import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

/** The scope chip's popover (world, books, spoiler limit), opened if it is not already. */
export async function scopeMenu() {
  if (!screen.queryByRole("dialog", { name: /World, books and spoiler limit/ }))
    await userEvent.click(await screen.findByRole("button", { name: /World, books and spoiler limit/ }));
  return screen.findByRole("dialog", { name: /World, books and spoiler limit/ });
}
export const worldSelect = async () => { await scopeMenu(); return screen.findByRole("combobox", { name: "World" }); };

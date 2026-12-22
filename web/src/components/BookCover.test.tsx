import { fireEvent, render, screen } from "@testing-library/react";
import { LIBPAGE } from "../messages";
import { BookCover } from "./BookCover";

test("the book's own cover, and initials, not the title again, when there is none", () => {
  render(<BookCover id="a b" title="The Sign of the Four" />);
  const img = screen.getByRole("img", { name: LIBPAGE.coverLabel("The Sign of the Four") });
  expect(img).toHaveAttribute("src", "/api/books/a%20b/cover");
  fireEvent.error(img);
  const card = screen.getByRole("img", { name: LIBPAGE.coverLabel("The Sign of the Four") });
  expect(card.tagName).toBe("DIV");
  expect(card).toHaveTextContent(/^SOT$/);
});

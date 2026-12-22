// "Add book" can be asked for from anywhere (the navigation, the Library page): the dialog lives in the top bar and
// opens on this event, at the tab asked for.
import { useEffect } from "react";

export type AddBookTab = "file" | "classics";
const EVENT = "lore-add-book";

export const openAddBook = (tab?: AddBookTab) => window.dispatchEvent(new CustomEvent(EVENT, { detail: { tab } }));

/** Calls `onRequest` whenever something asks for the Add book dialog. */
export function useAddBookRequests(onRequest: (tab?: AddBookTab) => void): void {
  useEffect(() => {
    const on = (e: Event) => onRequest((e as CustomEvent<{ tab?: AddBookTab }>).detail?.tab);
    window.addEventListener(EVENT, on);
    return () => window.removeEventListener(EVENT, on);
  }, [onRequest]);
}

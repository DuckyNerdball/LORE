import { useState } from "react";

export interface NavState { open: boolean; setOpen: (open: boolean) => void }

/** The side navigation's open state, one hook for every view and screen size. It is a drawer over the page, so it
 *  never changes the layout, and it starts closed. */
export function useNav(): NavState {
  const [open, setOpen] = useState(false);
  return { open, setOpen };
}

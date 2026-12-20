import { useCallback, useState } from "react";
import { useMedia } from "./narrow";
import { loadNavOpen, saveNavOpen, type Mode } from "./readerStore";

/** Wide enough to dock the navigation beside the content; below it the navigation is a drawer over the page. */
export const DOCK_QUERY = "(min-width: 901px)";

export interface NavState { open: boolean; docked: boolean; setOpen: (open: boolean) => void; carryTo: (mode: Mode) => void }

/** The side navigation's open state, one hook for every view. Docked (a wide screen) it is remembered per view and the
 *  content makes room for it; as a drawer (a phone) it only lives until it is closed, and starts closed. Choosing a view
 *  from the open navigation keeps it open there (`carryTo`): it is not taken away from someone who is using it. */
export function useNav(mode: Mode): NavState {
  const docked = useMedia(DOCK_QUERY);
  const [saved, setSaved] = useState<Record<Mode, boolean>>(() => ({ explore: loadNavOpen("explore"), read: loadNavOpen("read") }));
  const [drawer, setDrawer] = useState(false);
  const remember = useCallback((view: Mode, open: boolean) => { setSaved((s) => ({ ...s, [view]: open })); saveNavOpen(view, open); }, []);
  const setOpen = useCallback((open: boolean) => (docked ? remember(mode, open) : setDrawer(open)), [docked, mode, remember]);
  const open = docked ? saved[mode] : drawer;
  const carryTo = useCallback((view: Mode) => { if (docked && open) remember(view, true); }, [docked, open, remember]);
  return { open, docked, setOpen, carryTo };
}

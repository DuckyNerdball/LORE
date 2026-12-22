import { useState } from "react";
import { LIBPAGE, WORLDS } from "../messages";
import type { MoveTarget } from "../useLibrary";
import type { LibraryBook, World } from "../types";
import { Modal } from "./Modal";

const NEW_WORLD = "new";

/** Pick a world (or name a new one) for one book or several, and confirm: nothing is sent before the confirmation. */
export function MoveDialog({ books, worlds, onConfirm, onClose }:
  { books: LibraryBook[]; worlds: World[]; onConfirm: (target: MoveTarget) => void; onClose: () => void }) {
  const homes = new Set(books.map((b) => b.world));
  // One shared world is not offered as a place to move to; with several, every world is.
  const others = homes.size === 1 ? worlds.filter((w) => !homes.has(w.name)) : worlds;
  const [target, setTarget] = useState(others[0] ? String(others[0].id) : NEW_WORLD);
  const [name, setName] = useState("");
  const isNew = target === NEW_WORLD;
  const chosen = isNew ? name.trim() : others.find((w) => String(w.id) === target)?.name ?? "";
  const first = books[0]?.title ?? "";
  return (
    <Modal title={LIBPAGE.moveTitle(books.length, first)} onClose={onClose}>
      <select aria-label={books.length === 1 ? WORLDS.moveTargetLabel(first) : LIBPAGE.worldList} value={target} onChange={(e) => setTarget(e.target.value)} data-autofocus>
        {others.map((w) => <option key={w.id} value={String(w.id)}>{w.name}</option>)}
        <option value={NEW_WORLD}>{WORLDS.newWorld}</option>
      </select>
      {isNew && <input type="text" aria-label={WORLDS.newWorldName} value={name} onChange={(e) => setName(e.target.value)} autoFocus />}
      {chosen && <p className="hint">{LIBPAGE.moveConfirm(books.length, first, chosen, isNew)}</p>}
      <div className="row-end">
        <button className="tbtn" type="button" onClick={onClose}>{WORLDS.moveCancel}</button>
        <button className="tbtn primary" type="button" disabled={!chosen}
          onClick={() => onConfirm(isNew ? { newWorld: chosen } : { world: Number(target) })}>{WORLDS.moveConfirmButton}</button>
      </div>
    </Modal>
  );
}

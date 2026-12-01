import { FormEvent, useEffect, useState } from "react";
import { isError, kosyncApi } from "../api";
import { KOSYNC } from "../messages";
import { KosyncGuide } from "./KosyncGuide";
import { ago } from "../settings";
import type { KosyncHash, KosyncMode, KosyncState } from "../types";

const MODES: KosyncMode[] = ["standard", "cwa"];
const HASHES: KosyncHash[] = ["binary", "filename"];

// Settings → Reading → Reading progress sync: a KOSync server (KOReader's progress sync) LORE reads the reader's
// position from, before each question and every 10 minutes. Pull only: LORE never writes progress back. The address,
// the user name and password, the server type (standard x-auth headers, or Calibre-Web Automated's Basic auth) and how
// books are matched; Test connection, Save, Sync now; when it last synced (or why it didn't); each book's link status.
export function KosyncSettings({ onSynced }: { onSynced?: () => void }) {
  const [state, setState] = useState<KosyncState | null>(null);
  const [address, setAddress] = useState("");
  const [user, setUser] = useState("");
  const [password, setPassword] = useState("");
  const [mode, setMode] = useState<KosyncMode>("standard");
  const [hash, setHash] = useState<KosyncHash>("binary");
  const [tested, setTested] = useState<{ ok: boolean; message?: string } | null>(null);
  const [testing, setTesting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [notice, setNotice] = useState("");
  const [problem, setProblem] = useState("");

  const show = (next: KosyncState) => {
    setState(next);
    if (next.settings) {
      setAddress(next.settings.base_url); setUser(next.settings.username);
      setMode(next.settings.mode); setHash(next.settings.hash_method);
    }
  };
  useEffect(() => { kosyncApi.get().then((r) => { if (!isError(r)) show(r); }); }, []);
  if (!state) return null;

  const body = () => ({ base_url: address.trim(), username: user.trim(), mode, hash_method: hash,
    ...(password ? { password } : {}) });
  const test = async () => {
    setTesting(true); setTested(null); setProblem(""); setNotice("");
    const r = await kosyncApi.test(body());
    setTesting(false);
    setTested(isError(r) ? { ok: false, message: r.error.message } : r);
  };
  const save = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true); setProblem(""); setNotice("");
    const r = await kosyncApi.save(body());
    setBusy(false);
    if (isError(r)) { setProblem(r.error.message || KOSYNC.saveFailed); return; }
    setPassword("");
    show(r);
    setNotice(KOSYNC.saved);
  };
  const remove = async () => {
    setProblem(""); setTested(null);
    const r = await kosyncApi.remove();
    if (isError(r)) { setProblem(KOSYNC.saveFailed); return; }
    show(r); setPassword("");
    setNotice(KOSYNC.removed);
  };
  const syncNow = async () => {
    setSyncing(true); setProblem(""); setNotice("");
    const r = await kosyncApi.sync();
    setSyncing(false);
    if (isError(r)) { setProblem(r.error.message || KOSYNC.saveFailed); return; }
    show(r);
    if (!r.sync_error) setNotice(KOSYNC.moved((r.moved ?? []).map((m) => m.title)));
    if (r.moved?.length) onSynced?.();
  };
  const saved = state.settings;
  const ready = address.trim() !== "" && user.trim() !== "" && (password !== "" || (!!saved?.has_password && saved.mode === mode));
  const custom = saved ? saved.mode !== "standard" || saved.hash_method !== "binary" : false;
  return (
    <div className="provider-settings kosync">
      <p className="hint">{KOSYNC.lead}</p>
      <KosyncGuide open={!state.configured} />
      <form className="key-form" onSubmit={save}>
        <label htmlFor="kosync-address">{KOSYNC.addressLabel}</label>
        <div className="kosync-address">
          <input id="kosync-address" type="url" name="kosync-address" autoComplete="off" spellCheck={false} required
            value={address} placeholder={KOSYNC.addressPlaceholder}
            onChange={(e) => { setAddress(e.target.value); setTested(null); }} />
          {address.trim() === "" && (
            <button className="tbtn" type="button" onClick={() => { setAddress(KOSYNC.defaultServer); setTested(null); }}>
              {KOSYNC.useDefault}</button>
          )}
        </div>
        <p className="hint">{KOSYNC.addressHint}{state.hosted ? ` ${KOSYNC.addressHosted}` : ""}</p>
        <label>{KOSYNC.userLabel}
          <input type="text" name="kosync-user" autoComplete="off" spellCheck={false} required value={user}
            onChange={(e) => { setUser(e.target.value); setTested(null); }} />
        </label>
        <label>{KOSYNC.passwordLabel}
          <input type="password" name="kosync-password" autoComplete="off" value={password}
            onChange={(e) => { setPassword(e.target.value); setTested(null); }} />
        </label>
        {saved?.has_password && <p className="hint">{KOSYNC.passwordKept}</p>}
        <details className="kosync-advanced" open={custom}>
          <summary>{KOSYNC.advanced}</summary>
          <p className="hint">{KOSYNC.servers}</p>
          <p className="hint">{KOSYNC.addressOther} {KOSYNC.userHint}</p>
          <label>{KOSYNC.modeLabel}
            <select name="kosync-mode" value={mode} onChange={(e) => { setMode(e.target.value as KosyncMode); setTested(null); }}>
              {MODES.map((m) => <option key={m} value={m}>{KOSYNC.modes[m]}</option>)}
            </select>
          </label>
          <p className="hint">{KOSYNC.modeHint}</p>
          <label>{KOSYNC.hashLabel}
            <select name="kosync-hash" value={hash} onChange={(e) => setHash(e.target.value as KosyncHash)}>
              {HASHES.map((h) => <option key={h} value={h}>{KOSYNC.hashes[h]}</option>)}
            </select>
          </label>
        </details>
        <p className="hint">{KOSYNC.sameFile}</p>
        {tested && (tested.ok
          ? <div className="notice" role="status">{KOSYNC.testOk}</div>
          : <div className="notice error" role="alert"><b>{KOSYNC.testFailed}</b> {tested.message}</div>)}
        {problem && <div className="notice error" role="alert">{problem}</div>}
        {notice && <div className="notice" role="status">{notice}</div>}
        <div className="key-actions">
          <button className="tbtn" type="button" onClick={test} disabled={testing || !ready}>{testing ? KOSYNC.testing : KOSYNC.test}</button>
          <button className="btn-new" type="submit" disabled={busy || !ready}>{busy ? KOSYNC.saving : KOSYNC.save}</button>
          {state.configured && <button className="tbtn" type="button" onClick={remove}>{KOSYNC.remove}</button>}
        </div>
      </form>
      {state.configured && (<>
        <div className="key-actions">
          <button className="tbtn" type="button" onClick={syncNow} disabled={syncing}>{syncing ? KOSYNC.syncing : KOSYNC.syncNow}</button>
          <span className="hint" data-testid="kosync-last">{state.last_sync_at ? KOSYNC.lastSynced(ago(state.last_sync_at)) : KOSYNC.never}</span>
        </div>
        {state.last_error && <p className="notice error" role="alert">{KOSYNC.lastError(state.last_error)}</p>}
        {state.books.length > 0 && (<>
          <h4>{KOSYNC.booksTitle}</h4>
          <ul className="kosync-books">
            {state.books.map((b) => (
              <li key={b.id}>
                <strong>{b.title}</strong>{" "}
                <span className={`tag kosync-${b.status}`}>{KOSYNC.statuses[b.status]}</span>
                {b.status === "linked" && b.percentage != null && (
                  <span className="hint"> {KOSYNC.synced(KOSYNC.percent(b.percentage), b.device)}</span>
                )}
                {KOSYNC.statusHints[b.status] && <p className="hint">{KOSYNC.statusHints[b.status]}</p>}
              </li>
            ))}
          </ul>
        </>)}
      </>)}
      <p className="hint">{KOSYNC.privacy}</p>
    </div>
  );
}

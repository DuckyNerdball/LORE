import { FormEvent, useCallback, useEffect, useState } from "react";
import { isError, localModelApi, selfhostApi } from "../api";
import { LOCAL_MODEL, SELFHOST } from "../messages";
import { Spinner } from "../pages/authIcons";
import type { ApiError, LocalModelTest } from "../types";
import { ListModels, LocalModelFields, LocalValues } from "./LocalModelFields";

type Body = { base_url: string; model: string; reasoning: string; key?: string; clear_key?: boolean };

/** Where a model of one's own is kept: this computer's library (local mode), or the self-host server's provider for
 *  everyone. `save` answers with what went wrong, or null. */
export interface LocalBackend {
  load: () => Promise<{ address: string; model: string; reasoning: string; hasKey: boolean }>;
  listModels: ListModels;
  test: (body: Body) => Promise<LocalModelTest | { error: ApiError }>;
  save: (body: Body) => Promise<string | null>;
}

export const libraryBackend: LocalBackend = {
  load: async () => {
    const r = await localModelApi.get();
    const s = isError(r) ? null : r.saved;
    const file = !isError(r) && r.file?.provider === "openai_compatible" ? r.file : null;
    return { address: s?.base_url || file?.base_url || "", model: s?.model || file?.model || "",
      reasoning: s?.reasoning || file?.reasoning || "auto", hasKey: !!s?.has_key };
  },
  listModels: (body) => localModelApi.models(body),
  test: (body) => localModelApi.test(body),
  save: async (body) => {
    const r = await localModelApi.save(body);
    return isError(r) ? r.error.message || LOCAL_MODEL.errors[r.error.code] || LOCAL_MODEL.saveFailed : null;
  },
};

export const serverBackend: LocalBackend = {
  load: async () => {
    const r = await selfhostApi.provider();
    const p = !isError(r) && r.provider?.provider === "openai_compatible" ? r.provider : null;
    return { address: p?.base_url || DOCKER_HOST_URL, model: p?.model || "", reasoning: p?.reasoning || "auto", hasKey: !!p?.has_key };
  },
  listModels: (body) => selfhostApi.models(body),
  test: (body) => selfhostApi.testProvider(body),
  save: async (body) => {
    const r = await selfhostApi.saveProvider({ provider: "openai_compatible", ...body });
    return isError(r) ? r.error.message || SELFHOST.failed : null;
  },
};

export const DOCKER_HOST_URL = "http://host.docker.internal:8081/v1";

/** The set-up step for a model of one's own: the fields, and one action that tries the model and, if it answers,
 *  uses it. */
export function LocalModelForm({ backend, onDone }: { backend: LocalBackend; onDone: () => void }) {
  const [values, setValues] = useState<LocalValues | null>(null);
  const [hasKey, setHasKey] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  useEffect(() => {
    let live = true;
    backend.load().then(({ hasKey, ...rest }) => { if (live) { setValues({ ...rest, key: "" }); setHasKey(hasKey); } });
    return () => { live = false; };
  }, [backend]);
  const change = useCallback((patch: Partial<LocalValues>) => { setValues((v) => v && { ...v, ...patch }); setProblem(""); }, []);
  if (!values) return null;

  const body = (): Body => ({ base_url: values.address.trim(), model: values.model.trim(), reasoning: values.reasoning,
    ...(values.key.trim() ? { key: values.key.trim() } : {}) });
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true); setProblem("");
    const tested = await backend.test(body());
    const wrong = isError(tested) ? tested.error.message || LOCAL_MODEL.errors[tested.error.code] || LOCAL_MODEL.saveFailed
      : tested.ok ? await backend.save(body()) : tested.message;
    setBusy(false);
    if (wrong) setProblem(wrong); else onDone();
  };
  const forgetKey = async () => {
    if (!(await backend.save({ ...body(), clear_key: true }))) setHasKey(false);
  };
  return (
    <form className="ob-form ob-key" onSubmit={submit}>
      <LocalModelFields values={values} onChange={change} listModels={backend.listModels} modelHint={LOCAL_MODEL.modelHint}
        advancedNote={hasKey && <p className="hint">{LOCAL_MODEL.keyKept}{" "}
          <button className="link" type="button" onClick={() => void forgetKey()}>{LOCAL_MODEL.clearKey}</button></p>} />
      <p className="hint">{LOCAL_MODEL.sizeNote}</p>
      {problem && <div className="notice error" role="alert"><b>{LOCAL_MODEL.testFailed}</b> {problem}</div>}
      <button className="ob-primary" type="submit" disabled={busy || !values.address.trim() || !values.model.trim()}
        aria-busy={busy || undefined}>
        {busy ? <><Spinner />{LOCAL_MODEL.testing}</> : LOCAL_MODEL.use}
      </button>
    </form>
  );
}

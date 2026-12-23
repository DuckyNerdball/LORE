import { useEffect, useRef, useState } from "react";
import { isError } from "../api";
import { LOCAL_MODEL, ONBOARD } from "../messages";
import type { ApiError, LocalModelList } from "../types";

export type ListModels = (body: { base_url: string; key?: string }) => Promise<LocalModelList | { error: ApiError }>;
export interface LocalValues { address: string; model: string; reasoning: string; key: string }

// Typing an address asks once it pauses, not on every letter.
const PAUSE_MS = 400;

/** The fields of a model server of one's own: address and model (picked from the server's list when it answers), and
 *  under Advanced the reasoning limit and the key. An empty address is filled with what the server suggests. */
export function LocalModelFields({ values, onChange, listModels, modelHint, addressHint, advancedNote }: {
  values: LocalValues; onChange: (patch: Partial<LocalValues>) => void; listModels: ListModels;
  modelHint: string; addressHint?: string; advancedNote?: React.ReactNode }) {
  const [list, setList] = useState<LocalModelList | null>(null);
  const latest = useRef({ values, onChange });
  latest.current = { values, onChange };
  const { address, model, reasoning, key } = values;
  const first = useRef(true);
  useEffect(() => {
    let live = true;
    const ask = async () => {
      const r = await listModels({ base_url: address.trim(), ...(latest.current.values.key.trim() ? { key: latest.current.values.key.trim() } : {}) });
      if (!live || isError(r) || !Array.isArray(r.models)) return;
      setList(r);
      const now = latest.current.values;
      const patch: Partial<LocalValues> = {};
      if (!now.address) patch.address = r.base_url;
      if (!now.model && r.models.length) patch.model = r.models[0];
      if (Object.keys(patch).length) latest.current.onChange(patch);
    };
    const wait = first.current ? 0 : PAUSE_MS;
    first.current = false;
    const timer = setTimeout(() => void ask(), wait);
    return () => { live = false; clearTimeout(timer); };
  }, [address, listModels]);

  const models = list?.models ?? [];
  const options = model && !models.includes(model) ? [model, ...models] : models;
  return (
    <>
      <label className="ob-field">{LOCAL_MODEL.addressLabel}
        <input className="ob-input" type="url" name="local-address" autoComplete="off" spellCheck={false} required
          value={address} onChange={(e) => onChange({ address: e.target.value })} />
      </label>
      {addressHint && <p className="hint">{addressHint}</p>}
      <label className="ob-field">{LOCAL_MODEL.modelLabel}
        {models.length ? (
          <select className="ob-input" name="local-model" value={model} onChange={(e) => onChange({ model: e.target.value })}>
            {options.map((m) => <option key={m} value={m}>{m}</option>)}
          </select>
        ) : (
          <input className="ob-input" type="text" name="local-model" autoComplete="off" spellCheck={false} required
            value={model} onChange={(e) => onChange({ model: e.target.value })} />
        )}
      </label>
      <p className="hint">{list && !list.answered ? LOCAL_MODEL.noAnswer : modelHint}</p>
      <details className="ob-prices">
        <summary>{ONBOARD.advanced}</summary>
        <div className="ob-prices-body">
          <label className="ob-field">{LOCAL_MODEL.reasoningLabel}
            <select className="ob-input" name="local-reasoning" value={reasoning} onChange={(e) => onChange({ reasoning: e.target.value })}>
              {Object.entries(LOCAL_MODEL.reasoningChoices).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </label>
          <p className="hint">{LOCAL_MODEL.reasoningHint}</p>
          <label className="ob-field">{LOCAL_MODEL.keyLabel}
            <input className="ob-input" type="password" name="local-key" autoComplete="off" spellCheck={false} value={key}
              placeholder={LOCAL_MODEL.keyPlaceholder} onChange={(e) => onChange({ key: e.target.value })} />
          </label>
          {advancedNote}
        </div>
      </details>
    </>
  );
}

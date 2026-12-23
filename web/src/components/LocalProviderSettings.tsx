import { useCallback, useEffect, useState } from "react";
import { isError, localKeyApi, localModelApi } from "../api";
import { LOCAL_MODEL, PROVIDERS } from "../messages";
import type { LocalModelState, ProviderInfo, ProvidersState } from "../types";
import { ModelPicker } from "./ProviderSettings";
import { ProviderSetup } from "./ProviderSetup";

// Settings → AI provider in local mode: what runs the model steps now, and the same choice the set-up dialog offers.
export function LocalProviderSettings() {
  const [state, setState] = useState<LocalModelState | null>(null);
  const [picker, setPicker] = useState<ProviderInfo | null>(null);
  const [round, setRound] = useState(0);
  const [notice, setNotice] = useState("");
  const showPicker = (r: ProvidersState) =>
    setPicker(r.providers.find((p) => p.active && p.provider !== "gemini" && p.models.length > 0) ?? null);
  const load = useCallback(async () => {
    const [r, providers] = await Promise.all([localModelApi.get(), localKeyApi.providers()]);
    if (!isError(r) && r.active) setState(r);
    if (!isError(providers) && Array.isArray(providers.providers)) showPicker(providers);
  }, []);
  useEffect(() => { void load(); }, [load]);
  if (!state) return null;

  const saved = () => { setNotice(LOCAL_MODEL.saved); setRound((n) => n + 1); void load(); };
  const remove = async () => {
    const r = await localModelApi.remove();
    if (isError(r)) { setNotice(LOCAL_MODEL.saveFailed); return; }
    setNotice(LOCAL_MODEL.removed);
    void load();
  };
  const active = state.active;
  return (
    <div className="provider-settings">
      <p className="hint" data-testid="local-active">
        <b>{LOCAL_MODEL.nowUsing}: </b>
        {LOCAL_MODEL.activeLine(PROVIDERS.names[active.provider] ?? active.provider, active.model,
          active.provider === "openai_compatible" ? active.base_url : null)}
        {" "}({LOCAL_MODEL.source[active.source]})
      </p>
      {state.chosen && picker && <ModelPicker info={picker} store={localKeyApi} onChosen={showPicker} />}
      {state.chosen && <div className="key-actions"><button className="tbtn" type="button" onClick={() => void remove()}>{LOCAL_MODEL.remove}</button></div>}
      {notice && <div className="notice" role="status">{notice}</div>}
      <ProviderSetup key={round} reason="missing" settings onDone={saved} doneLabel={PROVIDERS.done} />
    </div>
  );
}

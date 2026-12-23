import "./onboarding.css";
import { FormEvent, KeyboardEvent, ReactNode, RefObject, useEffect, useRef, useState } from "react";
import { authApi, isError, keyApi, KeyStore, localKeyApi } from "../api";
import { AUTH, LOCAL_MODEL, OFFER, ONBOARD, PROVIDERS, SELFHOST } from "../messages";
import { isMulti, isSelfhost } from "../routing";
import { AlertIcon, CheckIcon, Spinner } from "../pages/authIcons";
import type { KeySaved, ProviderId, ProviderInfo, ProvidersState } from "../types";
import { GeminiKeyGuide, GeminiKeyHint } from "./GeminiKeyGuide";
import { LocalBackend, libraryBackend, LocalModelForm, serverBackend } from "./LocalModelForm";
import { checkKey, ClaudePrices, GeminiPaidSwitch, ModelPicker, PROVIDER_IDS } from "./ProviderSettings";

export type Choice = ProviderId | "local";

// Connecting a model, the same in every mode: in the set-up dialog (ProcessFlow) and, in local mode, in Settings. Two
// steps: choose a card, then its step. A cloud provider: paste its key (to the account, or in local mode to this
// computer). "On your computer" (local mode, and the self-host admin): a model server's address and model.
export function ProviderSetup({ reason, server, address, settings = false, onDone, doneLabel = PROVIDERS.startReading }: {
  reason: "missing" | "invalid" | "unreachable"; server?: string; address?: string; settings?: boolean;
  onDone: () => void | Promise<unknown>; doneLabel?: string }) {
  const local = !isMulti();
  const admin = useSelfhostAdmin();
  const choices: Choice[] = local || admin ? [...PROVIDER_IDS, "local"] : PROVIDER_IDS;
  const off = reason === "unreachable";
  const [step, setStep] = useState<1 | 2>(off ? 2 : 1);
  const [provider, setProvider] = useState<Choice>(off ? "local" : "gemini");
  const [here, setHere] = useState<ProvidersState | null>(null);  // local mode: which keys this computer has
  const heading = useRef<HTMLHeadingElement>(null);
  const moved = useRef(false);
  // Focus follows the step change (not on first paint), so a screen reader hears the new heading.
  useEffect(() => { if (moved.current) heading.current?.focus(); }, [step]);
  useEffect(() => {
    if (!local) return;
    localKeyApi.providers().then((r) => {
      if (isError(r) || !Array.isArray(r.providers)) return;
      setHere(r);
      // In Settings, start on what is in use.
      if (settings) setProvider(PROVIDER_IDS.includes(r.active) ? r.active : "local");
    });
  }, [local, settings]);
  // Replacing a refused key: start on the provider that refused it.
  useEffect(() => {
    if (reason !== "invalid") return;
    keyApi.providers().then((r) => {
      if (isError(r) || !Array.isArray(r.providers)) return;
      const p = r.providers.find((x) => x.last_error === "rejected") ?? r.providers.find((x) => x.active);
      if (p && PROVIDER_IDS.includes(p.provider)) setProvider(p.provider);
    });
  }, [reason]);
  const go = (next: 1 | 2) => { moved.current = true; setStep(next); };
  const steps = provider === "local" ? ONBOARD.localSteps : ONBOARD.steps;
  const title = settings ? ONBOARD.chooseSettings : reason === "invalid" ? PROVIDERS.replaceTitle : PROVIDERS.connectTitle;
  return (
    <div className="ob ob-embed">
      <ol className="ob-steps" aria-label={ONBOARD.progressLabel}>
        {steps.map((label, i) => {
          const n = i + 1;
          const state = n < step ? " is-done" : n === step ? " is-now" : "";
          return (
            <li key={label} className={`ob-step${state}`} aria-current={n === step ? "step" : undefined}>
              <span className="ob-step-dot" aria-hidden="true">{n < step ? "✓" : n}</span><span className="ob-step-label">{label}</span>
            </li>
          );
        })}
      </ol>
      {isSelfhost() && <SelfhostHint />}
      {step === 1 ? (
        <ChooseStep choices={choices} title={title} lead={local ? ONBOARD.chooseLeadLocal : ONBOARD.chooseLead}
          rejected={reason === "invalid"} provider={provider} onPick={setProvider} onNext={() => go(2)} heading={heading} />
      ) : (
        <div className="ob-form">
          <button className="ob-back" type="button" onClick={() => go(1)}>
            <span aria-hidden="true">←</span>{off ? ONBOARD.anotherProvider : ONBOARD.changeProvider}
          </button>
          <div className="ob-panel">
            {provider === "local" ? (
              <LocalStep backend={local ? libraryBackend : serverBackend} server={server} address={off ? address ?? "" : null}
                onDone={onDone} heading={heading} />
            ) : (
              <KeyStep provider={provider} store={local ? localKeyApi : keyApi} here={here?.providers.find((p) => p.provider === provider) ?? null}
                onDone={onDone} doneLabel={doneLabel} heading={heading} />
            )}
          </div>
        </div>
      )}
      {!settings && (
        <footer className="ob-foot">
          <p>{local ? ONBOARD.localFooter : ONBOARD.footer}</p>
          {!local && !isSelfhost() && <p className="ob-foot-links"><a href="/privacy">{AUTH.privacy}</a><a href="/terms">{AUTH.terms}</a></p>}
        </footer>
      )}
    </div>
  );
}

// Self-host only: whether this person runs the server, so may point it at a model of its own.
function useSelfhostAdmin(): boolean | null {
  const [admin, setAdmin] = useState<boolean | null>(null);
  useEffect(() => {
    if (isSelfhost()) authApi.me().then((r) => setAdmin(!isError(r) && r.user?.role === "admin"));
  }, []);
  return admin;
}

const name = (p: Choice) => (p === "local" ? ONBOARD.localName : PROVIDERS.names[p] ?? p);

// Self-host mode: nobody needs a key of their own once the admin sets a model for everyone; say so, and send the
// admin to the place where they do it.
export function SelfhostHint() {
  const admin = useSelfhostAdmin();
  if (admin === null) return null;
  return (
    <div className="ob-note" role="note" data-testid="selfhost-hint">
      {admin ? <p>{SELFHOST.onboardAdmin} <a href="/admin">{SELFHOST.onboardAdminLink}</a></p> : <p>{SELFHOST.onboardUser}</p>}
    </div>
  );
}

function Head({ n, title, sub, heading }: { n: number; title: string; sub: string; heading: RefObject<HTMLHeadingElement> }) {
  return (
    <div className="ob-head">
      <p className="ob-eyebrow">{ONBOARD.stepOf(n, 2)}</p>
      <h1 ref={heading} tabIndex={-1}>{title}</h1>
      <p className="ob-sub">{sub}</p>
    </div>
  );
}

function Alert({ id, children }: { id?: string; children: ReactNode }) {
  return <div className="ob-alert" role="alert" id={id}><AlertIcon /><div>{children}</div></div>;
}

function ComputerIcon() {
  return (
    <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false">
      <path d="M4 5.5h16v10H4zM2.5 19h19" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

// Step 1: one card each, a native radio each (so the arrow keys and screen readers treat them as one choice).
function ChooseStep({ choices, title, lead, rejected, provider, onPick, onNext, heading }: { choices: Choice[]; title: string;
  lead: string; rejected: boolean; provider: Choice; onPick: (p: Choice) => void; onNext: () => void;
  heading: RefObject<HTMLHeadingElement> }) {
  const submit = (e: FormEvent) => { e.preventDefault(); onNext(); };
  // Enter on a card goes on, as it would in any one-field form (and the same in every browser).
  const enter = (e: KeyboardEvent) => { if (e.key === "Enter") { e.preventDefault(); onNext(); } };
  return (
    <form className="ob-form" onSubmit={submit}>
      <Head n={1} title={title} sub={lead} heading={heading} />
      {rejected && <Alert>{PROVIDERS.rejected}</Alert>}
      <div className={`ob-cards${choices.length === 4 ? " is-four" : ""}`} role="radiogroup" aria-label={ONBOARD.providersLabel}>
        {choices.map((id) => (
          <label key={id} className={`ob-card${id === provider ? " is-on" : ""}`}>
            <input className="ob-radio" type="radio" name="ob-provider" value={id} checked={id === provider}
              onChange={() => onPick(id)} onKeyDown={enter} aria-labelledby={`ob-${id}-name`} aria-describedby={`ob-${id}-pitch`} />
            <span className="ob-card-top">
              <span className="ob-glyph" aria-hidden="true">{id === "local" ? <ComputerIcon /> : ONBOARD.marks[id]}</span>
              {id === "gemini" && <span className="ob-badge">{ONBOARD.freeBadge}</span>}
              <span className="ob-tick" aria-hidden="true" />
            </span>
            <span className="ob-card-text">
              <span className="ob-card-name" id={`ob-${id}-name`}>{name(id)}</span>
              <span className="ob-card-pitch" id={`ob-${id}-pitch`}>{ONBOARD.pitch[id]}</span>
            </span>
          </label>
        ))}
      </div>
      <div className="ob-actions"><button className="ob-primary" type="submit">{ONBOARD.continue}</button></div>
    </form>
  );
}

// Step 2 for a model of one's own. `address`: set when a configured server did not answer (it can simply be started).
function LocalStep({ backend, server, address, onDone, heading }: { backend: LocalBackend; server?: string;
  address: string | null; onDone: () => void | Promise<unknown>; heading: RefObject<HTMLHeadingElement> }) {
  const [tried, setTried] = useState(false);
  const retry = async () => { setTried(false); await onDone(); setTried(true); };
  return (<>
    <Head n={2} title={ONBOARD.localTitle} sub={LOCAL_MODEL.lead} heading={heading} />
    {address !== null && (<>
      <Alert>{OFFER.unreachable(server, address)}{tried ? ` ${LOCAL_MODEL.stillOff}` : ""}</Alert>
      <button className="tbtn" type="button" onClick={() => void retry()}>{LOCAL_MODEL.tryAgain}</button>
    </>)}
    <LocalModelForm backend={backend} onDone={() => void onDone()} />
  </>);
}

function EyeIcon({ off }: { off: boolean }) {
  const line = { fill: "none", stroke: "currentColor", strokeWidth: 1.8, strokeLinecap: "round", strokeLinejoin: "round" } as const;
  return (
    <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" focusable="false">
      <path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12Z" {...line} />
      <circle cx="12" cy="12" r="3" {...line} />
      {off && <path d="M4 4l16 16" {...line} />}
    </svg>
  );
}

function ExternalIcon() {
  return (
    <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" focusable="false">
      <path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" fill="none" stroke="currentColor"
        strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

// What the chosen provider costs, folded away until asked for.
function Prices({ provider }: { provider: ProviderId }) {
  return (
    <details className="ob-prices">
      <summary>{ONBOARD.seePrices}</summary>
      <div className="ob-prices-body">
        {provider === "anthropic" && (<><ClaudePrices /><p className="hint">{PROVIDERS.novelEstimate}</p></>)}
        {provider === "gemini" && <p className="hint">{ONBOARD.geminiPrices}</p>}
        {provider === "openai" && <p className="hint">{ONBOARD.openaiPrices}</p>}
      </div>
    </details>
  );
}

// Step 2 for a cloud provider: its key. Once the server accepts it: the model picker (Claude, OpenAI) or, on an
// account, the paid-plan switch (Gemini), then Start reading. In local mode (`here`) a key already on this computer
// can be used as it is, and one in the environment is the one LORE uses.
function KeyStep({ provider, store, here, onDone, doneLabel, heading }: { provider: ProviderId; store: KeyStore;
  here: ProviderInfo | null; onDone: () => void | Promise<unknown>; doneLabel: string; heading: RefObject<HTMLHeadingElement> }) {
  const [key, setKey] = useState("");
  const [shown, setShown] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [saved, setSaved] = useState<KeySaved | null>(null);
  const [state, setState] = useState<ProvidersState | null>(null);
  const field = useRef<HTMLInputElement>(null);
  const loadState = async () => {
    const r = await store.providers();
    if (!isError(r) && Array.isArray(r?.providers)) setState(r);
  };
  const connect = async (typed: string) => {
    setBusy(true); setProblem("");
    const r = await checkKey(typed, provider, store);
    setBusy(false);
    if ("problem" in r) {
      setProblem(r.problem);
      if (!r.keep) setKey("");
      field.current?.focus();
      return;
    }
    setKey("");
    setSaved(r.saved);
    await loadState();
  };
  const submit = (e: FormEvent) => { e.preventDefault(); void connect(key); };
  const info = state?.providers.find((p) => p.provider === provider) ?? null;
  const changed = (next?: ProvidersState) => { if (next && Array.isArray(next.providers)) setState(next); else loadState(); };
  return (<>
    <Head n={2} title={here?.env ? name(provider) : ONBOARD.keyTitle(name(provider))}
      sub={saved ? ONBOARD.chooseHint : here?.env ? ONBOARD.envKey(here.env, name(provider)) : ONBOARD.keyLead[provider]} heading={heading} />
    {saved ? (<>
      <div className={`ob-done${saved.warning ? " is-warn" : ""}`} role="status">
        {saved.warning ? <AlertIcon /> : <CheckIcon size={20} />}
        <div><b>{saved.warning ? ONBOARD.savedUnchecked : ONBOARD.connected(name(provider))}</b>{saved.warning ? ` ${saved.warning}` : ""}</div>
      </div>
      {info && provider !== "gemini" && (
        <div className="ob-models">
          <ModelPicker info={info} compact store={store} onChosen={changed} />
        </div>
      )}
      {info && provider === "gemini" && store === keyApi && (
        <div className="ob-models"><GeminiPaidSwitch paid={!!info.paid_tier} hint={!!state?.gemini_paid_hint} onChange={changed} /></div>
      )}
      <button className="ob-primary" type="button" onClick={() => void onDone()}>{doneLabel}</button>
    </>) : here?.env ? (<>
      {problem && <Alert>{problem}</Alert>}
      <button className="ob-primary" type="button" disabled={busy} aria-busy={busy || undefined} onClick={() => void connect("")}>
        {busy ? <><Spinner />{PROVIDERS.checking}</> : ONBOARD.useProvider(name(provider))}
      </button>
    </>) : (
      <form className="ob-form ob-key" onSubmit={submit}>
        <div className="ob-field">
          <div className="ob-label-row">
            <label htmlFor="ob-key">{PROVIDERS.fieldLabel(name(provider))}</label>
            <a className="ob-getkey" href={PROVIDERS.getKeyUrl[provider]} target="_blank" rel="noopener noreferrer">
              {ONBOARD.getKeyAt[provider]}<ExternalIcon /><span className="ob-sr"> {ONBOARD.newTab}</span>
            </a>
          </div>
          <div className="ob-input-wrap">
            <input ref={field} id="ob-key" className="ob-input" type={shown ? "text" : "password"} name={`${provider}-key`}
              autoComplete="off" spellCheck={false} autoCapitalize="off" autoCorrect="off" required
              placeholder={PROVIDERS.placeholder} value={key} onChange={(e) => setKey(e.target.value)}
              aria-invalid={problem ? true : undefined} aria-describedby={problem ? "ob-key-problem" : undefined} />
            <button className="ob-reveal" type="button" onClick={() => setShown((s) => !s)}
              aria-label={shown ? ONBOARD.hideKey : ONBOARD.showKey} title={shown ? ONBOARD.hideKey : ONBOARD.showKey}>
              <EyeIcon off={shown} />
            </button>
          </div>
        </div>
        {provider === "gemini" && <GeminiKeyHint value={key} />}
        {provider === "gemini" && <GeminiKeyGuide />}
        {problem && <Alert id="ob-key-problem">{problem}</Alert>}
        <button className="ob-primary" type="submit" disabled={busy || !key.trim()} aria-busy={busy || undefined}>
          {busy ? <><Spinner />{PROVIDERS.checking}</> : ONBOARD.check}
        </button>
        {here?.connected && (
          <button className="tbtn" type="button" disabled={busy} onClick={() => void connect("")}>{ONBOARD.useSaved}</button>
        )}
      </form>
    )}
    <Prices provider={provider} />
  </>);
}

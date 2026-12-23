import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { LOCAL_MODEL, ONBOARD, PROVIDERS } from "../messages";
import { LocalProviderSettings } from "./LocalProviderSettings";
import { ProviderSetup } from "./ProviderSetup";
import { typeInto } from "../testUtils";

// Local mode (no lore-multi meta): the four cards, keys kept on this computer, and a model server of one's own.
const toml = { provider: "gemini", model: null, fast_model: null, base_url: null };
const fresh = { active: { ...toml, source: "lore.toml" }, chosen: false, saved: null, file: toml, default_base_url: "http://localhost:8080/v1" };
const row = (provider: string, extra: object = {}) => ({ provider, connected: false, active: provider === "gemini", env: null, last4: null,
  added_at: null, last_ok_at: null, last_error: null, model: null, fast_model: null, models: [], ...extra });
const OLLAMA = "http://localhost:11434/v1";

type Call = { url: string; method: string; body?: Record<string, unknown> };
function serve({ test: tested = { ok: true, model: "qwen:3b", seconds: 2.5 } as object, rows = {} as Record<string, object>,
  list = { base_url: OLLAMA, answered: true, models: ["qwen:3b", "llama3"] } as object, connect = null as null | { status: number; body: object } } = {}) {
  const calls: Call[] = [];
  let state = fresh as Record<string, unknown>;
  let providers: Record<string, unknown>[] = ["gemini", "anthropic", "openai"].map((p) => row(p, rows[p]));
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    const body = init.body ? JSON.parse(init.body as string) : undefined;
    calls.push({ url, method, body });
    const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status });
    if (url === "/api/local-model/models") return json(list);
    if (url === "/api/local-model/test") return json(tested);
    if (url === "/api/local-model" && method === "PUT") {
      const saved = { provider: "openai_compatible", model: body.model, fast_model: null, base_url: body.base_url, has_key: !!body.key };
      state = { ...state, chosen: true, active: { ...saved, source: "saved" }, saved };
      return json(state);
    }
    if (url === "/api/local-model" && method === "DELETE") { state = fresh; return json(state); }
    if (url === "/api/local-model") return json(state);
    if (url === "/api/local-providers/key") {
      if (connect) return json(connect.body, connect.status);
      const models = body.provider === "openai" ? ["gpt-5-nano", "gpt-5"] : [];
      providers = providers.map((p) => p.provider === body.provider ? { ...p, connected: true, active: true, models, model: models[0] ?? null }
        : { ...p, active: false });
      state = { ...state, chosen: true, active: { ...toml, provider: body.provider, source: "saved" } };
      return json({ provider: body.provider, present: true, check: "ok", models });
    }
    if (url === "/api/local-providers/model") {
      providers = providers.map((p) => p.provider === body.provider ? { ...p, model: body.model } : p);
    }
    if (url.startsWith("/api/local-providers")) return json({ active: "gemini", providers, daily_token_cap: null });
    return json({ error: { code: "not_found", message: "" } }, 404);
  }));
  return calls;
}
afterEach(() => { vi.unstubAllGlobals(); });

const card = (name: string) => screen.getByRole("radio", { name: new RegExp(`^${name}`) });
async function choose(name: string) {
  await userEvent.click(card(name));
  await userEvent.click(screen.getByRole("button", { name: ONBOARD.continue }));
}
const setup = (onDone = vi.fn()) => { render(<ProviderSetup reason="missing" onDone={onDone} />); return onDone; };

test("local mode: the three providers and a fourth card for a model on this computer", () => {
  serve();
  setup();
  expect(screen.getAllByRole("radio").map((r) => (r as HTMLInputElement).value)).toEqual(["gemini", "anthropic", "openai", "local"]);
  expect(card(ONBOARD.localName)).toBeInTheDocument();
  expect(screen.getByText(ONBOARD.localFooter)).toBeInTheDocument();
});

test("the local step: the server's models in a list, Ollama's address suggested, the rest under Advanced; one action", async () => {
  const calls = serve();
  const onDone = setup();
  await choose(ONBOARD.localName);
  await waitFor(() => expect(screen.getByLabelText(LOCAL_MODEL.addressLabel)).toHaveValue(OLLAMA));
  const model = screen.getByLabelText(LOCAL_MODEL.modelLabel);
  expect(model.tagName).toBe("SELECT");
  expect(model).toHaveValue("qwen:3b");
  expect(screen.getByText(ONBOARD.advanced).closest("details")).not.toHaveAttribute("open");
  await userEvent.selectOptions(model, "llama3");
  await userEvent.click(screen.getByRole("button", { name: LOCAL_MODEL.use }));
  await waitFor(() => expect(onDone).toHaveBeenCalled());
  const body = { base_url: OLLAMA, model: "llama3", reasoning: "auto" };
  expect(calls.find((c) => c.url === "/api/local-model/test")!.body).toEqual(body);
  expect(calls.find((c) => c.method === "PUT")!.body).toEqual(body);
});

test("no server answering: the model is typed; a failed test says why and saves nothing", async () => {
  const calls = serve({ list: { base_url: "http://localhost:8080/v1", answered: false, models: [] },
    test: { ok: false, message: "Couldn't reach a server." } });
  const onDone = setup();
  await choose(ONBOARD.localName);
  expect(await screen.findByText(LOCAL_MODEL.noAnswer)).toBeInTheDocument();
  typeInto(screen.getByLabelText(LOCAL_MODEL.modelLabel), "mine");
  await userEvent.click(screen.getByRole("button", { name: LOCAL_MODEL.use }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't reach a server.");
  expect(calls.some((c) => c.method === "PUT")).toBe(false);
  expect(onDone).not.toHaveBeenCalled();
});

test("a cloud key is connected on this computer, with OpenAI's model picker", async () => {
  const calls = serve();
  const onDone = setup();
  await choose("OpenAI");
  typeInto(screen.getByLabelText(PROVIDERS.fieldLabel("OpenAI")), "sk-proj-FAKEfakeFAKEfakeFAKEfake");
  await userEvent.click(screen.getByRole("button", { name: ONBOARD.check }));
  await userEvent.selectOptions(await screen.findByLabelText(PROVIDERS.modelLabel), "gpt-5");
  await userEvent.click(screen.getByRole("button", { name: PROVIDERS.startReading }));
  expect(onDone).toHaveBeenCalled();
  expect(calls.find((c) => c.url === "/api/local-providers/key")!.body).toEqual({ provider: "openai", key: "sk-proj-FAKEfakeFAKEfakeFAKEfake" });
  expect(calls.find((c) => c.url === "/api/local-providers/model")!.body).toEqual({ provider: "openai", model: "gpt-5" });
  expect(calls.some((c) => c.url.startsWith("/api/me/"))).toBe(false);
});

test("an environment variable beats the file: it says so and takes no key", async () => {
  const calls = serve({ rows: { anthropic: { env: "ANTHROPIC_API_KEY", connected: true } } });
  setup();
  await waitFor(() => expect(calls.some((c) => c.url === "/api/local-providers")).toBe(true));
  await choose("Claude");
  expect(await screen.findByText(ONBOARD.envKey("ANTHROPIC_API_KEY", "Claude"))).toBeInTheDocument();
  expect(screen.queryByLabelText(PROVIDERS.fieldLabel("Claude"))).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: ONBOARD.useProvider("Claude") }));
  expect(await screen.findByText(ONBOARD.connected("Claude"))).toBeInTheDocument();
  expect(calls.find((c) => c.url === "/api/local-providers/key")!.body).toEqual({ provider: "anthropic" });
});

test("a key already on this computer can be used as it is; the server's refusal is shown", async () => {
  const calls = serve({ rows: { gemini: { connected: true } },
    connect: { status: 400, body: { error: { code: "key_file", message: "refusing to read it" } } } });
  setup();
  await waitFor(() => expect(calls.some((c) => c.url === "/api/local-providers")).toBe(true));
  await choose("Gemini");
  await userEvent.click(await screen.findByRole("button", { name: ONBOARD.useSaved }));
  expect(await screen.findByRole("alert")).toHaveTextContent("refusing to read it");
});

test("an unreachable server: the local step with its message; choose another provider goes back to the cards", async () => {
  serve();
  const onDone = vi.fn();
  render(<ProviderSetup reason="unreachable" server="ollama" address="http://localhost:11434" onDone={onDone} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Ollama isn\u2019t running at http://localhost:11434");
  await userEvent.click(screen.getByRole("button", { name: LOCAL_MODEL.tryAgain }));
  expect(onDone).toHaveBeenCalled();
  await userEvent.click(screen.getByRole("button", { name: ONBOARD.anotherProvider }));
  expect(screen.getAllByRole("radio")).toHaveLength(4);
});

test("Settings: what runs now, the same cards, and switching back to lore.toml", async () => {
  serve();
  render(<LocalProviderSettings />);
  const now = await screen.findByTestId("local-active");
  expect(now).toHaveTextContent("Gemini");
  expect(screen.getByRole("heading", { name: ONBOARD.chooseSettings })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: LOCAL_MODEL.remove })).toBeNull();
  await choose(ONBOARD.localName);
  await waitFor(() => expect(screen.getByLabelText(LOCAL_MODEL.addressLabel)).toHaveValue(OLLAMA));
  await userEvent.click(screen.getByRole("button", { name: LOCAL_MODEL.use }));
  expect(await screen.findByText(LOCAL_MODEL.saved)).toBeInTheDocument();
  await waitFor(() => expect(screen.getByTestId("local-active")).toHaveTextContent(`Local model · qwen:3b · at ${OLLAMA}`));
  await userEvent.click(screen.getByRole("button", { name: LOCAL_MODEL.remove }));
  expect(await screen.findByText(LOCAL_MODEL.removed)).toBeInTheDocument();
  expect(within(screen.getByTestId("local-active")).getByText(/Gemini/)).toBeInTheDocument();
});

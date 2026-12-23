"""Connecting Gemini, Claude or OpenAI from the web app (local mode): the key
checked, one line of its key file written, the choice saved over lore.toml,
no restart; an environment variable beats the file; none of it in multi mode.
Fake checkers and a throwaway HOME: no network, no real keys."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from lore.central.keys import CHECK_INVALID, CHECK_OK, CHECK_UNAVAILABLE, CheckResult
from lore.config import LoreConfig, read_saved_llm, saved_llm_path, with_saved_llm
from lore.inference.providers import factory
from lore.web.app import create_app

GEMINI_KEY = "AIzaFAKEfakeFAKEfakeFAKEfakeFAKEfake123"
CLAUDE_KEY = "sk-ant-api03-FAKEfakeFAKEfakeFAKEfakeFAKEfake-AAAA"
OPENAI_KEY = "sk-proj-FAKEfakeFAKEfakeFAKEfakeFAKEfake"
OTHER = "LORE_LLM_API_KEY=keep-me"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for name in ("LORE_MULTI_USER", "LORE_LLM_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY",
                 "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    # Whether this machine runs Ollama must not decide a test.
    monkeypatch.setattr("lore.web.app.unreachable_server", lambda cfg: None)
    return tmp_path / "home" / ".config" / "lore"


class Checker:
    def __init__(self, result=CHECK_OK):
        self.result, self.keys = result, []

    def check(self, key):
        self.keys.append(key)
        return self.result


def client(tmp_path, transport=None, **checkers):
    config = LoreConfig(data_dir=tmp_path / "data")
    config.ensure_dirs()
    checks = {"gemini": Checker(), "anthropic": Checker(CheckResult(CHECK_OK, ["claude-sonnet-5-5"])),
              "openai": Checker(CheckResult(CHECK_OK, ["gpt-5", "gpt-5-nano"])), **checkers}
    app = create_app(config, local_key_checkers=checks,
                     local_model_transport=httpx.MockTransport(transport or refused))
    return TestClient(app, base_url="http://127.0.0.1:8766"), config, checks


def refused(request):
    raise httpx.ConnectError("refused", request=request)


def connect(c, provider, key=None):
    body = {"provider": provider, **({"key": key} if key else {})}
    return c.put("/api/local-providers/key", json=body)


def test_a_key_is_checked_saved_and_used_without_a_restart(tmp_path, home):
    c, config, checks = client(tmp_path)
    assert c.get("/api/prefs").json()["provider"] == "ready"  # the default: Ollama
    r = connect(c, "gemini", f"  {GEMINI_KEY} ")
    assert r.status_code == 200, r.text
    assert r.json()["check"] == "ok" and GEMINI_KEY not in r.text
    assert checks["gemini"].keys == [GEMINI_KEY]
    path = home / "gemini.env"
    assert path.read_text() == f"GEMINI_API_KEY={GEMINI_KEY}\n"
    assert path.stat().st_mode & 0o777 == 0o600
    used = with_saved_llm(config)
    assert (used.llm.provider, used.extraction_provider, used.synthesis.provider) == ("gemini",) * 3
    listed = c.get("/api/local-providers")
    assert GEMINI_KEY not in listed.text
    assert [(p["provider"], p["connected"], p["active"]) for p in listed.json()["providers"]] == [
        ("gemini", True, True), ("anthropic", False, False), ("openai", False, False)]
    state = c.get("/api/local-model").json()
    assert state["chosen"] and state["saved"] is None and state["active"]["provider"] == "gemini"
    assert c.get("/api/prefs").json()["provider"] == "ready"


def test_switching_provider_keeps_other_lines_and_picks_the_model(tmp_path, home):
    home.mkdir(parents=True)
    (home / "gemini.env").write_text(f"{OTHER}\nGEMINI_API_KEY=old\n# a note\n")
    (home / "gemini.env").chmod(0o600)
    c, config, _ = client(tmp_path)
    assert connect(c, "gemini", GEMINI_KEY).status_code == 200
    assert (home / "gemini.env").read_text() == f"{OTHER}\nGEMINI_API_KEY={GEMINI_KEY}\n# a note\n"
    assert connect(c, "openai", OPENAI_KEY).status_code == 200
    assert with_saved_llm(config).llm.provider == "openai"
    assert with_saved_llm(config).llm.model == "gpt-5-nano"  # the suggested one
    out = c.put("/api/local-providers/model", json={"provider": "openai", "model": "gpt-5"}).json()
    openai = out["providers"][2]
    assert (openai["model"], openai["models"], openai["active"]) == ("gpt-5", ["gpt-5", "gpt-5-nano"], True)
    assert c.put("/api/local-providers/model",
                 json={"provider": "openai", "model": "nope"}).status_code == 400
    # the same key again, without pasting: the model chosen stays
    assert connect(c, "openai").status_code == 200
    assert read_saved_llm(config.data_dir).model == "gpt-5"
    assert connect(c, "anthropic", CLAUDE_KEY).status_code == 200
    assert with_saved_llm(config).llm.provider == "anthropic"
    assert factory.credentials(with_saved_llm(config)).key == CLAUDE_KEY
    # removing the choice goes back to lore.toml
    c.delete("/api/local-model")
    assert with_saved_llm(config).llm.provider == "gemini"
    assert with_saved_llm(config).extraction_provider == "ollama"


@pytest.mark.parametrize("provider,variable,key", [
    ("gemini", "GOOGLE_API_KEY", GEMINI_KEY), ("anthropic", "ANTHROPIC_API_KEY", CLAUDE_KEY)])
def test_an_environment_variable_beats_the_file(tmp_path, home, monkeypatch, provider, variable, key):
    monkeypatch.setenv(variable, "from-the-environment")
    c, config, checks = client(tmp_path)
    r = connect(c, provider, key)
    assert r.status_code == 409 and variable in r.json()["error"]["message"]
    assert key not in r.text and not (home / f"{provider}.env").exists()
    rows = {p["provider"]: p for p in c.get("/api/local-providers").json()["providers"]}
    assert rows[provider]["env"] == variable and rows[provider]["connected"]
    assert connect(c, provider).status_code == 200  # choosing it needs no key
    assert checks[provider].keys == ["from-the-environment"]
    assert read_saved_llm(config.data_dir).provider == provider


def test_refusals_save_nothing_and_never_echo_the_key(tmp_path, home):
    c, config, _ = client(tmp_path, anthropic=Checker(CheckResult(CHECK_INVALID, [])),
                          openai=Checker(CheckResult(CHECK_UNAVAILABLE, [])))
    for provider, key, code in (("anthropic", CLAUDE_KEY, "key_invalid"), ("anthropic", "oops", "key_format"),
                                ("openai", OPENAI_KEY, "no_models"), ("gemini", None, "key_missing")):
        r = connect(c, provider, key)
        assert r.json()["error"]["code"] == code, r.text
        assert key is None or key not in r.text
    assert connect(c, "openai_compatible", "x").status_code == 400
    assert not home.exists() and not saved_llm_path(config.data_dir).exists()


def test_a_key_that_could_not_be_checked_is_saved_with_a_warning(tmp_path, home):
    c, _, _ = client(tmp_path, gemini=Checker(CHECK_UNAVAILABLE))
    r = connect(c, "gemini", GEMINI_KEY).json()
    assert r["check"] == "unavailable" and "couldn't confirm" in r["warning"]


def test_a_saved_file_from_before_still_means_the_local_model(tmp_path, home):
    _, config, _ = client(tmp_path)
    saved_llm_path(config.data_dir).write_text(json.dumps(
        {"base_url": "http://localhost:8080/v1", "model": "qwen", "fast_model": "", "reasoning": "off"}))
    llm = with_saved_llm(config).llm
    assert (llm.provider, llm.model, llm.reasoning) == ("openai_compatible", "qwen", "off")


def test_key_lines_are_removed_alone(tmp_path):
    path = tmp_path / "llm.env"
    path.write_text(f"A=1\n{OTHER}\n")
    factory.save_key_line(path, "LORE_LLM_API_KEY", None)
    assert path.read_text() == "A=1\n" and path.stat().st_mode & 0o777 == 0o600
    factory.save_key_line(path, "A", None)
    assert not path.exists()


def test_the_local_server_lists_its_models(tmp_path, home):
    asked = []

    def ollama(request):
        asked.append(str(request.url))
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen:3b"}]})
        return httpx.Response(404)

    c, config, _ = client(tmp_path, transport=ollama)
    out = c.post("/api/local-model/models", json={"base_url": ""}).json()
    assert out == {"base_url": config.ollama.host.rstrip("/") + "/v1", "answered": True,
                   "models": ["qwen:3b"]}

    def openai_style(request):
        return httpx.Response(200, json={"data": [{"id": "b"}, {"id": "a"}]})

    c, _, _ = client(tmp_path, transport=openai_style)
    out = c.post("/api/local-model/models", json={"base_url": "http://localhost:1234/v1"}).json()
    assert out["models"] == ["a", "b"] and out["base_url"] == "http://localhost:1234/v1"


def test_no_server_answering_is_the_default_address_and_no_models(tmp_path, home):
    c, _, _ = client(tmp_path)
    assert c.post("/api/local-model/models", json={}).json() == {
        "base_url": "http://localhost:8080/v1", "answered": False, "models": []}


def test_not_in_multi_mode(tmp_path, home):
    from tests.auth_fixtures import make_app, sign_in
    from tests.central_fixtures import central_sessions
    sessions, _ = central_sessions(tmp_path, users=("alice",))
    app = make_app(LoreConfig(data_dir=tmp_path / "root"), sessions)
    alice = sign_in(app, sessions, "alice")
    assert alice.get("/api/local-providers").status_code == 404
    for path in ("/api/local-providers/key", "/api/local-providers/model"):
        assert alice.put(path, json={"provider": "gemini", "key": GEMINI_KEY}).status_code in (404, 405)
    assert alice.post("/api/local-model/models", json={}).status_code in (404, 405)
    assert not home.exists() and not saved_llm_path(tmp_path / "root").exists()

"""A self-hosted model chosen in the web app (local mode only). The cloud
providers are connected in lore.web.local_providers.

Routes (never mounted in multi mode, where the provider is refused anyway:
a server-side base URL that users steer would reach the server's network):
- GET /api/local-model: what runs the model steps now (`active`: provider,
  model, base URL, and `source`: "saved" in the app or "lore.toml"), whether
  anything was chosen in the app (`chosen`), the saved local model if any
  (`saved`, with `has_key`, never the key), what lore.toml says (`file`), and
  the default address.
- POST /api/local-model/models {base_url?, key?}: the models the server there
  offers; with no address, Ollama's when it answers, else the default.
- POST /api/local-model/test {base_url, model, key?}: one tiny structured
  call; {ok: true, seconds} or {ok: false, message} in plain words. Without
  a key in the body the saved one (if any) is used.
- PUT /api/local-model {base_url, model, fast_model?, key?, clear_key?}:
  save it; from then on it overrides lore.toml's [lore.llm] and runs every
  model step (lore.config.with_saved_llm). A key goes to its line in
  ~/.config/lore/llm.env (mode 600), where lore.toml's setup reads it too.
- DELETE /api/local-model: forget it; lore.toml applies again as written.

The local app answers only its own page on this machine (web.security
OriginGuard), so no other page can point LORE at another server.
"""
from __future__ import annotations

import os
import time
from collections.abc import Callable

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from lore.config import LlmConfig, LoreConfig, read_saved_llm, remove_saved_llm, write_saved_llm
from lore.inference.gemini import GeminiKeyFileError
from lore.inference.providers import factory
from lore.inference.providers.base import (
    OPENAI_COMPATIBLE,
    ProviderError,
    ProviderKeyError,
    REASONING_CHOICES,
    ProviderOutputError,
    ProviderOutputLimitError,
    ProviderTransportError,
)

DEFAULT_BASE_URL = "http://localhost:8080/v1"
# A first request may load the model into memory: allow for it, but not forever.
TEST_TIMEOUT_S = 180.0
KEY_VARIABLE = factory.KEY_VARIABLES[OPENAI_COMPATIBLE]


class _Ping(BaseModel):
    ok: bool


PING_PROMPT = 'This is a connection test. Reply with the JSON object {"ok": true}.'


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status,
                        headers={"Cache-Control": "no-store"})


def _key_path():
    return factory.key_file(OPENAI_COMPATIBLE)


def saved_key() -> str | None:
    try:
        return factory.local_key(OPENAI_COMPATIBLE, env={})
    except (GeminiKeyFileError, OSError):
        return None


def write_key(key: str | None) -> None:
    """Set the server's key in ~/.config/lore/llm.env, or remove it (None)."""
    factory.save_key_line(_key_path(), KEY_VARIABLE, key)


def _describe(llm: LlmConfig) -> dict:
    return {"provider": llm.provider, "model": llm.model or None,
            "fast_model": llm.fast_model or None, "base_url": llm.base_url or None,
            "reasoning": llm.reasoning}


def state(config: LoreConfig) -> dict:
    saved = read_saved_llm(config.data_dir)
    file = config.file_config.llm
    active = _describe(saved if saved is not None else file)
    # The address and model to pre-fill are a local server's, never a cloud choice's.
    if saved is not None and saved.provider != OPENAI_COMPATIBLE:
        saved_local = None
    else:
        saved_local = saved
    active["source"] = "saved" if saved is not None else "lore.toml"
    return {
        "active": active,
        "chosen": saved is not None,
        "saved": None if saved_local is None else {**_describe(saved_local),
                                                   "has_key": bool(saved_key())},
        "file": _describe(file),
        "default_base_url": DEFAULT_BASE_URL,
    }


def plain_error(exc: BaseException, base_url: str, model: str) -> str:
    """What went wrong, in words a reader can act on."""
    if isinstance(exc, ProviderTransportError):
        return (f"Couldn't reach a server at {base_url}. Check the address and that the"
                " server is running.")
    if isinstance(exc, ProviderKeyError):
        return "The server refused the key. Check it, or leave it empty if the server needs none."
    if isinstance(exc, ProviderOutputLimitError):
        return str(exc)
    if isinstance(exc, ProviderOutputError):
        return (f"The server answered, but {model} didn't return the JSON LORE asked for."
                " A larger or instruction-tuned model may do better.")
    if isinstance(exc, ProviderError):
        return f"The server said: {str(exc)}"
    return f"The test failed: {type(exc).__name__}: {exc}"


def _body(raw: dict) -> tuple[str, str, str, str] | JSONResponse:
    base_url = raw.get("base_url")
    model = raw.get("model")
    fast = raw.get("fast_model") or ""
    if not isinstance(base_url, str) or not base_url.strip().startswith(("http://", "https://")):
        return _error(400, "bad_request", "The server address starts with http:// or https://,"
                                          f" for example {DEFAULT_BASE_URL}.")
    if not isinstance(model, str) or not model.strip():
        return _error(400, "bad_request", "Name the model, as the server knows it.")
    if not isinstance(fast, str):
        return _error(400, "bad_request", "The model for short steps is a name.")
    reasoning = raw.get("reasoning") or "auto"
    if reasoning not in ("auto", *REASONING_CHOICES):
        return _error(400, "bad_request", "Reasoning is off, low or default.")
    return base_url.strip(), model.strip(), fast.strip(), reasoning


async def _json(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        body = None
    return body if isinstance(body, dict) else {}


LIST_TIMEOUT_S = 2.0


async def list_models(base_url: str, key: str | None, transport=None) -> list[str] | None:
    """The models a server at `base_url` offers: OpenAI's GET /models, else
    Ollama's /api/tags. None when nothing answers there."""
    base = base_url.rstrip("/")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    answered = False
    urls = ((f"{base}/models", "data", "id"),
            (f"{base.removesuffix('/v1')}/api/tags", "models", "name"))
    async with httpx.AsyncClient(timeout=LIST_TIMEOUT_S, transport=transport) as http:
        for url, listed, field in urls:
            try:
                response = await http.get(url, headers=headers)
                answered = True
                if response.status_code != 200:
                    continue
                found = [str(m[field]) for m in response.json()[listed]]
            except (httpx.HTTPError, httpx.InvalidURL):
                if not answered:
                    break
                continue
            except (ValueError, KeyError, TypeError):
                continue
            if found:
                return sorted(found)
    return [] if answered else None


async def find_server(raw: dict, key: str | None, ollama_host: str,
                      fallback: str, transport=None) -> dict:
    """{base_url, answered, models} for the address asked about; with none
    asked, Ollama's when it answers, else `fallback`."""
    asked = raw.get("base_url")
    if isinstance(asked, str) and asked.strip():
        if not asked.strip().startswith(("http://", "https://")):
            return {"base_url": asked.strip(), "answered": False, "models": []}
        base_url = asked.strip()
    else:
        ollama = ollama_host.rstrip("/") + "/v1"
        base_url = (ollama if await list_models(ollama, None, transport) is not None
                    else fallback)
    models = await list_models(base_url, key, transport)
    return {"base_url": base_url, "answered": models is not None, "models": models or []}


def build_local_model_router(config_of: Callable[[Request], LoreConfig], *,
                             transport=None) -> APIRouter:
    """`config_of(request)`: the local library's configuration. `transport`
    is the HTTP transport the test call uses (tests fake it)."""
    router = APIRouter()

    @router.get("/api/local-model")
    def get_local_model(request: Request):
        return JSONResponse(state(config_of(request)), headers={"Cache-Control": "no-store"})

    @router.post("/api/local-model/models")
    async def local_models(request: Request):
        raw = await _json(request)
        key = raw.get("key") if isinstance(raw.get("key"), str) and raw.get("key") else saved_key()
        found = await find_server(raw, key, config_of(request).ollama.host,
                                  DEFAULT_BASE_URL, transport)
        return JSONResponse(found, headers={"Cache-Control": "no-store"})

    @router.post("/api/local-model/test")
    async def test_local_model(request: Request):
        from lore.inference.providers.openai_compatible import OpenAICompatibleTextModel
        raw = await _json(request)
        parsed = _body(raw)
        if isinstance(parsed, JSONResponse):
            return parsed
        base_url, model, _fast, reasoning = parsed
        key = raw.get("key") if isinstance(raw.get("key"), str) and raw.get("key") else saved_key()
        client = OpenAICompatibleTextModel(key, base_url=base_url, model=model,
                                           reasoning=reasoning, timeout=TEST_TIMEOUT_S, transport=transport)
        started = time.monotonic()
        try:
            await client.generate_json(PING_PROMPT, _Ping)
        except Exception as exc:  # noqa: BLE001 - every failure is shown in words
            return JSONResponse({"ok": False, "message": plain_error(exc, base_url, model)},
                                headers={"Cache-Control": "no-store"})
        finally:
            await client.aclose()
        return JSONResponse({"ok": True, "model": model,
                             "seconds": round(time.monotonic() - started, 1)},
                            headers={"Cache-Control": "no-store"})

    @router.put("/api/local-model")
    async def put_local_model(request: Request):
        raw = await _json(request)
        parsed = _body(raw)
        if isinstance(parsed, JSONResponse):
            return parsed
        base_url, model, fast, reasoning = parsed
        config = config_of(request)
        try:
            write_saved_llm(config.data_dir, base_url, model, fast, reasoning)
        except ValueError as exc:
            return _error(400, "bad_request", str(exc))
        key = raw.get("key")
        if isinstance(key, str) and key.strip():
            write_key(key.strip())
        elif raw.get("clear_key") is True:
            write_key(None)
        return JSONResponse(state(config_of(request)), headers={"Cache-Control": "no-store"})

    @router.delete("/api/local-model")
    def delete_local_model(request: Request):
        config = config_of(request)
        remove_saved_llm(config.data_dir)
        return JSONResponse(state(config_of(request)), headers={"Cache-Control": "no-store"})

    return router

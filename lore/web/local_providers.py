"""Connecting Gemini, Claude or OpenAI from the web app, local mode only.

Never mounted in multi mode (each user has their own sealed key there). The
shapes are the hosted ones (lore.web.keys), so the app uses the same screens:
- GET /api/local-providers: every provider, whether a key is there for it
  (`env`: the environment variable holding it, which beats the key file),
  its models, and which one is active. Never a key.
- PUT /api/local-providers/key {provider, key?}: check the key (the one
  given, else the one already there), save a given one to its line in
  ~/.config/lore/<provider>.env (mode 600, other lines kept), and make the
  provider the chosen one (llm.json, lore.config.with_saved_llm).
- PUT /api/local-providers/model {provider, model?, fast_model?}.

The local app answers only its own page on this machine (web.security
OriginGuard). DELETE /api/local-model forgets the choice.
"""
from __future__ import annotations

import os
from collections.abc import Callable, Mapping

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from lore.central import keys as K
from lore.config import LoreConfig, read_saved_llm, saved_llm_models, write_saved_llm
from lore.inference import gemini
from lore.inference.gemini import GeminiKeyFileError
from lore.inference.providers import factory, roles
from lore.inference.providers.base import ANTHROPIC, GEMINI, LABELS, OPENAI, PROVIDERS


def _key_place(provider: str) -> tuple:
    """(key file, the variable its line sets, the environment variable set now)."""
    if provider == GEMINI:
        return gemini.default_key_file(), "GEMINI_API_KEY", gemini.env_key_variable()
    variable = factory.KEY_VARIABLES[provider]
    env = variable if (os.environ.get(variable) or "").strip() else None
    return factory.key_file(provider), variable, env


def _current_key(provider: str) -> str | None:
    """The key model calls would use now (GeminiKeyFileError for an unsafe file)."""
    if provider == GEMINI:
        return gemini.resolve_api_key(key_file=gemini.default_key_file())
    return factory.local_key(provider)


def _has_key(provider: str) -> bool:
    try:
        return bool(_current_key(provider))
    except (GeminiKeyFileError, OSError):
        return False


def _reply(body: dict, status: int = 200) -> JSONResponse:
    return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})


def _error(status: int, code: str, message: str) -> JSONResponse:
    return _reply({"error": {"code": code, "message": message}}, status)


def state(config: LoreConfig) -> dict:
    saved = read_saved_llm(config.data_dir)
    llm = saved if saved is not None else config.file_config.llm
    listed = saved_llm_models(config.data_dir)
    out = []
    for provider in PROVIDERS:
        active = provider == llm.provider
        models = (list(roles.ANTHROPIC_MODELS) if provider == ANTHROPIC
                  else listed if active and provider == OPENAI else [])
        out.append({
            "provider": provider, "connected": _has_key(provider), "active": active,
            "env": _key_place(provider)[2], "models": models,
            "model": (llm.model or K.default_model(provider, models)) if active else None,
            "fast_model": (llm.fast_model or None) if active else None,
            "last4": None, "added_at": None, "last_ok_at": None, "last_error": None,
        })
    return {"active": llm.provider, "providers": out, "daily_token_cap": None}


async def _json(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        body = None
    return body if isinstance(body, dict) else {}


def build_local_providers_router(config_of: Callable[[Request], LoreConfig], *,
                                 checkers: Mapping[str, object] | None = None) -> APIRouter:
    router = APIRouter()
    checks: dict = {GEMINI: K.GeminiKeyChecker(), ANTHROPIC: K.AnthropicKeyChecker(),
                    OPENAI: K.OpenAIKeyChecker(), **(checkers or {})}

    @router.get("/api/local-providers")
    def get_providers(request: Request):
        return _reply(state(config_of(request)))

    # Sync: the provider's SDK call runs on a worker thread.
    def connect(config: LoreConfig, provider: str, given: object) -> JSONResponse:
        name = LABELS[provider]
        path, variable, env = _key_place(provider)
        typed = None
        if isinstance(given, str) and given.strip():
            if env:
                return _error(409, "env_key",
                              f"{env} is set in your environment, so LORE uses that key;"
                              " one saved here would be ignored.")
            try:
                typed = K.normalize_key(given, provider)
            except K.KeyFormatError:
                return _error(400, "key_format",
                              f"That doesn't look like a {name} API key. Copy the whole"
                              " key and paste it again.")
        try:
            key = typed or _current_key(provider)
        except (GeminiKeyFileError, OSError) as exc:
            return _error(400, "key_file", str(exc))
        if not key:
            return _error(400, "key_missing", f"Paste your {name} API key.")
        result = checks[provider].check(key)
        check, models = ((result.status, list(result.models))
                         if isinstance(result, K.CheckResult) else (result, []))
        if check == K.CHECK_INVALID:
            return _error(400, "key_invalid",
                          f"{name} didn't accept that key. Check you copied all of it,"
                          " or create a new one.")
        # The model already chosen for this provider, while the key still offers it.
        saved = read_saved_llm(config.data_dir)
        before = next((c for c in (saved, config.file_config.llm)
                       if c is not None and c.provider == provider), None)
        model, fast = (before.model, before.fast_model) if before else ("", "")
        if provider == OPENAI:
            models = models or saved_llm_models(config.data_dir)
            if models and model not in models:
                model, fast = K.default_model(provider, models) or "", ""
            if not model:  # OpenAI needs a model id and LORE never assumes one
                return _error(503, "no_models",
                              "OpenAI couldn't list your models just now. Try again in a moment.")
        if typed:
            try:
                factory.save_key_line(path, variable, typed)
            except OSError as exc:
                return _error(500, "key_file", f"Couldn't write {path}: {exc.strerror}.")
        write_saved_llm(config.data_dir, model=model, fast_model=fast, provider=provider,
                        models=models if provider == OPENAI else None)
        out = {"provider": provider, "present": True, "last4": None, "added_at": None,
               "last_ok_at": None, "last_error": None, "check": check, "models": models}
        if check != K.CHECK_OK:
            out["warning"] = (f"Saved, but {name} couldn't confirm the key just now (it may be"
                              " busy or out of allowance).")
        return _reply(out)

    @router.put("/api/local-providers/key")
    async def put_key(request: Request):
        from starlette.concurrency import run_in_threadpool
        body = await _json(request)
        provider = body.get("provider")
        if provider not in PROVIDERS:
            return _error(400, "bad_request", "Choose Gemini, Claude or OpenAI.")
        return await run_in_threadpool(connect, config_of(request), provider, body.get("key"))

    @router.put("/api/local-providers/model")
    async def put_model(request: Request):
        body = await _json(request)
        config = config_of(request)
        saved = read_saved_llm(config.data_dir)
        provider, model, fast = body.get("provider"), body.get("model"), body.get("fast_model")
        if saved is None or provider != saved.provider or provider not in (ANTHROPIC, OPENAI):
            return _error(400, "bad_request", "Connect that provider first.")
        models = saved_llm_models(config.data_dir)
        allowed = set(roles.ANTHROPIC_MODELS if provider == ANTHROPIC else models)
        for value in (model, fast):
            if value and value not in allowed:
                return _error(400, "bad_request", "That model isn't offered for this key.")
        write_saved_llm(config.data_dir, provider=provider, models=models,
                        model=model or saved.model,
                        fast_model=saved.fast_model if fast is None else fast)
        return _reply(state(config_of(request)))

    return router

"""Whether the local model server a setup points at answers at all."""
from __future__ import annotations

import httpx

from lore.config import LoreConfig
from lore.diagnose import safe_url
from lore.inference.providers.factory import OPENAI_COMPATIBLE

TIMEOUT_S = 2.0


def unreachable_server(cfg: LoreConfig) -> tuple[str, str] | None:
    """(kind, address) of the model server of the reader's own that processing
    would call and that does not answer; None when it answers, or when the
    model is a cloud one. Any HTTP reply counts as an answer."""
    if cfg.extraction_provider == "ollama":
        kind, base, path = "ollama", cfg.ollama.host, "/api/tags"
    elif cfg.llm.provider == OPENAI_COMPATIBLE:
        kind, base, path = OPENAI_COMPATIBLE, cfg.llm.base_url, "/models"
    else:
        return None
    try:
        httpx.get(base.rstrip("/") + path, timeout=TIMEOUT_S)
    except (httpx.HTTPError, httpx.InvalidURL):
        return kind, safe_url(base)
    return None

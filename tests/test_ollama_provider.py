import json

import httpx
import pytest
from pydantic import BaseModel

from lore.config import OllamaConfig
from lore.extract.schemas import MAX_OUTPUT_TOKENS
from lore.inference.base import ProviderOutputError
from lore.inference.ollama import _TRUNCATION_HINT_CHARS, OllamaProvider


class Answer(BaseModel):
    city: str


def _provider_with(handler) -> OllamaProvider:
    transport = httpx.MockTransport(handler)
    provider = OllamaProvider(OllamaConfig())
    provider._client = httpx.AsyncClient(
        transport=transport, base_url=provider._client.base_url
    )
    return provider


@pytest.mark.asyncio
async def test_generate_parses_structured_output() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["model"] == "qwen2.5:3b-instruct-q4_K_M"
        assert body["format"]["properties"]["city"]["type"] == "string"
        assert body["stream"] is False
        return httpx.Response(
            200, json={"message": {"role": "assistant",
                                   "content": '{"city": "Paris"}'}}
        )

    provider = _provider_with(handler)
    result = await provider.generate("Capital of France as JSON.", Answer)
    assert result == Answer(city="Paris")


@pytest.mark.asyncio
async def test_generate_sends_an_explicit_output_cap() -> None:
    # The local tier caps output at MAX_OUTPUT_TOKENS, or the same book
    # dead-letters differently per provider. An
    # uncapped local run also truncates at the model's own default,
    # which is invisible until the JSON fails to parse.
    sent: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent.update(json.loads(request.content))
        return httpx.Response(
            200, json={"message": {"role": "assistant",
                                   "content": '{"city": "Paris"}'}}
        )

    provider = _provider_with(handler)
    await provider.generate("Capital of France as JSON.", Answer)
    assert sent["options"]["num_predict"] == MAX_OUTPUT_TOKENS


@pytest.mark.asyncio
async def test_generate_merges_caller_options_over_the_default() -> None:
    # Query-time selection needs temperature 0 AND seed 0 to be a function
    # of its inputs (see lore/graph/adjudicate.py); extraction must keep
    # sending exactly what it sent before.
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content)["options"])
        return httpx.Response(
            200, json={"message": {"role": "assistant",
                                   "content": '{"city": "Paris"}'}}
        )

    provider = _provider_with(handler)
    await provider.generate("Capital of France as JSON.", Answer)
    await provider.generate("Capital of France as JSON.", Answer,
                            options={"temperature": 0, "seed": 0})
    await provider.generate("Capital of France as JSON.", Answer,
                            options={"num_predict": 64})
    assert sent[0] == {"num_predict": MAX_OUTPUT_TOKENS}
    assert sent[1] == {"num_predict": MAX_OUTPUT_TOKENS, "temperature": 0, "seed": 0}
    assert sent[2] == {"num_predict": 64}


@pytest.mark.asyncio
async def test_generate_raises_provider_output_error_on_malformed_response() -> None:
    # FIX 4: a schema-validation failure must carry the raw text so dead
    # letters stay diagnosable, not just the bare exception string.
    raw = '{"city": 42}'  # wrong type for a required field

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"message": {"role": "assistant", "content": raw}}
        )

    provider = _provider_with(handler)
    with pytest.raises(ProviderOutputError) as exc_info:
        await provider.generate("Capital of France as JSON.", Answer)
    assert exc_info.value.raw_output == raw


@pytest.mark.asyncio
async def test_generate_error_flags_likely_truncation_near_the_cap() -> None:
    # A raw output within ~5% of the MAX_OUTPUT_TOKENS character span is
    # a plausible truncation, not just a malformed model output - this is
    # exactly how the 26 real dead letters looked (6367-8329 chars).
    near_cap = '{"city": "' + "x" * (int(_TRUNCATION_HINT_CHARS) - 10)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"message": {"role": "assistant", "content": near_cap}}
        )

    provider = _provider_with(handler)
    with pytest.raises(ProviderOutputError) as exc_info:
        await provider.generate("Capital of France as JSON.", Answer)
    assert "truncat" in str(exc_info.value).lower()
    assert exc_info.value.raw_output == near_cap


@pytest.mark.asyncio
async def test_generate_error_omits_truncation_hint_when_far_below_cap() -> None:
    # A short malformed response should read as malformed, not truncated.
    raw = '{"city": 42}'  # wrong type, tiny compared to the cap's span

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"message": {"role": "assistant", "content": raw}}
        )

    provider = _provider_with(handler)
    with pytest.raises(ProviderOutputError) as exc_info:
        await provider.generate("Capital of France as JSON.", Answer)
    assert "truncat" not in str(exc_info.value).lower()
    assert exc_info.value.raw_output == raw


@pytest.mark.asyncio
async def test_healthy_false_when_down() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    provider = _provider_with(handler)
    assert await provider.healthy() is False


@pytest.mark.live
@pytest.mark.network
@pytest.mark.asyncio
async def test_live_roundtrip() -> None:
    provider = OllamaProvider(OllamaConfig())
    if not await provider.healthy():
        pytest.skip("ollama not running")
    result = await provider.generate(
        "What is the capital of France? Respond as JSON.", Answer
    )
    assert "paris" in result.city.lower()


async def test_the_request_timeout_defaults_to_120s_and_is_configurable() -> None:
    default = OllamaProvider(OllamaConfig())
    assert default._client.timeout.read == 120.0
    patient = OllamaProvider(OllamaConfig(), timeout=600.0)
    assert patient._client.timeout.read == 600.0
    await default.aclose()
    await patient.aclose()


@pytest.mark.asyncio
async def test_embed_uses_an_openai_compatible_server_when_set(monkeypatch) -> None:
    monkeypatch.setenv("LORE_EMBED_API_KEY", "sk-test")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": [
            {"index": 1, "embedding": [0.0, 1.0] + [0.0] * 766},
            {"index": 0, "embedding": [1.0] + [0.0] * 767}]})

    provider = OllamaProvider(OllamaConfig(embed_base_url="http://gw/v1"))
    provider._embed_client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://gw/v1",
        headers=provider._embed_client.headers)
    assert await provider.embed(["a", "b"], model="m") == [
        [1.0] + [0.0] * 767, [0.0, 1.0] + [0.0] * 766]
    request = seen[0]
    assert request.url == "http://gw/v1/embeddings"
    assert request.headers["authorization"] == "Bearer sk-test"
    assert json.loads(request.content) == {"model": "m", "input": ["a", "b"],
                                           "dimensions": 768}
    await provider.aclose()


@pytest.mark.asyncio
async def test_embed_refuses_vectors_of_the_wrong_width() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.0] * 1024}]})

    provider = OllamaProvider(OllamaConfig(embed_base_url="http://gw/v1"))
    provider._embed_client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://gw/v1")
    with pytest.raises(ValueError, match="m returned 1024 dimensions; LORE needs 768"):
        await provider.embed(["a"], model="m")
    await provider.aclose()


@pytest.mark.asyncio
async def test_embed_asks_in_batches_and_retries_a_timed_out_batch_once() -> None:
    # 2026-12-02: a long book's load embedded thousands of predicates in one
    # request, which timed out on a busy one-CPU server and failed the load.
    from lore.inference import ollama as ollama_mod

    sizes: list[int] = []
    timeouts = {"left": 1}

    def handler(request: httpx.Request) -> httpx.Response:
        texts = json.loads(request.content)["input"]
        sizes.append(len(texts))
        if len(sizes) == 2 and timeouts["left"]:
            timeouts["left"] -= 1
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(200, json={"embeddings": [
            [float(len(t)), 1.0] + [0.0] * 766 for t in texts]})

    provider = OllamaProvider(OllamaConfig())
    provider._client = httpx.AsyncClient(transport=httpx.MockTransport(handler),
                                         base_url="http://ollama")
    texts = [f"t{i}" * (i % 3 + 1) for i in range(ollama_mod.EMBED_BATCH * 2 + 5)]
    vectors = await provider.embed(texts, model="m")
    assert [round(v[0] / v[1], 6) for v in vectors] == [float(len(t)) for t in texts]  # in order
    assert max(sizes) <= ollama_mod.EMBED_BATCH
    assert len(sizes) == 4          # 3 batches, the second asked twice
    await provider.aclose()


def _norm(vector: list[float]) -> float:
    return sum(x * x for x in vector) ** 0.5


@pytest.mark.asyncio
async def test_embed_normalizes_an_openai_compatible_servers_raw_vectors() -> None:
    """llama.cpp's /v1/embeddings may send vectors that are not unit length;
    every score in LORE assumes they are, so `embed` scales them to 1 and
    keeps their direction. `embed_raw` (lore doctor) keeps what was sent."""
    raw = [[3.0, 4.0] + [0.0] * 766, [0.5] * 768]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"object": "list", "model": "nomic-embed-text-v1", "data": [
            {"object": "embedding", "index": i, "embedding": v} for i, v in enumerate(raw)]})

    provider = OllamaProvider(OllamaConfig(embed_base_url="http://llama/v1"))
    provider._embed_client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://llama/v1")
    vectors = await provider.embed(["who is vin", "a passage"], model="nomic-embed-text-v1")
    assert [round(_norm(v), 6) for v in vectors] == [1.0, 1.0]
    assert vectors[0][:2] == pytest.approx([0.6, 0.8])
    assert vectors[1][0] == pytest.approx(1 / 768 ** 0.5)
    assert await provider.embed_raw(["x", "y"], model="m") == raw
    await provider.aclose()


@pytest.mark.asyncio
async def test_embed_normalizes_ollama_vectors_and_keeps_a_zero_vector() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"embeddings": [[0.0, 2.0] + [0.0] * 766, [0.0] * 768]})

    provider = _provider_with(handler)
    unit, zero = await provider.embed(["a", "b"], model="m")
    assert unit == [0.0, 1.0] + [0.0] * 766
    assert zero == [0.0] * 768      # cannot be scaled; matches nothing instead of raising
    await provider.aclose()

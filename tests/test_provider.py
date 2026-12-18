import asyncio
import json
import secrets
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from google import genai
from google.genai import types
from pydantic import SecretStr

from app.errors import ServiceError
from app.provider import Gemini, normalize
from app.schemas import Hit


@pytest.mark.parametrize("vector", [[0.0, 0.0], [1.0], [float("nan"), 1.0], [1.0, float("inf")]])
def test_invalid_vectors_fail_closed(vector):
    with pytest.raises(ServiceError, match="Invalid embedding"):
        normalize(vector, 2)


async def test_no_key_and_timeout(settings):
    provider = Gemini(settings)
    with pytest.raises(ServiceError) as missing:
        await provider.embed(["text"], query=True)
    assert missing.value.status == 503
    settings.model_timeout_seconds = 0.01
    with pytest.raises(ServiceError) as timeout:
        await provider._call(lambda: asyncio.sleep(1))
    assert timeout.value.status == 504


async def test_malformed_model_response_and_batch(settings, monkeypatch):
    provider = Gemini(settings)
    models = Mock(
        embed_content=AsyncMock(return_value=SimpleNamespace(embeddings=[])),
        generate_content=AsyncMock(return_value=SimpleNamespace(text="private upstream payload")),
    )
    monkeypatch.setattr(provider, "_models", lambda: models)
    with pytest.raises(ServiceError, match="Incomplete"):
        await provider.embed(["text"], query=False)
    with pytest.raises(ServiceError) as bad:
        await provider.grade("question", [])
    assert bad.value.status == 502 and "private" not in bad.value.message


async def test_real_sdk_request_shapes_and_transient_retry(settings, monkeypatch):
    # Intercept at the HTTP transport, including the SDK's own retry loop.
    calls = []
    responses = iter(
        [
            {"sufficient": True, "chunk_ids": [1]},
            {"claims": [{"statement": "Blue.", "quote": "Blue.", "chunk_id": 1}]},
            {"answers_question": True, "supported": [True]},
        ]
    )

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            return httpx.Response(503, json={"error": {"code": 503, "message": "try again"}})
        if "requests" in body:
            return httpx.Response(
                200, json={"embeddings": [{"values": [1.0] * 768} for _ in body["requests"]]}
            )
        value = json.dumps(next(responses))
        return httpx.Response(
            200, json={"candidates": [{"content": {"role": "model", "parts": [{"text": value}]}}]}
        )

    settings.gemini_api_key = SecretStr(secrets.token_hex(12))
    provider = Gemini(settings)
    real_client = genai.Client
    with httpx.Client(transport=httpx.MockTransport(handler)) as sync_transport:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as transport:

            def create_client(api_key: str, http_options: types.HttpOptions):
                http_options.httpx_client = sync_transport
                http_options.httpx_async_client = transport
                return real_client(api_key=api_key, http_options=http_options)

            monkeypatch.setattr(genai, "Client", create_client)
            try:
                assert len(await provider.embed(["A", "B"], query=False)) == 2
                assert len(calls) == 2 and calls[0] == calls[1]
                assert calls[0]["requests"][0]["taskType"] == "RETRIEVAL_DOCUMENT"
                hits = [
                    Hit(
                        chunk_id=1,
                        document_id=1,
                        filename="file.md",
                        chunk_index=0,
                        content="Blue.",
                        similarity=0.8,
                    )
                ]
                assert (await provider.grade("color?", hits)).sufficient
                draft = await provider.synthesize("color?", hits)
                assert (await provider.verify("color?", hits, draft)).supported == [True]
                assert all("responseSchema" in body["generationConfig"] for body in calls[2:])
            finally:
                await provider.close()

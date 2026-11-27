"""Streaming providers copy the upstream chunk's ``created`` into ChatCompletionChunk.

ChatCompletionChunk.created is required (src/models/responses.py). DeepSeek and Qwen built chunks
without it, so the first streamed chunk raised a ValidationError and every stream failed.
Live (2026-11-26, deepseek-chat on :8080): "DeepSeek streaming error: 1 validation error for
ChatCompletionChunk created Field required".
"""

from __future__ import annotations

from types import SimpleNamespace

from src.models.requests import ChatCompletionRequest
from src.providers.deepseek import DeepSeekProvider
from src.providers.qwen import QwenProvider

CREATED = 1795765232


def _chunk(content: str | None, finish: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        id="chunk-1",
        model="deepseek-chat",
        created=CREATED,
        choices=[
            SimpleNamespace(
                index=0,
                delta=SimpleNamespace(role="assistant", content=content),
                finish_reason=finish,
            )
        ],
    )


class _FakeStream:
    def __init__(self, chunks):
        self._chunks = list(chunks)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._chunks:
            raise StopAsyncIteration
        return self._chunks.pop(0)


async def test_deepseek_stream_yields_chunks_with_the_upstream_created():
    provider = DeepSeekProvider(api_key="test-key")

    async def create(**_params):
        return _FakeStream([_chunk("o"), _chunk("k", finish="stop")])

    completions = SimpleNamespace(create=create)
    provider._client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    request = ChatCompletionRequest(
        model="deepseek-chat", messages=[{"role": "user", "content": "hi"}], stream=True
    )

    chunks = [c async for c in provider.stream(request)]

    assert [c.choices[0].delta.content for c in chunks] == ["o", "k"]
    assert {c.created for c in chunks} == {CREATED}


def test_qwen_transform_chunk_keeps_the_upstream_created():
    provider = QwenProvider(api_key="test-key")

    chunk = provider._transform_chunk(_chunk("ok", finish="stop"))

    assert chunk.created == CREATED
    assert chunk.choices[0].delta.content == "ok"


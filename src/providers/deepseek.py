"""
DeepSeek Provider - WBS 2.3.6 DeepSeek Adapter

This module implements the DeepSeek provider adapter for the Reasoner model.
DeepSeek's API is OpenAI-compatible, making integration straightforward.

Reference Documents:
- ARCHITECTURE.md: Provider pattern
- https://api-docs.deepseek.com/

Design Patterns:
- Ports and Adapters: DeepSeekProvider implements LLMProvider interface
- Retry with Exponential Backoff: For rate limit and transient errors
"""

import asyncio
import time
from collections.abc import AsyncIterator
from typing import Any

from openai import AsyncOpenAI

from src.core.exceptions import (
    AuthenticationError,
    ProviderError,
    RateLimitError,
)
from src.models.requests import ChatCompletionRequest
from src.models.responses import (
    ChatCompletionChunk,
    ChatCompletionResponse,
    Choice,
    ChoiceMessage,
    ChunkChoice,
    ChunkDelta,
    Usage,
)
from src.providers.base import LLMProvider

# =============================================================================
# DeepSeek Configuration
# =============================================================================

DEEPSEEK_BASE_URL = "https://api.deepseek.com"
PROVIDER_NAME = "deepseek"
DEEPSEEK_API_PREFIX = "deepseek-api/"

SUPPORTED_MODELS = [
    # Chat model - general purpose, structured output
    "deepseek-chat",
    # Reasoner model - best for complex reasoning tasks
    "deepseek-reasoner",
]


class DeepSeekProvider(LLMProvider):
    """
    DeepSeek provider adapter.

    This class implements the LLMProvider interface for DeepSeek's models.
    DeepSeek uses an OpenAI-compatible API, so we can use the OpenAI client.

    The deepseek-reasoner model is particularly good at:
    - Complex reasoning tasks
    - Breaking down problems step-by-step
    - Arbitrating between different viewpoints

    Args:
        api_key: DeepSeek API key.
        max_retries: Maximum retry attempts for transient errors.
        retry_delay: Initial delay between retries (exponential backoff).

    Example:
        >>> provider = DeepSeekProvider(api_key="sk-...")
        >>> response = await provider.complete(request)
        >>> print(response.choices[0].message.content)
    """

    def __init__(
        self,
        api_key: str,
        max_retries: int = 3,
        retry_delay: float = 1.0,
    ) -> None:
        """
        Initialize DeepSeek provider.

        Args:
            api_key: DeepSeek API key.
            max_retries: Maximum retry attempts (default: 3).
            retry_delay: Initial retry delay in seconds (default: 1.0).
        """
        self._api_key = api_key
        self._max_retries = max_retries
        self._retry_delay = retry_delay

        # Initialize OpenAI-compatible client pointing to DeepSeek
        self._client = AsyncOpenAI(
            api_key=api_key,
            base_url=DEEPSEEK_BASE_URL,
        )

    def get_supported_models(self) -> list[str]:
        """Return list of supported DeepSeek models."""
        return list(SUPPORTED_MODELS)

    def supports_model(self, model: str) -> bool:
        """Check if this provider supports the given model."""
        model_lower = model.lower()
        return any(
            model_lower == m or model_lower.startswith(m)
            for m in SUPPORTED_MODELS
        )

    async def complete(
        self,
        request: ChatCompletionRequest,
    ) -> ChatCompletionResponse:
        """
        Execute a chat completion request.

        Args:
            request: The chat completion request.

        Returns:
            ChatCompletionResponse with the model's response.

        Raises:
            AuthenticationError: If API key is invalid.
            RateLimitError: If rate limited by DeepSeek.
            ProviderError: For other API errors.
        """
        return await self._complete_with_retry(request)

    async def _complete_with_retry(
        self,
        request: ChatCompletionRequest,
    ) -> ChatCompletionResponse:
        """Execute completion with retry logic."""
        last_error: Exception | None = None
        
        for attempt in range(self._max_retries):
            try:
                return await self._do_complete(request)
            except RateLimitError as e:
                last_error = e
                if attempt < self._max_retries - 1:
                    delay = self._retry_delay * (2 ** attempt)
                    await asyncio.sleep(delay)
            except ProviderError:
                raise
            except Exception as e:
                last_error = ProviderError(
                    message=f"DeepSeek API error: {e}",
                    provider=PROVIDER_NAME,
                )
                if attempt < self._max_retries - 1:
                    delay = self._retry_delay * (2 ** attempt)
                    await asyncio.sleep(delay)

        raise last_error or ProviderError(
            message="Unknown error during completion",
            provider=PROVIDER_NAME,
        )

    async def _do_complete(
        self,
        request: ChatCompletionRequest,
    ) -> ChatCompletionResponse:
        """Execute the actual completion request."""
        try:
            model = self._resolve_model_name(request.model)
            params = self._build_request_params(request, model)
            response = await self._client.chat.completions.create(**params)
            return self._build_completion_response(response)

        except Exception as e:
            self._raise_appropriate_error(e)

    def _resolve_model_name(self, model: str) -> str:
        """Strip prefix if present (e.g., 'deepseek-api/deepseek-chat' -> 'deepseek-chat')."""
        if model.startswith(DEEPSEEK_API_PREFIX):
            return model[len(DEEPSEEK_API_PREFIX):]
        return model

    def _build_request_params(
        self, request: ChatCompletionRequest, model: str, stream: bool = False
    ) -> dict[str, Any]:
        """Build request parameters for the API call."""
        params: dict[str, Any] = {
            "model": model,
            "messages": [m.model_dump(exclude_none=True) for m in request.messages],
        }
        if stream:
            params["stream"] = True
        if request.temperature is not None:
            params["temperature"] = request.temperature
        if request.max_tokens is not None:
            params["max_tokens"] = request.max_tokens
        if request.top_p is not None:
            params["top_p"] = request.top_p
        if request.stop is not None:
            params["stop"] = request.stop
        if request.tools is not None:
            params["tools"] = [t.model_dump() for t in request.tools]
        if request.tool_choice is not None:
            params["tool_choice"] = request.tool_choice
        return params

    def _extract_choice_content(self, choice) -> str | None:
        """Extract content from a choice, handling reasoner model's reasoning_content.

        Only falls back to reasoning_content when the choice is a plain text response
        (not a tool call) — avoids corrupting tool_calls responses where content is
        intentionally empty.
        """
        # When model made tool calls, content is intentionally None/empty — don't substitute
        has_tool_calls = bool(getattr(choice.message, "tool_calls", None))
        content = choice.message.content or ""
        if not content and not has_tool_calls and hasattr(choice.message, "reasoning_content"):
            content = getattr(choice.message, "reasoning_content", "") or ""
        return content or None

    def _build_completion_response(self, response) -> ChatCompletionResponse:
        """Build ChatCompletionResponse from API response."""
        choices = [
            Choice(
                index=choice.index,
                message=ChoiceMessage(
                    role=choice.message.role,
                    content=self._extract_choice_content(choice),
                    tool_calls=[
                        tc.model_dump() if hasattr(tc, "model_dump") else dict(tc)
                        for tc in choice.message.tool_calls
                    ] if getattr(choice.message, "tool_calls", None) else None,
                ),
                finish_reason=choice.finish_reason,
            )
            for choice in response.choices
        ]

        usage = Usage(
            prompt_tokens=response.usage.prompt_tokens if response.usage else 0,
            completion_tokens=response.usage.completion_tokens if response.usage else 0,
            total_tokens=response.usage.total_tokens if response.usage else 0,
        )

        created = getattr(response, "created", None) or int(time.time())

        return ChatCompletionResponse(
            id=response.id,
            model=response.model,
            created=created,
            choices=choices,
            usage=usage,
        )

    def _raise_appropriate_error(self, e: Exception) -> None:
        """Raise the appropriate error type based on the exception."""
        error_str = str(e).lower()
        if "authentication" in error_str or "api key" in error_str or "401" in error_str:
            raise AuthenticationError(
                message=f"DeepSeek authentication failed: {e}",
                provider=PROVIDER_NAME,
            ) from e
        if "rate" in error_str or "429" in error_str:
            raise RateLimitError(
                message=f"DeepSeek rate limit exceeded: {e}",
            ) from e
        raise ProviderError(
            message=f"DeepSeek API error: {e}",
            provider=PROVIDER_NAME,
        ) from e

    async def stream(
        self,
        request: ChatCompletionRequest,
    ) -> AsyncIterator[ChatCompletionChunk]:
        """
        Stream a chat completion request.

        Args:
            request: The chat completion request.

        Yields:
            ChatCompletionChunk objects as they arrive.
        """
        try:
            model = self._resolve_model_name(request.model)
            params = self._build_request_params(request, model, stream=True)

            stream = await self._client.chat.completions.create(**params)

            async for chunk in stream:
                if not chunk.choices:
                    continue

                delta = chunk.choices[0].delta
                yield ChatCompletionChunk(
                    id=chunk.id,
                    created=chunk.created,
                    model=chunk.model,
                    choices=[
                        ChunkChoice(
                            index=0,
                            delta=ChunkDelta(
                                role=getattr(delta, "role", None),
                                content=getattr(delta, "content", None),
                            ),
                            finish_reason=chunk.choices[0].finish_reason,
                        )
                    ],
                )

        except Exception as e:
            self._raise_streaming_error(e)

    def _raise_streaming_error(self, e: Exception) -> None:
        """Raise the appropriate error type for streaming errors."""
        error_str = str(e).lower()
        if "authentication" in error_str or "api key" in error_str:
            raise AuthenticationError(
                message=f"DeepSeek authentication failed: {e}",
                provider=PROVIDER_NAME,
            ) from e
        if "rate" in error_str or "429" in error_str:
            raise RateLimitError(
                message=f"DeepSeek rate limit exceeded: {e}",
            ) from e
        raise ProviderError(
            message=f"DeepSeek streaming error: {e}",
            provider=PROVIDER_NAME,
        ) from e

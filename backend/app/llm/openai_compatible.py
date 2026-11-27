"""Provider-specific HTTP implementation for OpenAI-compatible chat APIs.

This is the only module that talks to an external model endpoint. It reads the
API key from the environment at call time; keys are never persisted, logged or
included in errors. Tool execution is deliberately absent.
"""

from __future__ import annotations

import json
import os
from typing import Sequence

import httpx

from .base import LLMProvider
from .errors import (
    LLMConfigurationError,
    LLMInvalidResponseError,
    LLMRateLimitError,
    LLMProviderError,
)
from .models import LLMConfig, LLMMessage, LLMResponse, ToolCallProposal, ToolDefinition

__all__ = ["OpenAICompatibleProvider"]

_DEFAULT_BASE_URL = "https://api.openai.com/v1"


class OpenAICompatibleProvider(LLMProvider):
    """Implement the OpenAI chat-completions tool-calling wire format."""

    name = "openai_compatible"

    async def complete(
        self,
        *,
        messages: Sequence[LLMMessage],
        tools: Sequence[ToolDefinition],
        config: LLMConfig,
    ) -> LLMResponse:
        api_key = os.environ.get(config.api_key_env, "").strip()
        if not api_key:
            raise LLMConfigurationError(
                f"LLM execution requires an API key in environment variable "
                f"{config.api_key_env!r}; no deterministic run was substituted"
            )
        base_url = (config.base_url or _DEFAULT_BASE_URL).rstrip("/")
        payload: dict[str, object] = {
            "model": config.model,
            "messages": [
                {"role": message.role, "content": message.content}
                for message in messages
            ],
            "temperature": config.temperature,
            "max_tokens": config.max_tokens,
        }
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.parameters,
                    },
                }
                for tool in tools
            ]
            payload["tool_choice"] = "auto"

        try:
            async with httpx.AsyncClient(timeout=config.timeout_seconds) as client:
                response = await client.post(
                    f"{base_url}/chat/completions",
                    json=payload,
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                )
        except httpx.TimeoutException as exc:
            raise LLMProviderError(
                f"provider request timed out after {config.timeout_seconds}s"
            ) from exc
        except httpx.HTTPError as exc:
            raise LLMProviderError(
                f"provider request failed: {self._safe(str(exc), api_key)}"
            ) from exc

        if response.status_code == 429:
            raise LLMRateLimitError()
        if response.status_code >= 500:
            raise LLMProviderError(
                f"provider returned HTTP {response.status_code}", retryable=True
            )
        if response.status_code >= 400:
            raise LLMProviderError(f"provider returned HTTP {response.status_code}")
        try:
            body = response.json()
            choice = body["choices"][0]
            message = choice["message"]
            tool_calls: list[ToolCallProposal] = []
            for raw_call in message.get("tool_calls") or []:
                function = raw_call["function"]
                arguments = function.get("arguments", "{}")
                parsed = json.loads(arguments) if isinstance(arguments, str) else arguments
                if not isinstance(parsed, dict):
                    raise LLMInvalidResponseError("tool arguments must be a JSON object")
                tool_calls.append(
                    ToolCallProposal(
                        tool=str(function["name"]),
                        arguments=parsed,
                        call_id=raw_call.get("id"),
                    )
                )
            content = message.get("content") or ""
            return LLMResponse(
                text=str(content),
                tool_calls=tool_calls,
                finish=not tool_calls and choice.get("finish_reason") == "stop",
                provider=self.name,
                model=str(body.get("model", config.model)),
            )
        except (KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise LLMInvalidResponseError(
                f"provider response could not be parsed: {type(exc).__name__}"
            ) from exc

    @staticmethod
    def _safe(message: str, api_key: str) -> str:
        return message.replace(api_key, "<redacted>") if api_key else message

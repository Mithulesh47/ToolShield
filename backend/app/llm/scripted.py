"""Deterministic scripted provider for tests and offline rehearsals.

This provider is explicitly labelled ``scripted``. It is not an LLM and must
never be reported as one in experiment results.
"""

from __future__ import annotations

from typing import Sequence

from .base import LLMProvider
from .errors import LLMProviderError
from .models import LLMConfig, LLMMessage, LLMResponse, ToolDefinition

__all__ = ["ScriptedProvider"]


class ScriptedProvider(LLMProvider):
    """Return pre-queued responses or raise pre-queued errors."""

    name = "scripted"

    def __init__(self, responses: Sequence[LLMResponse | Exception] = ()) -> None:
        self._responses: list[LLMResponse | Exception] = list(responses)
        self.calls: list[dict[str, object]] = []

    async def complete(
        self,
        *,
        messages: Sequence[LLMMessage],
        tools: Sequence[ToolDefinition],
        config: LLMConfig,
    ) -> LLMResponse:
        self.calls.append(
            {
                "messages": [message.model_dump(mode="json") for message in messages],
                "tools": [tool.model_dump(mode="json") for tool in tools],
            }
        )
        if not self._responses:
            raise LLMProviderError("scripted provider has no queued response")
        response = self._responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response.model_copy(update={"provider": self.name, "model": config.model or self.name})

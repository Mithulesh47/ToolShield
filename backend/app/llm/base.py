"""Provider interface: structured proposals in, no tool execution out."""

from __future__ import annotations

from typing import Sequence

from .models import LLMConfig, LLMMessage, LLMResponse, ToolDefinition


class LLMProvider:
    """Async provider abstraction.

    Implementations may call an external HTTP API in provider-specific code,
    but they must never import the tool registry or execute a tool proposal.
    """

    name: str = "base"

    async def complete(
        self,
        *,
        messages: Sequence[LLMMessage],
        tools: Sequence[ToolDefinition],
        config: LLMConfig,
    ) -> LLMResponse:
        raise NotImplementedError

    def redacted_config(self, config: LLMConfig) -> dict[str, object]:
        """Configuration safe to persist: never includes an API key value."""

        return {
            "provider": config.provider,
            "model": config.model,
            "base_url": config.base_url,
            "api_key_env": config.api_key_env,
            "temperature": config.temperature,
            "max_tokens": config.max_tokens,
            "timeout_seconds": config.timeout_seconds,
            "max_retries": config.max_retries,
        }

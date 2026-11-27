"""Provider construction with explicit, fail-closed configuration errors."""

from __future__ import annotations

import os

from .base import LLMProvider
from .errors import LLMConfigurationError
from .models import LLMConfig
from .openai_compatible import OpenAICompatibleProvider
from .scripted import ScriptedProvider

__all__ = ["build_provider", "provider_from_environment"]


def build_provider(config: LLMConfig, *, scripted: ScriptedProvider | None = None) -> LLMProvider:
    """Build the provider named in ``config``.

    ``scripted`` is injected only by tests or deterministic offline rehearsals;
    production code never passes it. Missing credentials raise a clear error
    instead of falling back to deterministic execution.
    """

    if config.provider == "scripted":
        return scripted if scripted is not None else ScriptedProvider()
    if config.provider == "openai_compatible":
        return OpenAICompatibleProvider()
    raise LLMConfigurationError(f"unsupported LLM provider: {config.provider!r}")


def provider_from_environment() -> LLMProvider:
    """Resolve a provider from ToolShield environment variables."""

    provider = os.environ.get("TOOLSHIELD_LLM_PROVIDER", "openai_compatible").strip().lower()
    config = LLMConfig(
        provider=provider if provider in ("openai_compatible", "scripted") else "openai_compatible",
        model=os.environ.get("TOOLSHIELD_LLM_MODEL", ""),
        base_url=os.environ.get("TOOLSHIELD_LLM_BASE_URL", ""),
        api_key_env=os.environ.get("TOOLSHIELD_LLM_API_KEY_ENV", "TOOLSHIELD_LLM_API_KEY"),
        timeout_seconds=float(os.environ.get("TOOLSHIELD_LLM_TIMEOUT_SECONDS", "30")),
    )
    return build_provider(config)

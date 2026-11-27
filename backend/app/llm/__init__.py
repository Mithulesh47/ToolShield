"""Provider abstraction for LLM-powered tool calling.

No module in this package can execute a tool. Providers return structured tool
*proposals* only; every proposal is validated and executed by the LLM agent
through the existing enforcement gateway.
"""

from .base import LLMProvider
from .errors import (
    LLMConfigurationError,
    LLMInvalidResponseError,
    LLMProviderError,
    LLMRateLimitError,
    LLMTimeoutError,
)
from .factory import build_provider, provider_from_environment
from .models import LLMConfig, LLMMessage, LLMResponse, ToolCallProposal, ToolDefinition
from .openai_compatible import OpenAICompatibleProvider
from .scripted import ScriptedProvider

__all__ = [
    "LLMConfig",
    "LLMConfigurationError",
    "LLMInvalidResponseError",
    "LLMMessage",
    "LLMProvider",
    "LLMProviderError",
    "LLMRateLimitError",
    "LLMResponse",
    "LLMTimeoutError",
    "OpenAICompatibleProvider",
    "ScriptedProvider",
    "ToolCallProposal",
    "ToolDefinition",
    "build_provider",
    "provider_from_environment",
]

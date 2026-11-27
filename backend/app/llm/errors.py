"""Typed, credential-safe errors for LLM provider interactions."""

from __future__ import annotations

__all__ = [
    "LLMConfigurationError",
    "LLMInvalidResponseError",
    "LLMProviderError",
    "LLMRateLimitError",
    "LLMTimeoutError",
]


class LLMProviderError(RuntimeError):
    """Base error for provider failures; messages never contain credentials."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class LLMConfigurationError(LLMProviderError):
    """No usable provider configuration was found."""


class LLMRateLimitError(LLMProviderError):
    """The provider signalled rate limiting (HTTP 429)."""

    def __init__(self, message: str = "provider rate limit reached") -> None:
        super().__init__(message, retryable=True)


class LLMTimeoutError(LLMProviderError):
    """A provider call exceeded its configured timeout."""

    def __init__(self, message: str = "provider call timed out") -> None:
        super().__init__(message, retryable=False)


class LLMInvalidResponseError(LLMProviderError):
    """The provider returned an unstructured or unparsable response."""

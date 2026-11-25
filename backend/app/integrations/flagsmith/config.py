"""Flagsmith provider configuration and explicit resolver selection.

Credentials are read from environment variables at construction time only.
They are held as ``SecretStr`` values so they cannot be logged accidentally,
and are never stored in experiment configuration or assignment snapshots.
"""

from __future__ import annotations

import os
from enum import Enum
from typing import Any, Callable, Mapping

from pydantic import BaseModel, ConfigDict, SecretStr, field_validator, model_validator

from .errors import AssignmentConfigurationError
from .resolver import AssignmentResolver

__all__ = [
    "API_URL_VARIABLE",
    "ENVIRONMENT_KEY_VARIABLE",
    "RESOLVER_VARIABLE",
    "TIMEOUT_VARIABLE",
    "AssignmentResolverKind",
    "FlagsmithProviderConfig",
    "build_assignment_resolver",
]

ENVIRONMENT_KEY_VARIABLE = "TOOLSHIELD_FLAGSMITH_ENVIRONMENT_KEY"
API_URL_VARIABLE = "TOOLSHIELD_FLAGSMITH_API_URL"
TIMEOUT_VARIABLE = "TOOLSHIELD_FLAGSMITH_REQUEST_TIMEOUT_SECONDS"
RESOLVER_VARIABLE = "TOOLSHIELD_ASSIGNMENT_RESOLVER"


class AssignmentResolverKind(str, Enum):
    """Explicitly supported assignment resolver implementations."""

    LOCAL = "local"
    FLAGSMITH = "flagsmith"


class FlagsmithProviderConfig(BaseModel):
    """In-memory Flagsmith SDK settings; never persisted or logged."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    environment_key: SecretStr
    api_url: str | None = None
    request_timeout_seconds: int = 10

    @field_validator("api_url")
    @classmethod
    def _validate_api_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.startswith(("https://", "http://")):
            raise ValueError("api_url must be an http(s) URL")
        return value

    @field_validator("request_timeout_seconds")
    @classmethod
    def _validate_timeout(cls, value: int) -> int:
        if not 1 <= value <= 300:
            raise ValueError("request_timeout_seconds must be between 1 and 300")
        return value

    @model_validator(mode="after")
    def _validate_key(self) -> "FlagsmithProviderConfig":
        if not self.environment_key.get_secret_value().strip():
            raise ValueError("environment_key must not be blank")
        return self

    @classmethod
    def from_env(
        cls, environ: Mapping[str, str] | None = None
    ) -> "FlagsmithProviderConfig":
        """Build provider settings from environment variables only."""

        env: Mapping[str, str] = os.environ if environ is None else environ
        key = env.get(ENVIRONMENT_KEY_VARIABLE)
        if key is None or not key.strip():
            raise AssignmentConfigurationError(
                "flagsmith environment key is required"
            )

        raw_timeout = env.get(TIMEOUT_VARIABLE)
        timeout = 10
        if raw_timeout is not None and raw_timeout.strip():
            try:
                timeout = int(raw_timeout)
            except (TypeError, ValueError):
                raise AssignmentConfigurationError(
                    "flagsmith request timeout must be an integer"
                ) from None

        api_url = env.get(API_URL_VARIABLE)
        try:
            return cls(
                environment_key=SecretStr(key.strip()),
                api_url=api_url.strip() if api_url and api_url.strip() else None,
                request_timeout_seconds=timeout,
            )
        except ValueError:
            raise AssignmentConfigurationError(
                "flagsmith provider configuration is invalid"
            ) from None


def build_assignment_resolver(
    environ: Mapping[str, str] | None = None,
    *,
    client_factory: Callable[[FlagsmithProviderConfig], Any] | None = None,
    clock: Callable[[], str] | None = None,
) -> AssignmentResolver:
    """Select the assignment resolver explicitly from configuration.

    ``local`` is the deterministic default and requires no credentials.
    ``flagsmith`` requires valid provider configuration and constructs the
    SDK-backed resolver. Selection never falls back to another resolver when
    evaluation fails; failures are signalled to the caller.
    """

    from .adapter import FlagsmithAssignmentResolver
    from .local import LocalAssignmentResolver

    env: Mapping[str, str] = os.environ if environ is None else environ
    raw_kind = env.get(RESOLVER_VARIABLE, AssignmentResolverKind.LOCAL.value)
    try:
        kind = AssignmentResolverKind((raw_kind or "").strip().lower())
    except ValueError:
        raise AssignmentConfigurationError(
            "assignment resolver selection is not supported"
        ) from None

    if kind is AssignmentResolverKind.LOCAL:
        return LocalAssignmentResolver(clock=clock)

    config = FlagsmithProviderConfig.from_env(env)
    return FlagsmithAssignmentResolver.from_config(
        config, client_factory=client_factory, clock=clock
    )

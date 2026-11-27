"""Flagsmith SDK-backed assignment resolver.

This is the only module that imports the Flagsmith SDK, and the import is
lazy so controlled-mode and local-resolver users never require the SDK or
provider credentials. The SDK client is kept behind a narrow protocol-like
boundary: one identity evaluation per assignment resolution.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from ...schemas import EnforcementStrategy
from .config import FlagsmithProviderConfig
from .errors import (
    AssignmentConfigurationError,
    AssignmentResolutionError,
    InvalidAssignmentError,
    MissingAssignmentError,
    UnknownVariantError,
)
from .models import (
    AssignmentRequest,
    AssignmentSource,
    FlagAssignment,
    compute_assignment_fingerprint,
    compute_environment_fingerprint,
)
from .resolver import AssignmentResolver

__all__ = ["FlagsmithAssignmentResolver"]


def _default_clock() -> str:
    return datetime.now(timezone.utc).isoformat()


def _build_sdk_client(config: FlagsmithProviderConfig) -> Any:
    """Construct the official SDK client without leaking credentials."""

    try:
        from flagsmith import Flagsmith
    except ImportError:
        raise AssignmentConfigurationError("flagsmith sdk is not installed") from None
    try:
        return Flagsmith(
            environment_key=config.environment_key.get_secret_value(),
            api_url=config.api_url,
            request_timeout_seconds=config.request_timeout_seconds,
            enable_local_evaluation=False,
            enable_analytics=False,
            default_flag_handler=None,
        )
    except Exception as exc:
        raise AssignmentConfigurationError(
            f"flagsmith sdk initialisation failed ({type(exc).__name__})"
        ) from None


class FlagsmithAssignmentResolver:
    """Resolve one enforcement-strategy assignment from a Flagsmith flag.

    The provider's multivariate value must be a known
    :class:`EnforcementStrategy` value. Missing, disabled, defaulted,
    malformed or unsupported values fail closed without a fallback.
    """

    resolver_version = "flagsmith:1"

    def __init__(
        self,
        client: Any,
        *,
        clock: Callable[[], str] | None = None,
        resolver_version: str | None = None,
    ) -> None:
        self._client = client
        self._clock = clock or _default_clock
        if resolver_version is not None:
            self.resolver_version = resolver_version

    @classmethod
    def from_config(
        cls,
        config: FlagsmithProviderConfig,
        *,
        client_factory: Callable[[FlagsmithProviderConfig], Any] | None = None,
        clock: Callable[[], str] | None = None,
    ) -> "FlagsmithAssignmentResolver":
        factory = client_factory or _build_sdk_client
        return cls(factory(config), clock=clock)

    def resolve(self, request: AssignmentRequest) -> FlagAssignment:
        """Evaluate the requested flag for this experiment's identity."""

        identifier = request.experiment_id
        # Flagsmith identities must carry the shared record source so that a
        # flag rule can distinguish real experiment traffic from demo/shadow.
        traits = {
            request.identity_attribute: request.experiment_id,
            "source": request.source.value,
        }
        try:
            flags = self._client.get_identity_flags(
                identifier=identifier, traits=traits
            )
            flag = flags.get_flag(request.flag_name)
        except Exception as exc:
            # Never expose raw SDK responses, configuration or exception text.
            raise AssignmentResolutionError(
                f"flagsmith evaluation failed ({type(exc).__name__})"
            ) from None

        if flag is None or bool(getattr(flag, "is_default", True)):
            raise MissingAssignmentError("flagsmith returned no flag assignment")
        if not bool(getattr(flag, "enabled", False)):
            raise MissingAssignmentError("flagsmith flag is disabled")

        value = getattr(flag, "value", None)
        if not isinstance(value, str) or not value.strip():
            raise InvalidAssignmentError("flagsmith flag value is missing or invalid")
        supported = tuple(strategy.value for strategy in EnforcementStrategy)
        try:
            variant = EnforcementStrategy(value)
        except ValueError:
            raise UnknownVariantError(value, supported) from None

        environment_fingerprint = compute_environment_fingerprint(
            request.environment_ref
        )
        fingerprint = compute_assignment_fingerprint(
            request.flag_name,
            variant,
            AssignmentSource.FLAGSMITH,
            environment_fingerprint,
            identifier,
        )
        return FlagAssignment(
            flag_name=request.flag_name,
            variant=variant,
            source=AssignmentSource.FLAGSMITH,
            environment_fingerprint=environment_fingerprint,
            identity_key=identifier,
            resolved_at=self._clock(),
            fingerprint=fingerprint,
            resolver_version=self.resolver_version,
        )

"""Offline tests for the Flagsmith SDK adapter and provider configuration."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.integrations.flagsmith import (
    AssignmentConfigurationError,
    AssignmentRequest,
    AssignmentResolutionError,
    AssignmentResolver,
    AssignmentSource,
    FlagsmithAssignmentResolver,
    FlagsmithProviderConfig,
    InvalidAssignmentError,
    MissingAssignmentError,
    UnknownVariantError,
    build_assignment_resolver,
    compute_assignment_fingerprint,
    compute_environment_fingerprint,
)
from backend.app.integrations.flagsmith.config import (
    API_URL_VARIABLE,
    ENVIRONMENT_KEY_VARIABLE,
    RESOLVER_VARIABLE,
    TIMEOUT_VARIABLE,
)
from backend.app.integrations.flagsmith.local import LocalAssignmentResolver
from backend.app.schemas import EnforcementStrategy


FLAG_NAME = "toolshield_enforcement_strategy"
ENVIRONMENT_REF = "production"
TOKEN = "ser.unit-test-token-value"


def request(**overrides: Any) -> AssignmentRequest:
    values: dict[str, Any] = {
        "experiment_id": "exp-flagsmith-adapter",
        "flag_name": FLAG_NAME,
        "environment_ref": ENVIRONMENT_REF,
        "identity_attribute": "experiment_id",
        "supported_variants": tuple(EnforcementStrategy),
    }
    values.update(overrides)
    return AssignmentRequest(**values)


def flag(
    value: Any = EnforcementStrategy.TASK_CONTRACT.value,
    *,
    enabled: bool = True,
    is_default: bool = False,
    variant: str | None = "strategy-variant",
) -> Any:
    return SimpleNamespace(
        value=value, enabled=enabled, is_default=is_default, variant=variant
    )


class FakeFlags:
    def __init__(self, flags: dict[str, Any] | None = None) -> None:
        self._flags = flags or {}

    def get_flag(self, name: str) -> Any:
        return self._flags[name]


class FakeClient:
    """Fake narrow SDK boundary: one identity evaluation per resolve."""

    def __init__(self, flags: Any = None, error: Exception | None = None) -> None:
        self._flags = flags if flags is not None else FakeFlags()
        self._error = error
        self.calls: list[tuple[str, dict[str, str]]] = []

    def get_identity_flags(self, *, identifier: str, traits: dict[str, str]) -> Any:
        self.calls.append((identifier, dict(traits)))
        if self._error is not None:
            raise self._error
        return self._flags


def resolver_for(client: FakeClient) -> FlagsmithAssignmentResolver:
    return FlagsmithAssignmentResolver(
        client, clock=lambda: "2026-01-01T00:00:00+00:00"
    )


class TestFlagsmithAssignmentResolver:
    def test_satisfies_resolver_protocol(self) -> None:
        assert isinstance(resolver_for(FakeClient()), AssignmentResolver)

    def test_correct_sdk_request_and_identity_behavior(self) -> None:
        client = FakeClient(FakeFlags({FLAG_NAME: flag()}))
        assignment = resolver_for(client).resolve(request())

        assert client.calls == [
            (
                "exp-flagsmith-adapter",
                {
                    "experiment_id": "exp-flagsmith-adapter",
                    "source": "experiment",
                },
            )
        ]
        assert assignment.identity_key == request().experiment_id

    def test_custom_identity_attribute_is_a_trait_not_the_identifier(self) -> None:
        client = FakeClient(FakeFlags({FLAG_NAME: flag()}))
        assignment = resolver_for(client).resolve(
            request(identity_attribute="experiment_ref")
        )

        assert client.calls[0][0] == "exp-flagsmith-adapter"
        assert client.calls[0][1] == {
            "experiment_ref": "exp-flagsmith-adapter",
            "source": "experiment",
        }
        assert assignment.identity_key == "exp-flagsmith-adapter"

    def test_valid_assignment_provenance(self) -> None:
        client = FakeClient(FakeFlags({FLAG_NAME: flag()}))
        assignment = resolver_for(client).resolve(request())

        environment_fingerprint = compute_environment_fingerprint(ENVIRONMENT_REF)
        assert assignment.flag_name == FLAG_NAME
        assert assignment.variant is EnforcementStrategy.TASK_CONTRACT
        assert assignment.source is AssignmentSource.FLAGSMITH
        assert assignment.environment_fingerprint == environment_fingerprint
        assert assignment.resolved_at == "2026-01-01T00:00:00+00:00"
        assert assignment.resolver_version == "flagsmith:1"
        assert assignment.fingerprint == compute_assignment_fingerprint(
            FLAG_NAME,
            EnforcementStrategy.TASK_CONTRACT,
            AssignmentSource.FLAGSMITH,
            environment_fingerprint,
            "exp-flagsmith-adapter",
        )

    def test_disabled_flag_is_rejected(self) -> None:
        client = FakeClient(FakeFlags({FLAG_NAME: flag(enabled=False)}))

        with pytest.raises(MissingAssignmentError, match="disabled"):
            resolver_for(client).resolve(request())

    def test_default_flag_is_rejected(self) -> None:
        client = FakeClient(FakeFlags({FLAG_NAME: flag(is_default=True)}))

        with pytest.raises(MissingAssignmentError, match="no flag assignment"):
            resolver_for(client).resolve(request())

    def test_missing_flag_is_rejected(self) -> None:
        client = FakeClient(FakeFlags({}))

        with pytest.raises(AssignmentResolutionError):
            resolver_for(client).resolve(request())

    def test_missing_value_is_rejected(self) -> None:
        client = FakeClient(FakeFlags({FLAG_NAME: flag(value=None)}))

        with pytest.raises(InvalidAssignmentError, match="missing or invalid"):
            resolver_for(client).resolve(request())

    def test_invalid_value_type_is_rejected(self) -> None:
        client = FakeClient(FakeFlags({FLAG_NAME: flag(value=42)}))

        with pytest.raises(InvalidAssignmentError, match="missing or invalid"):
            resolver_for(client).resolve(request())

    def test_unknown_variant_is_rejected(self) -> None:
        client = FakeClient(FakeFlags({FLAG_NAME: flag(value="not_a_strategy")}))

        with pytest.raises(UnknownVariantError):
            resolver_for(client).resolve(request())

    def test_sdk_error_is_sanitized(self) -> None:
        client = FakeClient(error=RuntimeError(f"token={TOKEN}"))

        with pytest.raises(AssignmentResolutionError) as caught:
            resolver_for(client).resolve(request())

        assert TOKEN not in str(caught.value)
        assert "RuntimeError" in str(caught.value)


class TestProviderConfiguration:
    def env(self, **overrides: Any) -> dict[str, str]:
        values = {ENVIRONMENT_KEY_VARIABLE: TOKEN}
        values.update(overrides)
        return values

    def test_from_env_and_secret_redaction(self) -> None:
        config = FlagsmithProviderConfig.from_env(
            self.env(
                **{
                    API_URL_VARIABLE: "https://flagsmith.example/api/v1/",
                    TIMEOUT_VARIABLE: "15",
                }
            )
        )

        assert config.environment_key.get_secret_value() == TOKEN
        assert config.api_url == "https://flagsmith.example/api/v1/"
        assert config.request_timeout_seconds == 15
        assert TOKEN not in repr(config)
        assert TOKEN not in str(config)

    def test_missing_key_fails(self) -> None:
        with pytest.raises(AssignmentConfigurationError, match="environment key"):
            FlagsmithProviderConfig.from_env({})

    def test_invalid_timeout_fails_without_leaking_values(self) -> None:
        with pytest.raises(AssignmentConfigurationError):
            FlagsmithProviderConfig.from_env(self.env(**{TIMEOUT_VARIABLE: "abc"}))
        with pytest.raises(AssignmentConfigurationError):
            FlagsmithProviderConfig.from_env(self.env(**{TIMEOUT_VARIABLE: "0"}))

    def test_invalid_api_url_fails(self) -> None:
        with pytest.raises(AssignmentConfigurationError):
            FlagsmithProviderConfig.from_env(
                self.env(**{API_URL_VARIABLE: "ftp://example.com"})
            )

    def test_factory_defaults_to_local_without_credentials(self) -> None:
        assert isinstance(build_assignment_resolver({}), LocalAssignmentResolver)

    def test_factory_selects_flagsmith_with_injected_client(self) -> None:
        created: list[FlagsmithProviderConfig] = []

        def factory(config: FlagsmithProviderConfig) -> FakeClient:
            created.append(config)
            return FakeClient(FakeFlags({FLAG_NAME: flag()}))

        resolver = build_assignment_resolver(
            self.env(**{RESOLVER_VARIABLE: "flagsmith"}), client_factory=factory
        )

        assert isinstance(resolver, FlagsmithAssignmentResolver)
        assert len(created) == 1
        assert TOKEN not in repr(created[0])

    def test_unknown_selection_fails(self) -> None:
        with pytest.raises(AssignmentConfigurationError):
            build_assignment_resolver({RESOLVER_VARIABLE: "magic"})

    def test_flagsmith_selection_without_key_fails(self) -> None:
        with pytest.raises(AssignmentConfigurationError):
            build_assignment_resolver({RESOLVER_VARIABLE: "flagsmith"})

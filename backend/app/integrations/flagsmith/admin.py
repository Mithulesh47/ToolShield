"""Flagsmith Management API client used for flag configuration and verification.

This module is intentionally separate from the server-side SDK adapter in
``adapter.py``. The SDK (environment key) evaluates flags; the Management API
(secret organisation token) configures them. Credentials are read from the
environment only, held as ``SecretStr`` and never included in errors, logs or
API responses.

Only officially documented Management API endpoints are used. See
``docs/flagsmith-validation.md`` for the audited surface.
"""

from __future__ import annotations

import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Mapping, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

try:  # certifi is installed with httpx; fall back to the platform trust store.
    import certifi
except ImportError:  # pragma: no cover - optional fallback
    certifi = None  # type: ignore[assignment]

from .config import ENVIRONMENT_KEY_VARIABLE
from .errors import AssignmentConfigurationError
from .spec import FlagSpecification, FlagVariant

__all__ = [
    "ADMIN_API_KEY_VARIABLE",
    "BASE_URL_VARIABLE",
    "PROJECT_ID_VARIABLE",
    "FlagsmithAdminClient",
    "FlagsmithAdminConfig",
    "FlagsmithAPIError",
    "FlagsmithAPITimeoutError",
    "FlagsmithTransport",
    "FlagStateSnapshot",
    "HTTPFlagsmithTransport",
]

ADMIN_API_KEY_VARIABLE = "TOOLSHIELD_FLAGSMITH_API_KEY"
BASE_URL_VARIABLE = "TOOLSHIELD_FLAGSMITH_BASE_URL"
PROJECT_ID_VARIABLE = "TOOLSHIELD_FLAGSMITH_PROJECT_ID"
DEFAULT_BASE_URL = "https://api.flagsmith.com/"


class FlagsmithAPIError(RuntimeError):
    """A sanitized Management API failure (no response bodies or tokens)."""

    def __init__(self, operation: str, status: int | None = None) -> None:
        self.operation = operation
        self.status = status
        detail = f"flagsmith {operation} failed"
        if status is not None:
            detail += f" (http {status})"
        super().__init__(detail)


class FlagsmithAPITimeoutError(FlagsmithAPIError):
    """A Management API timeout, kept distinct from other provider errors."""


@runtime_checkable
class FlagsmithTransport(Protocol):
    """Narrow HTTP boundary so tests can supply a deterministic fake."""

    def request(
        self, method: str, path: str, *, json_body: dict[str, Any] | None = None
    ) -> tuple[int, Any]: ...


class FlagsmithAdminConfig(BaseModel):
    """Management API settings; never persisted or serialized."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    api_key: SecretStr
    project_id: str = Field(min_length=1)
    base_url: str = DEFAULT_BASE_URL
    environment_key: SecretStr | None = None
    request_timeout_seconds: int = 10

    @field_validator("base_url")
    @classmethod
    def _base_url(cls, value: str) -> str:
        value = value.strip().rstrip("/") + "/"
        if not value.startswith(("https://", "http://")):
            raise ValueError("base_url must be an http(s) URL")
        return value

    @field_validator("request_timeout_seconds")
    @classmethod
    def _timeout(cls, value: int) -> int:
        if not 1 <= value <= 300:
            raise ValueError("request_timeout_seconds must be between 1 and 300")
        return value

    @model_validator(mode="after")
    def _key_not_blank(self) -> "FlagsmithAdminConfig":
        if not self.api_key.get_secret_value().strip():
            raise ValueError("api_key must not be blank")
        if not self.project_id.strip():
            raise ValueError("project_id must not be blank")
        return self

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "FlagsmithAdminConfig":
        env: Mapping[str, str] = os.environ if environ is None else environ
        key = env.get(ADMIN_API_KEY_VARIABLE)
        project = env.get(PROJECT_ID_VARIABLE)
        if not key or not key.strip() or not project or not project.strip():
            raise AssignmentConfigurationError(
                "flagsmith management credentials are not configured"
            )
        raw_timeout = env.get("TOOLSHIELD_FLAGSMITH_ADMIN_TIMEOUT_SECONDS", "10")
        try:
            timeout = int(raw_timeout)
        except ValueError:
            raise AssignmentConfigurationError("flagsmith admin timeout must be an integer") from None
        env_key = env.get(ENVIRONMENT_KEY_VARIABLE)
        try:
            return cls(
                api_key=SecretStr(key.strip()),
                project_id=project.strip(),
                base_url=env.get(BASE_URL_VARIABLE, DEFAULT_BASE_URL),
                environment_key=(
                    SecretStr(env_key.strip()) if env_key and env_key.strip() else None
                ),
                request_timeout_seconds=timeout,
            )
        except ValueError:
            raise AssignmentConfigurationError("flagsmith admin configuration is invalid") from None


class HTTPFlagsmithTransport:
    """Standard-library HTTP transport with secret-safe error handling."""

    def __init__(self, config: FlagsmithAdminConfig) -> None:
        self._secret = config.api_key.get_secret_value()
        self._base_url = config.base_url
        self._timeout = config.request_timeout_seconds

    def _redact(self, text: str) -> str:
        return text.replace(self._secret, "<redacted>") if self._secret else text

    def request(
        self, method: str, path: str, *, json_body: dict[str, Any] | None = None
    ) -> tuple[int, Any]:
        url = self._base_url + path.lstrip("/")
        data = json.dumps(json_body).encode("utf-8") if json_body is not None else None
        request = urllib.request.Request(  # noqa: S310 - URL is config-validated
            url,
            data=data,
            method=method,
            headers={
                "Authorization": f"Api-Key {self._secret}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )
        try:
            ssl_context = (
                ssl.create_default_context(cafile=certifi.where())
                if certifi is not None
                else ssl.create_default_context()
            )
            with urllib.request.urlopen(
                request, timeout=self._timeout, context=ssl_context
            ) as response:
                payload = response.read().decode("utf-8")
                status = int(response.status)
        except urllib.error.HTTPError as exc:
            # Response bodies may echo configuration; never include them.
            raise FlagsmithAPIError(f"{method} {path}", int(exc.code)) from None
        except TimeoutError:
            # No response was received: callers must not claim a provider result.
            raise FlagsmithAPITimeoutError(f"{method} {path}") from None
        except Exception as exc:
            raise FlagsmithAPIError(
                f"{method} {path} ({type(exc).__name__})"
            ) from None
        if not payload:
            return status, None
        try:
            return status, json.loads(payload)
        except ValueError:
            raise FlagsmithAPIError(f"{method} {path} (invalid json)") from None


@dataclass(frozen=True)
class FlagStateSnapshot:
    """Verified external flag state, safe to persist as rollout evidence."""

    flag_name: str
    enabled: bool
    options: tuple[dict[str, Any], ...]
    allocations: tuple[dict[str, Any], ...]
    # Flagsmith's numeric feature id from the Management API. Optional for
    # backwards compatibility with snapshots persisted before P3-01.
    feature_id: int | None = None

    def weights(self) -> dict[str, float]:
        """Map stable option keys to their percentage allocation."""

        keys = {
            int(item["id"]): str(item.get("key") or item.get("string_value"))
            for item in self.options
        }
        result: dict[str, float] = {}
        for item in self.allocations:
            key = keys.get(int(item["multivariate_feature_option"]))
            if key is not None:
                result[key] = float(item["percentage_allocation"])
        return result

    def to_dict(self) -> dict[str, Any]:
        return {
            "flag_name": self.flag_name,
            "enabled": self.enabled,
            "options": list(self.options),
            "allocations": list(self.allocations),
            "feature_id": self.feature_id,
        }


class FlagsmithAdminClient:
    """Configure and verify the multivariate enforcement flag."""

    def __init__(
        self,
        config: FlagsmithAdminConfig,
        *,
        transport: FlagsmithTransport | None = None,
    ) -> None:
        self._config = config
        self._transport = transport or HTTPFlagsmithTransport(config)

    @classmethod
    def from_env(
        cls,
        environ: Mapping[str, str] | None = None,
        *,
        transport: FlagsmithTransport | None = None,
    ) -> "FlagsmithAdminClient":
        return cls(FlagsmithAdminConfig.from_env(environ), transport=transport)

    # -- low level ---------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        expected: tuple[int, ...] = (200, 201, 204),
    ) -> Any:
        status, payload = self._transport.request(method, path, json_body=json_body)
        if status not in expected:
            raise FlagsmithAPIError(f"{method} {path}", status)
        return payload

    @staticmethod
    def _results(payload: Any) -> list[dict[str, Any]]:
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
        if isinstance(payload, dict) and isinstance(payload.get("results"), list):
            return [item for item in payload["results"] if isinstance(item, dict)]
        return []

    # -- discovery and provisioning ---------------------------------------

    def resolve_environment_pk(self) -> int:
        """Find the numeric environment id matching the SDK environment key."""

        if self._config.environment_key is None:
            raise AssignmentConfigurationError(
                "flagsmith environment key is required for management operations"
            )
        target = self._config.environment_key.get_secret_value()
        payload = self._request(
            "GET", f"/api/v1/projects/{self._config.project_id}/environments/"
        )
        for item in self._results(payload):
            if item.get("api_key") == target:
                return int(item["id"])
        raise FlagsmithAPIError("resolve environment", 404)

    def find_feature(self, flag_name: str) -> dict[str, Any] | None:
        path = (
            f"/api/v1/projects/{self._config.project_id}/features/"
            f"?search={urllib.parse.quote(flag_name)}&page_size=100"
        )
        for item in self._results(self._request("GET", path)):
            if item.get("name") == flag_name:
                return item
        return None

    def ensure_feature(self, spec: FlagSpecification) -> dict[str, Any]:
        existing = self.find_feature(spec.flag_name)
        if existing is not None:
            return existing
        payload = self._request(
            "POST",
            f"/api/v1/projects/{self._config.project_id}/features/",
            json_body={
                "name": spec.flag_name,
                "description": spec.description,
                "type": "STANDARD",
            },
        )
        if not isinstance(payload, dict) or "id" not in payload:
            raise FlagsmithAPIError("create feature")
        return payload

    def ensure_multivariate_options(
        self, feature_pk: int, spec: FlagSpecification
    ) -> dict[str, int]:
        """Create or update stable mv-options; return ``key -> option id``."""

        existing = {
            str(item.get("key") or item.get("string_value")): item
            for item in self._results(
                self._request(
                    "GET",
                    f"/api/v1/projects/{self._config.project_id}/features/"
                    f"{feature_pk}/mv-options/",
                )
            )
        }
        ids: dict[str, int] = {}
        for variant in spec.variants:
            body = {
                "feature": feature_pk,
                # Flagsmith's Management API encodes string multivariate
                # options with the ``unicode`` type (see the live swagger
                # Type975Enum); ``string`` is rejected with HTTP 400.
                "type": "unicode",
                "string_value": variant.value.value,
                "default_percentage_allocation": variant.percentage,
                "key": variant.key,
            }
            current = existing.get(variant.key)
            if current is None:
                created = self._request(
                    "POST",
                    f"/api/v1/projects/{self._config.project_id}/features/"
                    f"{feature_pk}/mv-options/",
                    json_body=body,
                )
                if not isinstance(created, dict) or "id" not in created:
                    raise FlagsmithAPIError("create multivariate option")
                ids[variant.key] = int(created["id"])
            else:
                option_id = int(current["id"])
                self._request(
                    "PATCH",
                    f"/api/v1/projects/{self._config.project_id}/features/"
                    f"{feature_pk}/mv-options/{option_id}/",
                    json_body=body,
                )
                ids[variant.key] = option_id
        return ids

    def get_feature_state(self, environment_pk: int, feature_pk: int) -> dict[str, Any]:
        path = (
            "/api/v1/features/featurestates/"
            f"?environment={environment_pk}&feature={feature_pk}"
        )
        states = self._results(self._request("GET", path))
        if not states:
            raise FlagsmithAPIError("read feature state", 404)
        return states[0]

    def update_feature_state(
        self,
        *,
        environment_pk: int,
        feature_pk: int,
        option_ids: Mapping[str, int],
        weights: Mapping[str, float],
        enabled: bool = True,
    ) -> None:
        state = self.get_feature_state(environment_pk, feature_pk)
        existing_ids = {
            int(item["multivariate_feature_option"]): int(item["id"])
            for item in state.get("multivariate_feature_state_values", [])
            if item.get("id") is not None
        }
        values = []
        for key, weight in weights.items():
            if key not in option_ids:
                continue
            option_id = int(option_ids[key])
            value = {
                "multivariate_feature_option": option_id,
                "percentage_allocation": float(weight),
            }
            # The live API updates existing allocations only when their ids are
            # supplied; omitting them is read as a duplicate create (HTTP 400).
            if option_id in existing_ids:
                value["id"] = existing_ids[option_id]
            values.append(value)
        body = {
            "feature": feature_pk,
            "environment": environment_pk,
            "enabled": enabled,
            "feature_state_value": {
                # Same live API enum as multivariate options: unicode = string.
                "type": "unicode",
                "string_value": max(weights, key=lambda key: float(weights[key])),
            },
            "multivariate_feature_state_values": values,
        }
        self._request("PATCH", f"/api/v1/features/featurestates/{state['id']}/", json_body=body)

    # -- high level configuration and verification -------------------------

    def read_flag_state(self, spec: FlagSpecification) -> FlagStateSnapshot:
        feature = self.find_feature(spec.flag_name)
        if feature is None:
            raise FlagsmithAPIError("read flag state", 404)
        feature_pk = int(feature["id"])
        environment_pk = self.resolve_environment_pk()
        options = self._results(
            self._request(
                "GET",
                f"/api/v1/projects/{self._config.project_id}/features/"
                f"{feature_pk}/mv-options/",
            )
        )
        state = self.get_feature_state(environment_pk, feature_pk)
        allocations = [
            item
            for item in state.get("multivariate_feature_state_values", [])
            if isinstance(item, dict)
        ]
        return FlagStateSnapshot(
            flag_name=spec.flag_name,
            enabled=bool(state.get("enabled", False)),
            options=options,
            allocations=allocations,
            feature_id=int(feature["id"]),
        )

    # -- experimentation (Beta endpoints) ----------------------------------

    def environment_api_key(self) -> str:
        """Return the SDK key used as the path parameter by experiment APIs."""

        if self._config.environment_key is None:
            raise AssignmentConfigurationError(
                "flagsmith environment key is required for experimentation operations"
            )
        return self._config.environment_key.get_secret_value()

    def _environment_path(self, suffix: str) -> str:
        key = urllib.parse.quote(self.environment_api_key(), safe="")
        return f"/api/v1/environments/{key}/{suffix}"

    def list_experiment_metrics(self, name: str | None = None) -> list[dict[str, Any]]:
        """List environment experiment metrics, optionally filtered by name."""

        suffix = "experiment-metrics/?page_size=100"
        if name:
            suffix += f"&q={urllib.parse.quote(name)}"
        return self._results(self._request("GET", self._environment_path(suffix)))

    def ensure_experiment_metric(
        self,
        name: str,
        *,
        description: str,
        aggregation: str = "occurrence",
        direction: str = "up",
    ) -> dict[str, Any]:
        """Find or create one metric and verify its event definition.

        An existing metric with the same name but a different definition is a
        conflict; it is never overwritten silently.
        """

        if not name.strip():
            raise AssignmentConfigurationError("metric name must not be blank")
        definition: dict[str, Any] = {"version": 1, "event": name}
        path = self._environment_path("experiment-metrics/")
        existing = next(
            (
                item
                for item in self.list_experiment_metrics(name)
                if item.get("name") == name
            ),
            None,
        )
        if existing is not None:
            if existing.get("definition") != definition:
                raise FlagsmithAPIError("verify experiment metric (definition mismatch)")
            return existing
        created = self._request(
            "POST",
            path,
            json_body={
                "name": name,
                "description": description,
                "aggregation": aggregation,
                "direction": direction,
                "definition": definition,
            },
        )
        if not isinstance(created, dict) or "id" not in created:
            raise FlagsmithAPIError("create experiment metric")
        # Read back from the provider: a locally built object is not evidence.
        confirmed = next(
            (
                item
                for item in self.list_experiment_metrics(name)
                if item.get("name") == name
            ),
            None,
        )
        if confirmed is None or confirmed.get("definition") != definition:
            raise FlagsmithAPIError("verify experiment metric")
        return confirmed

    def list_experiments(self, name: str | None = None) -> list[dict[str, Any]]:
        """List Flagsmith experiments in this environment."""

        suffix = "experiments/?page_size=100"
        if name:
            suffix += f"&q={urllib.parse.quote(name)}"
        return self._results(self._request("GET", self._environment_path(suffix)))

    def get_experiment(self, experiment_id: int) -> dict[str, Any]:
        payload = self._request(
            "GET", self._environment_path(f"experiments/{int(experiment_id)}/")
        )
        if not isinstance(payload, dict):
            raise FlagsmithAPIError("read experiment")
        return payload

    def list_experiment_metric_links(self, experiment_id: int) -> list[dict[str, Any]]:
        payload = self._request(
            "GET", self._environment_path(f"experiments/{int(experiment_id)}/metrics/")
        )
        return [item for item in payload if isinstance(item, dict)] if isinstance(payload, list) else []

    def get_experiment_results(self, experiment_id: int) -> dict[str, Any] | None:
        """Return computed Flagsmith experiment results, or ``None`` if pending.

        Flagsmith wraps the computation in ``{"results": ...}``; the full
        envelope is returned so callers can tell ``null`` (not computed) apart
        from an empty/zero-valued result.
        """

        payload = self._request(
            "GET", self._environment_path(f"experiments/{int(experiment_id)}/results/")
        )
        return payload if isinstance(payload, dict) else None

    def get_experiment_exposures(self, experiment_id: int) -> dict[str, Any] | None:
        """Return computed Flagsmith exposures, or ``None`` if not yet computed."""

        payload = self._request(
            "GET",
            self._environment_path(f"experiments/{int(experiment_id)}/exposures/"),
        )
        return payload if isinstance(payload, dict) else None

    def get_experiment_metric(self, metric_id: int) -> dict[str, Any] | None:
        """Read one environment metric definition back from the provider."""

        payload = self._request(
            "GET", self._environment_path(f"experiment-metrics/{int(metric_id)}/")
        )
        return payload if isinstance(payload, dict) else None

    def list_warehouse_connections(self) -> list[dict[str, Any]]:
        """List experiment warehouse connections (read-only ingestion counters)."""

        payload = self._request("GET", self._environment_path("warehouse-connections/"))
        return [item for item in payload if isinstance(item, dict)] if isinstance(payload, list) else []

    def list_warehouse_event_names(self, connection_id: int) -> list[str]:
        """List distinct event names received by a warehouse connection."""

        payload = self._request(
            "GET",
            self._environment_path(f"warehouse-connections/{int(connection_id)}/events/"),
        )
        if not isinstance(payload, dict):
            return []
        names = payload.get("events") or []
        return [name for name in names if isinstance(name, str)]

    def verify_flag_state(
        self,
        spec: FlagSpecification,
        snapshot: FlagStateSnapshot | None = None,
        *,
        expected_weights: Mapping[str, float] | None = None,
        expected_enabled: bool = True,
    ) -> FlagStateSnapshot:
        """Verify enabled state, variant keys, values and allocation totals."""

        current = snapshot or self.read_flag_state(spec)
        if current.enabled != expected_enabled:
            raise FlagsmithAPIError("verify flag state (enabled mismatch)")
        weights = current.weights()
        expected = dict(expected_weights or spec.allocation())
        if set(weights) != set(expected):
            raise FlagsmithAPIError("verify flag state (variant mismatch)")
        for key, value in expected.items():
            if abs(weights[key] - value) > 0.01:
                raise FlagsmithAPIError("verify flag state (allocation mismatch)")
        for option in current.options:
            key = str(option.get("key") or option.get("string_value"))
            variant: FlagVariant | None = next(
                (item for item in spec.variants if item.key == key), None
            )
            if variant is None or option.get("string_value") != variant.value.value:
                raise FlagsmithAPIError("verify flag state (variant value mismatch)")
        return current

    def configure_flag(self, spec: FlagSpecification) -> FlagStateSnapshot:
        """Provision and verify the full multivariate configuration."""

        feature = self.ensure_feature(spec)
        feature_pk = int(feature["id"])
        environment_pk = self.resolve_environment_pk()
        option_ids = self.ensure_multivariate_options(feature_pk, spec)
        self.update_feature_state(
            environment_pk=environment_pk,
            feature_pk=feature_pk,
            option_ids=option_ids,
            weights=spec.allocation(),
        )
        return self.verify_flag_state(spec)

    def set_allocation(
        self, spec: FlagSpecification, weights: Mapping[str, float]
    ) -> FlagStateSnapshot:
        """Apply an allocation for rollout and verify it externally."""

        if set(weights) != set(spec.allocation()):
            raise AssignmentConfigurationError("allocation keys do not match the flag specification")
        if any(value < 0 or value > 100 for value in weights.values()):
            raise AssignmentConfigurationError("allocation percentages must be between 0 and 100")
        if abs(sum(weights.values()) - 100.0) > 0.01:
            raise AssignmentConfigurationError("allocation percentages must sum to 100")
        feature = self.find_feature(spec.flag_name)
        if feature is None:
            raise FlagsmithAPIError("set allocation", 404)
        feature_pk = int(feature["id"])
        environment_pk = self.resolve_environment_pk()
        snapshot = self.read_flag_state(spec)
        option_ids = {
            str(item.get("key") or item.get("string_value")): int(item["id"])
            for item in snapshot.options
        }
        self.update_feature_state(
            environment_pk=environment_pk,
            feature_pk=feature_pk,
            option_ids=option_ids,
            weights=weights,
            enabled=snapshot.enabled,
        )
        # Re-read from the external provider before reporting success. A locally
        # constructed snapshot is never accepted as confirmation.
        confirmed = self.read_flag_state(spec)
        return self.verify_flag_state(spec, confirmed, expected_weights=weights)

    def restore_flag_state(
        self, spec: FlagSpecification, snapshot: FlagStateSnapshot
    ) -> FlagStateSnapshot:
        """Restore a saved configuration of the *same* flag via documented PATCH.

        Flagsmith exposes no first-class rollback endpoint. The supported
        equivalent is an explicit write of the previously saved allocation and
        enabled state, followed by a read-back verification. This restores the
        flag's allocation and enabled state only: provider-side feature version
        history, descriptions and other metadata are not restored. No other
        feature flag is touched.
        """

        if snapshot.flag_name != spec.flag_name:
            raise AssignmentConfigurationError("cannot restore a different flag")
        weights = snapshot.weights()
        if set(weights) != set(spec.allocation()):
            raise AssignmentConfigurationError("saved allocation keys do not match the flag specification")
        if any(value < 0 or value > 100 for value in weights.values()):
            raise AssignmentConfigurationError("saved allocation percentages are out of range")
        if abs(sum(weights.values()) - 100.0) > 0.01:
            raise AssignmentConfigurationError("saved allocation percentages must total 100")
        feature = self.find_feature(spec.flag_name)
        if feature is None:
            raise FlagsmithAPIError("restore flag state", 404)
        environment_pk = self.resolve_environment_pk()
        option_ids = {
            str(item.get("key") or item.get("string_value")): int(item["id"])
            for item in snapshot.options
        }
        self.update_feature_state(
            environment_pk=environment_pk,
            feature_pk=int(feature["id"]),
            option_ids=option_ids,
            weights=weights,
            enabled=snapshot.enabled,
        )
        # Evidence is the provider's read-back, never the locally saved snapshot.
        confirmed = self.read_flag_state(spec)
        return self.verify_flag_state(
            spec,
            confirmed,
            expected_weights=weights,
            expected_enabled=snapshot.enabled,
        )

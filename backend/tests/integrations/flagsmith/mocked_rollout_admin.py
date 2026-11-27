"""Deterministic **mocked** Flagsmith Management API for rollout tests.

No credentials and no network calls are used. ``failure`` simulates a provider
rejection (HTTP error) or a timeout with no receipt so tests can verify that the
workflow never claims success for an unconfirmed write.
"""

from __future__ import annotations

from typing import Any

from backend.app.integrations.flagsmith.admin import (
    FlagsmithAPIError,
    FlagsmithAPITimeoutError,
    FlagStateSnapshot,
)
from backend.app.integrations.flagsmith.spec import FlagSpecification, default_flag_spec

__all__ = ["MockedRolloutAdmin"]


class MockedRolloutAdmin:
    """Mocked admin client exposing only the audited rollout capabilities."""

    def __init__(
        self, spec: FlagSpecification | None = None, *, failure: str | None = None
    ) -> None:
        self.spec = spec or default_flag_spec({})
        self.weights: dict[str, float] = self.spec.allocation()
        self.enabled = True
        self.failure = failure
        self.writes: list[tuple[str, dict[str, float]]] = []
        self.reads = 0

    def _snapshot(self) -> FlagStateSnapshot:
        options, allocations = [], []
        for index, key in enumerate(sorted(self.weights)):
            options.append(
                {
                    "id": 100 + index,
                    "key": key,
                    "string_value": self.spec.value_by_key(key).value,
                    "type": "string",
                }
            )
            allocations.append(
                {
                    "multivariate_feature_option": 100 + index,
                    "percentage_allocation": self.weights[key],
                }
            )
        return FlagStateSnapshot(
            flag_name=self.spec.flag_name,
            enabled=self.enabled,
            options=tuple(options),
            allocations=tuple(allocations),
            feature_id=42,
        )

    def _guard(self, operation: str) -> None:
        if self.failure == "reject":
            raise FlagsmithAPIError(f"PATCH {operation}", 403)
        if self.failure == "timeout":
            raise FlagsmithAPITimeoutError(f"PATCH {operation}")

    def read_flag_state(self, spec: FlagSpecification) -> FlagStateSnapshot:
        self.reads += 1
        return self._snapshot()

    def set_allocation(
        self, spec: FlagSpecification, weights: Any
    ) -> FlagStateSnapshot:
        self.writes.append(("set", dict(weights)))
        self._guard("featurestates")
        self.weights = dict(weights)
        return self._snapshot()

    def restore_flag_state(
        self, spec: FlagSpecification, snapshot: FlagStateSnapshot
    ) -> FlagStateSnapshot:
        self.writes.append(("restore", snapshot.weights()))
        self._guard("featurestates restore")
        self.weights = snapshot.weights()
        self.enabled = snapshot.enabled
        return self._snapshot()

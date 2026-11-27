"""Exact flag-configuration snapshots, diffs and validation for rollout proposals.

The workflow never builds a "success" payload locally: a configuration is first
read from the provider, normalised into :class:`FlagConfig`, and only then used
to produce a deterministic before/after diff. The same normalisation is used
for the saved original state, so rollback writes back exactly what was read.
"""

from __future__ import annotations

import json
import math
from typing import Any, Mapping

from pydantic import BaseModel, ConfigDict, Field

from ..integrations.flagsmith.admin import FlagStateSnapshot
from ..integrations.flagsmith.spec import FlagSpecification
from ..schemas import EnforcementStrategy
from .errors import RolloutConfigurationError

__all__ = [
    "ConfigurationDiff",
    "ConfigChange",
    "FlagConfig",
    "FlagVariantConfig",
    "allocation_for",
    "config_from_json",
    "diff_configurations",
    "validate_target",
    "validate_live_config",
]


class FlagVariantConfig(BaseModel):
    """One multivariate option as seen in a provider configuration."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    value: str
    percentage: float

    def to_dict(self) -> dict[str, Any]:
        return {"value": self.value, "percentage": self.percentage}


class FlagConfig(BaseModel):
    """Provider-independent, complete configuration of the single target flag."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    flag_name: str
    enabled: bool
    variants: dict[str, FlagVariantConfig] = Field(default_factory=dict)

    @classmethod
    def from_snapshot(cls, snapshot: FlagStateSnapshot) -> "FlagConfig":
        keys = {
            int(option["id"]): str(option.get("key") or option.get("string_value"))
            for option in snapshot.options
        }
        values = {
            str(option.get("key") or option.get("string_value")): str(
                option.get("string_value") or ""
            )
            for option in snapshot.options
        }
        weights: dict[str, float] = {}
        for item in snapshot.allocations:
            key = keys.get(int(item["multivariate_feature_option"]))
            if key is not None:
                weights[key] = float(item["percentage_allocation"])
        variants = {
            key: FlagVariantConfig(value=values.get(key, ""), percentage=weights.get(key, 0.0))
            for key in values
        }
        return cls(flag_name=snapshot.flag_name, enabled=snapshot.enabled, variants=variants)

    @classmethod
    def from_weights(
        cls,
        spec: FlagSpecification,
        weights: Mapping[str, float],
        *,
        enabled: bool = True,
    ) -> "FlagConfig":
        values = {variant.key: variant.value.value for variant in spec.variants}
        return cls(
            flag_name=spec.flag_name,
            enabled=enabled,
            variants={
                key: FlagVariantConfig(value=values[key], percentage=float(weights[key]))
                for key in sorted(values)
            },
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "flag_name": self.flag_name,
            "enabled": self.enabled,
            "variants": {
                key: self.variants[key].to_dict() for key in sorted(self.variants)
            },
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))

    def weights(self) -> dict[str, float]:
        return {key: variant.percentage for key, variant in self.variants.items()}


def config_from_json(raw: str | None) -> FlagConfig:
    """Parse persisted evidence into a normalised configuration.

    Rollouts persist the provider ``FlagStateSnapshot`` as evidence, while
    proposed/applied configurations use the normalised ``FlagConfig`` shape.
    Both are accepted here; anything else is a hard failure.
    """

    if not raw:
        raise RolloutConfigurationError("no stored flag configuration")
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("configuration is not an object")
        if "variants" in payload:
            return FlagConfig.model_validate(payload)
        if "options" in payload and "allocations" in payload:
            return FlagConfig.from_snapshot(FlagStateSnapshot(**payload))
        raise ValueError("unknown configuration shape")
    except (ValueError, TypeError):
        raise RolloutConfigurationError("stored flag configuration is malformed") from None


class ConfigChange(BaseModel):
    """One exact field-level difference between two configurations."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    path: str
    before: Any
    after: Any

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.path, "before": self.before, "after": self.after}


class ConfigurationDiff(BaseModel):
    """Deterministic, complete diff of two flag configurations."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    flag_name: str
    changes: tuple[ConfigChange, ...]

    @property
    def changed(self) -> bool:
        return bool(self.changes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "flag_name": self.flag_name,
            "changes": [change.to_dict() for change in self.changes],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))


def diff_configurations(before: FlagConfig, after: FlagConfig) -> ConfigurationDiff:
    """Return every changed field, sorted by path, with no rounding."""

    if before.flag_name != after.flag_name:
        raise RolloutConfigurationError("cannot diff two different flags")
    changes: list[ConfigChange] = []
    if before.enabled != after.enabled:
        changes.append(ConfigChange(path="enabled", before=before.enabled, after=after.enabled))
    for key in sorted(set(before.variants) | set(after.variants)):
        old = before.variants.get(key)
        new = after.variants.get(key)
        if old is None or new is None:
            changes.append(
                ConfigChange(
                    path=f"variants.{key}",
                    before=old.to_dict() if old else None,
                    after=new.to_dict() if new else None,
                )
            )
            continue
        if old.value != new.value:
            changes.append(
                ConfigChange(path=f"variants.{key}.value", before=old.value, after=new.value)
            )
        if old.percentage != new.percentage:
            changes.append(
                ConfigChange(
                    path=f"variants.{key}.percentage",
                    before=old.percentage,
                    after=new.percentage,
                )
            )
    return ConfigurationDiff(flag_name=before.flag_name, changes=tuple(changes))


def _key_for(spec: FlagSpecification, strategy: EnforcementStrategy) -> str:
    for variant in spec.variants:
        if variant.value is strategy:
            return variant.key
    raise RolloutConfigurationError("proposed strategy is not a variant of the target flag")


def validate_target(
    spec: FlagSpecification, proposed: EnforcementStrategy, percentage: float
) -> str:
    """Validate the operator's requested variant and target percentage."""

    key = _key_for(spec, proposed)
    if isinstance(percentage, bool) or not math.isfinite(percentage):
        raise RolloutConfigurationError("target percentage must be a finite number")
    if not 0 <= percentage <= 100:
        raise RolloutConfigurationError("target percentage must be between 0 and 100")
    return key


def validate_live_config(snapshot: FlagStateSnapshot, spec: FlagSpecification) -> FlagConfig:
    """Require a complete, enabled configuration of exactly the target flag."""

    if snapshot.flag_name != spec.flag_name:
        raise RolloutConfigurationError("live flag name does not match the target flag")
    if not snapshot.enabled:
        raise RolloutConfigurationError("target flag is disabled")
    config = FlagConfig.from_snapshot(snapshot)
    expected = spec.allocation()
    if set(config.variants) != set(expected):
        raise RolloutConfigurationError("live variants do not match the flag specification")
    if abs(sum(config.weights().values()) - 100.0) > 0.01:
        raise RolloutConfigurationError("live allocations must total 100 percent")
    values = {variant.key: variant.value.value for variant in spec.variants}
    for key, variant in config.variants.items():
        if variant.value != values[key]:
            raise RolloutConfigurationError("live variant value does not match the specification")
    return config


def allocation_for(
    proposed: EnforcementStrategy,
    percentage: float,
    spec: FlagSpecification,
    snapshot: FlagStateSnapshot,
) -> dict[str, float]:
    """Compute the exact allocation to write for a target variant percentage.

    This mirrors the established rollout algorithm: the target variant receives
    ``percentage`` and the remaining share is divided proportionally across the
    other two existing variants. Only percentages change; variant keys, values
    and enabled state are preserved.
    """

    key = validate_target(spec, proposed, percentage)
    previous = snapshot.weights()
    if set(previous) != set(spec.allocation()):
        raise RolloutConfigurationError("live variants do not match the flag specification")
    others = {name: value for name, value in previous.items() if name != key}
    total_others = sum(others.values()) or float(len(others))
    remaining = 100.0 - percentage
    weights = {
        name: value / total_others * remaining for name, value in others.items()
    }
    weights[key] = percentage
    return weights

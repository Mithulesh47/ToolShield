"""Declarative specification of the ToolShield multivariate enforcement flag.

The specification is provider-independent: it describes stable variant keys,
their strategy values and the configured rollout distribution. It is used both
by the management-API configuration path and by validation/reporting code. It
never contains credentials.

The distribution is an explicit *configuration choice*, not a claim that the
task requires equal groups. Operators may override it with environment
variables; validation always measures the actual configured distribution.
"""

from __future__ import annotations

import os
from typing import Mapping

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ...schemas import EnforcementStrategy

__all__ = [
    "DEFAULT_FLAG_NAME",
    "DEFAULT_ENVIRONMENT_REF",
    "DEFAULT_VARIANTS",
    "FlagSpecification",
    "FlagVariant",
    "default_flag_spec",
]

DEFAULT_FLAG_NAME = "toolshield_enforcement_strategy"
DEFAULT_ENVIRONMENT_REF = "production"

FLAG_NAME_VARIABLE = "TOOLSHIELD_FLAGSMITH_FLAG_NAME"
ENVIRONMENT_REF_VARIABLE = "TOOLSHIELD_FLAGSMITH_ENVIRONMENT_REF"

# Stable identifiers. Flagsmith multivariate options expose a stable ``key``;
# keeping these fixed means allocation updates never create duplicate variants.
# The original task sheet ("ToolShield: A B Testing for AI Agent Guardrails",
# Round 03) requires an EQUAL three-way split across all participants. Flags
# store percentages as floats, so the nearest representable equal split with
# exact 100% coverage is 33.34/33.33/33.33; the 0.01 pp rounding remainder is
# assigned to the first (baseline) variant deterministically.
class FlagVariant(BaseModel):
    """One stable multivariate option of the enforcement flag."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    key: str = Field(min_length=1, max_length=255, pattern=r"^[-a-zA-Z0-9_]+$")
    value: EnforcementStrategy
    percentage: float = Field(ge=0.0, le=100.0)
    description: str = Field(default="", max_length=512)


class FlagSpecification(BaseModel):
    """The complete, validated multivariate flag configuration."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    flag_name: str = Field(min_length=1, max_length=255, pattern=r"^[a-zA-Z0-9_\-]+$")
    environment_ref: str = Field(min_length=1, max_length=255)
    variants: tuple[FlagVariant, ...]
    description: str = Field(default="", max_length=1024)

    @field_validator("variants")
    @classmethod
    def _variants_are_valid(cls, value: tuple[FlagVariant, ...]) -> tuple[FlagVariant, ...]:
        if len(value) < 2:
            raise ValueError("a multivariate flag requires at least two variants")
        if len({variant.key for variant in value}) != len(value):
            raise ValueError("variant keys must be unique")
        if len({variant.value for variant in value}) != len(value):
            raise ValueError("variant strategies must be unique")
        if abs(sum(variant.percentage for variant in value) - 100.0) > 0.01:
            raise ValueError("variant percentages must sum to 100")
        return value

    @model_validator(mode="after")
    def _all_supported_strategies(self) -> "FlagSpecification":
        supported = {strategy.value for strategy in EnforcementStrategy}
        actual = {variant.value.value for variant in self.variants}
        if actual != supported:
            raise ValueError(
                "flag variants must cover exactly the supported enforcement strategies"
            )
        return self

    def allocation(self) -> dict[str, float]:
        """Map stable variant keys to their configured percentages."""

        return {variant.key: variant.percentage for variant in self.variants}

    def value_by_key(self, key: str) -> EnforcementStrategy:
        for variant in self.variants:
            if variant.key == key:
                return variant.value
        raise KeyError(key)


DEFAULT_VARIANTS = (
    FlagVariant(
        key="ts_permission_only_v1",
        value=EnforcementStrategy.PERMISSION_ONLY,
        percentage=33.34,
        description="Baseline permission checks only.",
    ),
    FlagVariant(
        key="ts_task_contract_v1",
        value=EnforcementStrategy.TASK_CONTRACT,
        percentage=33.33,
        description="Task-contract scoped enforcement.",
    ),
    FlagVariant(
        key="ts_adaptive_guard_v1",
        value=EnforcementStrategy.ADAPTIVE_GUARD,
        percentage=33.33,
        description="Adaptive, behaviour-aware enforcement.",
    ),
)


def default_flag_spec(environ: Mapping[str, str] | None = None) -> FlagSpecification:
    """Build the active flag specification from environment overrides."""

    env: Mapping[str, str] = os.environ if environ is None else environ
    return FlagSpecification(
        flag_name=env.get(FLAG_NAME_VARIABLE, DEFAULT_FLAG_NAME).strip()
        or DEFAULT_FLAG_NAME,
        environment_ref=(
            env.get(ENVIRONMENT_REF_VARIABLE, DEFAULT_ENVIRONMENT_REF).strip()
            or DEFAULT_ENVIRONMENT_REF
        ),
        variants=DEFAULT_VARIANTS,
        description="ToolShield enforcement strategy experiment flag (v1).",
    )

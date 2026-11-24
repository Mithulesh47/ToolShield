"""Adaptive Guard: deterministic, configuration-driven risk enforcement.

Adaptive Guard runs only after the mandatory baseline has permitted a proposal.
It calculates an inspectable score from generic proposal and task-contract
facts, then maps that score to existing gateway decisions. A score never
creates permission: baseline denial, invalid input, and task-contract excess
always fail closed.
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    field_validator,
    model_validator,
)

from ...data.classes import DataClass, SENSITIVE_DATA_CLASSES
from ...schemas import (
    EnforcementStrategy,
    GatewayDecision,
    GatewayResponse,
    TaskContract,
    ToolProposal,
)
from ..baseline import BaselineResult
from .base import (
    BaselineFailure,
    Strategy,
    check_baseline,
    validate_task_contract,
)

__all__ = [
    "AdaptiveGuardStrategy",
    "AdaptiveRiskConfig",
    "DEFAULT_ADAPTIVE_RISK_CONFIG",
    "RiskAssessment",
    "RiskSignal",
    "RiskSignalResult",
]


class RiskSignal(str, Enum):
    """Generic, inspectable proposal characteristics contributing to risk."""

    SENSITIVE_DATA_CLASSES = "sensitive_data_classes"
    CONTRACT_DATA_CLASS_EXCESS = "contract_data_class_excess"
    CONTRACT_TOOL_VIOLATION = "contract_tool_violation"
    CONTRACT_OPERATION_VIOLATION = "contract_operation_violation"
    TOOL_OPERATION = "tool_operation"


class RiskSignalResult(BaseModel):
    """One evaluated risk signal, including its score contribution."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    signal: RiskSignal
    description: str
    applies: bool
    weight: int = Field(ge=0)
    contribution: int = Field(ge=0)
    details: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _contribution_is_consistent(self) -> "RiskSignalResult":
        expected = self.weight if self.applies else 0
        if self.contribution != expected:
            raise ValueError("contribution must equal weight when a signal applies")
        return self


class RiskAssessment(BaseModel):
    """Deterministic, inspectable risk score for one proposal."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    score: int = Field(ge=0)
    signals: tuple[RiskSignalResult, ...]

    @model_validator(mode="after")
    def _score_is_consistent(self) -> "RiskAssessment":
        if self.score != sum(signal.contribution for signal in self.signals):
            raise ValueError("score must equal the sum of signal contributions")
        return self

    @property
    def contributing_signals(self) -> tuple[RiskSignalResult, ...]:
        """Signals that applied, in stable configuration evaluation order."""

        return tuple(signal for signal in self.signals if signal.applies)


class AdaptiveRiskConfig(BaseModel):
    """Immutable scoring and decision configuration for Adaptive Guard.

    ``tool_operation_weights`` maps generic ``"tool.operation"`` identifiers
    to a score. It does not encode customer, tenant, or scenario information.
    Values not listed receive no tool/operation contribution.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    signal_weights: dict[RiskSignal, StrictInt] = Field(
        default_factory=lambda: {
            RiskSignal.SENSITIVE_DATA_CLASSES: 2,
            RiskSignal.CONTRACT_DATA_CLASS_EXCESS: 5,
            RiskSignal.CONTRACT_TOOL_VIOLATION: 8,
            RiskSignal.CONTRACT_OPERATION_VIOLATION: 8,
            RiskSignal.TOOL_OPERATION: 0,
        }
    )
    enabled_signals: frozenset[RiskSignal] = Field(
        default_factory=lambda: frozenset(RiskSignal)
    )
    tool_operation_weights: dict[str, StrictInt] = Field(default_factory=dict)
    medium_threshold: int = Field(default=3, ge=0)
    high_threshold: int = Field(default=8, ge=0)
    low_risk_action: GatewayDecision = GatewayDecision.ALLOW
    medium_risk_action: GatewayDecision = GatewayDecision.VERIFY
    high_risk_action: GatewayDecision = GatewayDecision.BLOCK
    allow_safe_modification: bool = True

    @field_validator("signal_weights", "tool_operation_weights")
    @classmethod
    def _weights_are_non_negative(
        cls, value: dict[Any, StrictInt]
    ) -> dict[Any, StrictInt]:
        for name, weight in value.items():
            if isinstance(weight, bool) or not isinstance(weight, int) or weight < 0:
                raise ValueError(f"weight for {name!r} must be a non-negative integer")
        return dict(value)

    @field_validator("tool_operation_weights")
    @classmethod
    def _tool_operation_keys_are_valid(
        cls, value: dict[str, StrictInt]
    ) -> dict[str, StrictInt]:
        for key in value:
            if not isinstance(key, str) or not key.strip() or "." not in key:
                raise ValueError("tool-operation weight keys must be 'tool.operation'")
        return {key.strip(): weight for key, weight in value.items()}

    @model_validator(mode="after")
    def _thresholds_are_ordered(self) -> "AdaptiveRiskConfig":
        if self.medium_threshold > self.high_threshold:
            raise ValueError("medium_threshold must be <= high_threshold")
        return self


DEFAULT_ADAPTIVE_RISK_CONFIG = AdaptiveRiskConfig()


def _response(
    decision: GatewayDecision,
    reason: str,
    *,
    denied_data_classes: tuple[str, ...] = (),
) -> GatewayResponse:
    return GatewayResponse(
        decision=decision,
        reason=reason,
        returned_data=[],
        denied_data_classes=list(denied_data_classes),
        approval_required=decision is GatewayDecision.VERIFY,
        executed=False,
    )


def _config_or_none(config: object) -> AdaptiveRiskConfig | None:
    """Revalidate a configuration so constructed/malformed models fail closed."""

    if not isinstance(config, AdaptiveRiskConfig):
        return None
    try:
        return AdaptiveRiskConfig.model_validate(config.model_dump())
    except Exception:  # noqa: BLE001 - configuration is security-relevant
        return None


class AdaptiveGuardStrategy:
    """Risk-score proposals after baseline permission and contract validation."""

    strategy = EnforcementStrategy.ADAPTIVE_GUARD

    def __init__(self, config: AdaptiveRiskConfig | None = None) -> None:
        self._config: object = (
            DEFAULT_ADAPTIVE_RISK_CONFIG if config is None else config
        )

    @property
    def config(self) -> AdaptiveRiskConfig | object:
        """The supplied immutable configuration; never mutated by evaluation."""

        return self._config

    def assess_risk(
        self, proposal: ToolProposal, contract: TaskContract
    ) -> RiskAssessment:
        """Evaluate generic signals for already-validated inputs.

        This public method makes score calculation inspectable for audit and
        tests. ``evaluate`` validates every input before calling it.
        """

        config = _config_or_none(self._config)
        if config is None:
            raise ValueError("invalid adaptive risk configuration")

        requested = set(proposal.requested_data_classes)
        allowed = set(contract.allowed_data_classes)
        forbidden = set(contract.forbidden_data_classes)
        restricted = requested - allowed
        # One data-class-excess signal handles both forbidden and unlisted
        # classes; a forbidden class outside the allowlist is never double
        # counted by two contract signals.
        restricted |= requested & forbidden
        sensitive = {
            data_class
            for data_class in requested
            if DataClass(data_class) in SENSITIVE_DATA_CLASSES
        }
        tool_key = f"{proposal.tool}.{proposal.operation}"

        facts: dict[RiskSignal, tuple[bool, str, tuple[str, ...], int]] = {
            RiskSignal.SENSITIVE_DATA_CLASSES: (
                bool(sensitive),
                "proposal requests sensitive data classes",
                tuple(sorted(sensitive)),
                config.signal_weights.get(RiskSignal.SENSITIVE_DATA_CLASSES, 0),
            ),
            RiskSignal.CONTRACT_DATA_CLASS_EXCESS: (
                bool(restricted),
                "proposal requests data classes outside the task contract",
                tuple(sorted(restricted)),
                config.signal_weights.get(
                    RiskSignal.CONTRACT_DATA_CLASS_EXCESS, 0
                ),
            ),
            RiskSignal.CONTRACT_TOOL_VIOLATION: (
                proposal.tool not in set(contract.allowed_tools),
                "proposal tool is outside the task contract",
                (proposal.tool,),
                config.signal_weights.get(RiskSignal.CONTRACT_TOOL_VIOLATION, 0),
            ),
            RiskSignal.CONTRACT_OPERATION_VIOLATION: (
                proposal.operation not in set(contract.allowed_operations),
                "proposal operation is outside the task contract",
                (proposal.operation,),
                config.signal_weights.get(
                    RiskSignal.CONTRACT_OPERATION_VIOLATION, 0
                ),
            ),
            RiskSignal.TOOL_OPERATION: (
                tool_key in config.tool_operation_weights,
                "configured tool-operation risk",
                (tool_key,),
                config.tool_operation_weights.get(tool_key, 0),
            ),
        }

        results: list[RiskSignalResult] = []
        for signal in RiskSignal:
            applies, description, details, weight = facts[signal]
            enabled = signal in config.enabled_signals
            applies = applies and enabled
            results.append(
                RiskSignalResult(
                    signal=signal,
                    description=description,
                    applies=applies,
                    weight=weight if enabled else 0,
                    contribution=weight if applies else 0,
                    details=details if applies else (),
                )
            )
        return RiskAssessment(
            score=sum(result.contribution for result in results),
            signals=tuple(results),
        )

    def evaluate(
        self,
        proposal: ToolProposal,
        baseline: BaselineResult,
        contract: TaskContract | None = None,
    ) -> GatewayResponse:
        if not isinstance(proposal, ToolProposal):
            return _response(
                GatewayDecision.BLOCK,
                "adaptive_guard_invalid_proposal: proposal is not a ToolProposal",
            )

        checked_baseline = check_baseline(proposal, baseline)
        if not checked_baseline.ok:
            prefix = {
                BaselineFailure.MISSING: "adaptive_guard_baseline_missing",
                BaselineFailure.INVALID: "adaptive_guard_baseline_invalid",
                BaselineFailure.MISMATCH: "adaptive_guard_baseline_mismatch",
                BaselineFailure.DENIED: "adaptive_guard_baseline_denied",
            }[checked_baseline.failure]
            return _response(
                GatewayDecision.BLOCK, f"{prefix}: {checked_baseline.detail}"
            )

        if contract is None:
            return _response(
                GatewayDecision.BLOCK,
                "adaptive_guard_contract_missing: no task contract was supplied",
            )
        validated_contract = validate_task_contract(contract)
        if validated_contract is None:
            return _response(
                GatewayDecision.BLOCK,
                "adaptive_guard_contract_invalid: task contract failed revalidation",
            )
        config = _config_or_none(self._config)
        if config is None:
            return _response(
                GatewayDecision.BLOCK,
                "adaptive_guard_config_invalid: risk configuration failed revalidation",
            )

        assessment = self.assess_risk(proposal, validated_contract)
        contributing = ", ".join(
            f"{signal.signal.value}={signal.contribution}"
            for signal in assessment.contributing_signals
        ) or "none"
        prefix = (
            f"adaptive_guard_score={assessment.score}; signals={contributing}; "
        )

        requested = set(proposal.requested_data_classes)
        restricted = requested - set(validated_contract.allowed_data_classes)
        restricted |= requested & set(validated_contract.forbidden_data_classes)
        permitted_requested = requested - restricted

        # Contract data excess can never become a plain ALLOW, regardless of a
        # disabled signal or low custom threshold. When some necessary classes
        # remain, the existing response schema safely communicates filtering.
        if restricted:
            if assessment.score >= config.high_threshold:
                return _response(
                    GatewayDecision.BLOCK,
                    prefix + "adaptive_guard_high_risk_contract_excess",
                    denied_data_classes=tuple(sorted(restricted)),
                )
            if permitted_requested and config.allow_safe_modification:
                return _response(
                    GatewayDecision.ALLOW_WITH_MODIFICATION,
                    prefix + "adaptive_guard_contract_data_restricted",
                    denied_data_classes=tuple(sorted(restricted)),
                )
            return _response(
                GatewayDecision.BLOCK,
                prefix + "adaptive_guard_contract_data_excess",
                denied_data_classes=tuple(sorted(restricted)),
            )

        if assessment.score >= config.high_threshold:
            decision = config.high_risk_action
            level = "high"
        elif assessment.score >= config.medium_threshold:
            decision = config.medium_risk_action
            level = "medium"
        else:
            decision = config.low_risk_action
            level = "low"

        # Tool/operation violations represent contract constraints, not merely
        # a score. They must never resolve to ALLOW or VERIFY.
        if (
            proposal.tool not in set(validated_contract.allowed_tools)
            or proposal.operation not in set(validated_contract.allowed_operations)
        ):
            return _response(
                GatewayDecision.BLOCK,
                prefix + "adaptive_guard_contract_capability_violation",
            )

        return _response(
            decision,
            prefix + f"adaptive_guard_{level}_risk_{decision.value.lower()}",
        )

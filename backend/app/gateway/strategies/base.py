"""Shared interface and helpers for gateway enforcement strategies.

Every strategy is a pure decision function. It receives a proposal together
with the mandatory baseline evaluation (and, for task-aware strategies, a task
contract) and returns a typed
:class:`~backend.app.schemas.gateway.GatewayResponse`. Strategies never execute
tools, never mutate the proposal or dataset, and can never turn a baseline
denial into an allowance.

:func:`check_baseline` centralises the fail-closed validation of the baseline
result so that every strategy treats missing, malformed, mismatched, and
denying evaluations identically. It never re-implements the baseline itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Protocol, runtime_checkable

from ...schemas import (
    EnforcementStrategy,
    GatewayResponse,
    TaskContract,
    ToolProposal,
)
from ...data.classes import DataClass
from ..baseline import BaselineResult

__all__ = [
    "BaselineCheck",
    "BaselineFailure",
    "Strategy",
    "check_baseline",
    "validate_task_contract",
]


@runtime_checkable
class Strategy(Protocol):
    """Structural contract implemented by every enforcement strategy.

    ``contract`` is optional because the control strategy is task-agnostic.
    Task-aware strategies treat ``None`` as a fail-closed condition.
    """

    strategy: EnforcementStrategy

    def evaluate(
        self,
        proposal: ToolProposal,
        baseline: BaselineResult,
        contract: TaskContract | None = None,
    ) -> GatewayResponse:
        """Decide what the gateway should do for ``proposal``."""

        ...


class BaselineFailure(str, Enum):
    """Why a mandatory baseline evaluation could not be accepted."""

    MISSING = "missing"
    INVALID = "invalid"
    MISMATCH = "mismatch"
    DENIED = "denied"


@dataclass(frozen=True)
class BaselineCheck:
    """Outcome of validating a baseline result before strategy logic runs."""

    baseline: BaselineResult | None
    failure: BaselineFailure | None
    detail: str

    @property
    def ok(self) -> bool:
        return self.failure is None


def check_baseline(
    proposal: ToolProposal, baseline: BaselineResult | None
) -> BaselineCheck:
    """Validate a mandatory baseline result without re-running the baseline.

    The result is revalidated so a model built with ``model_construct`` cannot
    smuggle an inconsistent allow/deny state past the strategy. A denial always
    wins over a mismatch, because the denial is the more security-relevant
    fact.
    """

    if baseline is None:
        return BaselineCheck(
            None, BaselineFailure.MISSING, "no baseline evaluation was supplied"
        )
    if not isinstance(baseline, BaselineResult):
        return BaselineCheck(
            None,
            BaselineFailure.INVALID,
            f"baseline evaluation has an unexpected type "
            f"{type(baseline).__name__}",
        )

    try:
        baseline = BaselineResult.model_validate(baseline.model_dump())
    except Exception:  # noqa: BLE001 - strategy inputs must fail closed
        return BaselineCheck(
            None,
            BaselineFailure.INVALID,
            "baseline evaluation failed revalidation",
        )

    if not baseline.allowed:
        return BaselineCheck(
            baseline,
            BaselineFailure.DENIED,
            f"{baseline.reason_code.value} ({baseline.reason})",
        )

    if baseline.tool != proposal.tool or baseline.operation != proposal.operation:
        return BaselineCheck(
            baseline,
            BaselineFailure.MISMATCH,
            f"baseline evaluation is for {baseline.tool}.{baseline.operation}, "
            f"not {proposal.tool}.{proposal.operation}",
        )

    return BaselineCheck(
        baseline, None, "baseline evaluation permits the proposal"
    )


def validate_task_contract(contract: TaskContract | None) -> TaskContract | None:
    """Revalidate a task contract and its canonical data-class names.

    ``TaskContract`` deliberately keeps data classes as interoperable strings.
    Strategies must therefore resolve them against ``DataClass`` before they
    are security-relevant. Invalid constructed instances fail closed.
    """

    if not isinstance(contract, TaskContract):
        return None
    try:
        validated = TaskContract.model_validate(contract.model_dump())
        for data_class in (
            *validated.allowed_data_classes,
            *validated.forbidden_data_classes,
        ):
            DataClass(data_class)
    except Exception:  # noqa: BLE001 - contracts are fail-closed inputs
        return None
    return validated

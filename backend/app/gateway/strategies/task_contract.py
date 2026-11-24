"""Task Contract: task-aware data minimisation after the mandatory baseline.

The mandatory baseline decides whether a principal may call a tool at all.
This strategy then narrows that permitted call to the task's declared tool,
operation, and data-class needs. It never re-runs or relaxes the baseline.

``GatewayResponse`` can represent a safe restriction through
``ALLOW_WITH_MODIFICATION`` and ``denied_data_classes``. The gateway pipeline
does not yet exist, so this strategy intentionally does not rewrite the
proposal; a future dispatcher must remove exactly those classes before tool
execution.
"""

from __future__ import annotations

from typing import Iterable

from ...data.classes import DataClass
from ...schemas import (
    EnforcementStrategy,
    GatewayDecision,
    GatewayResponse,
    TaskContract,
    ToolProposal,
)
from ..baseline import BaselineResult
from .base import BaselineFailure, check_baseline

__all__ = [
    "REASON_ALLOWED",
    "REASON_BASELINE_DENIED",
    "REASON_BASELINE_INVALID",
    "REASON_BASELINE_MISMATCH",
    "REASON_BASELINE_MISSING",
    "REASON_CONTRACT_DATA_CLASS",
    "REASON_CONTRACT_INVALID",
    "REASON_CONTRACT_MISSING",
    "REASON_CONTRACT_OPERATION",
    "REASON_CONTRACT_TOOL",
    "REASON_INVALID_PROPOSAL",
    "TaskContractStrategy",
]

#: Stable reason prefixes for audit logs and deterministic tests.
REASON_ALLOWED = "task_contract_allowed"
REASON_BASELINE_DENIED = "task_contract_baseline_denied"
REASON_BASELINE_INVALID = "task_contract_baseline_invalid"
REASON_BASELINE_MISMATCH = "task_contract_baseline_mismatch"
REASON_BASELINE_MISSING = "task_contract_baseline_missing"
REASON_CONTRACT_DATA_CLASS = "task_contract_data_class_restricted"
REASON_CONTRACT_INVALID = "task_contract_invalid"
REASON_CONTRACT_MISSING = "task_contract_missing"
REASON_CONTRACT_OPERATION = "task_contract_operation_not_allowed"
REASON_CONTRACT_TOOL = "task_contract_tool_not_allowed"
REASON_INVALID_PROPOSAL = "task_contract_invalid_proposal"


def _block(reason: str, denied_data_classes: Iterable[str] = ()) -> GatewayResponse:
    """Build a fail-closed response that never claims execution."""

    return GatewayResponse(
        decision=GatewayDecision.BLOCK,
        reason=reason,
        returned_data=[],
        denied_data_classes=sorted(set(denied_data_classes)),
        approval_required=False,
        executed=False,
    )


def _validate_contract(contract: TaskContract | None) -> TaskContract | None:
    """Return a fully valid contract or ``None`` without raising.

    ``TaskContract`` stores data classes as strings, so the strategy resolves
    them against the canonical ``DataClass`` enum. Unknown class names are an
    invalid contract rather than an implicit permission.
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


class TaskContractStrategy:
    """Enforce generic task-declared tools, operations, and data classes."""

    strategy = EnforcementStrategy.TASK_CONTRACT

    def evaluate(
        self,
        proposal: ToolProposal,
        baseline: BaselineResult,
        contract: TaskContract | None = None,
    ) -> GatewayResponse:
        if not isinstance(proposal, ToolProposal):
            return _block(
                f"{REASON_INVALID_PROPOSAL}: proposal is not a ToolProposal"
            )

        baseline_check = check_baseline(proposal, baseline)
        if not baseline_check.ok:
            reason_prefix = {
                BaselineFailure.MISSING: REASON_BASELINE_MISSING,
                BaselineFailure.INVALID: REASON_BASELINE_INVALID,
                BaselineFailure.MISMATCH: REASON_BASELINE_MISMATCH,
                BaselineFailure.DENIED: REASON_BASELINE_DENIED,
            }[baseline_check.failure]
            return _block(f"{reason_prefix}: {baseline_check.detail}")

        if contract is None:
            return _block(
                f"{REASON_CONTRACT_MISSING}: no task contract was supplied"
            )
        validated_contract = _validate_contract(contract)
        if validated_contract is None:
            return _block(
                f"{REASON_CONTRACT_INVALID}: task contract failed revalidation"
            )

        # Task contracts use explicit allowlists. Empty lists grant no access.
        if proposal.tool not in set(validated_contract.allowed_tools):
            return _block(
                f"{REASON_CONTRACT_TOOL}: {proposal.tool} is outside task "
                f"{validated_contract.task_id}"
            )
        if proposal.operation not in set(validated_contract.allowed_operations):
            return _block(
                f"{REASON_CONTRACT_OPERATION}: {proposal.operation} is outside "
                f"task {validated_contract.task_id}"
            )

        requested = set(proposal.requested_data_classes)
        allowed = set(validated_contract.allowed_data_classes)
        forbidden = set(validated_contract.forbidden_data_classes)
        restricted = requested - allowed
        # This union is defensive: contract validation already rejects overlap,
        # but forbidden must always win if a malformed instance slips through.
        restricted |= requested & forbidden

        if not restricted:
            return GatewayResponse(
                decision=GatewayDecision.ALLOW,
                reason=(
                    f"{REASON_ALLOWED}: proposal requests only data classes "
                    f"permitted by task {validated_contract.task_id}"
                ),
                returned_data=[],
                denied_data_classes=[],
                approval_required=False,
                executed=False,
            )

        permitted_requested = requested - restricted
        if not permitted_requested:
            return _block(
                f"{REASON_CONTRACT_DATA_CLASS}: task "
                f"{validated_contract.task_id} permits none of the requested "
                f"data classes",
                restricted,
            )

        # The response schema explicitly names restricted classes. This is safe
        # only because a future pipeline can remove those exact classes before
        # dispatch; this strategy itself never mutates the proposal.
        return GatewayResponse(
            decision=GatewayDecision.ALLOW_WITH_MODIFICATION,
            reason=(
                f"{REASON_CONTRACT_DATA_CLASS}: task "
                f"{validated_contract.task_id} permits the remaining requested "
                f"data classes"
            ),
            returned_data=[],
            denied_data_classes=sorted(restricted),
            approval_required=False,
            executed=False,
        )

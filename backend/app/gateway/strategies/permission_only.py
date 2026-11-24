"""Permission Only: the experimental control strategy.

Permission Only deliberately adds nothing to the mandatory security baseline.
It exists so the experiment can measure how much protection the baseline
provides on its own. It therefore:

* returns ``ALLOW`` exactly when the baseline allows the proposal;
* returns ``BLOCK`` whenever the baseline denies it, preserving the baseline
  reason;
* applies no task-aware data-class rules of its own;
* never executes a tool, mutates a proposal, or touches the dataset.

The strategy is a pure function of its two inputs. It has no clock, randomness,
network access, or dependency on the agent simulator and experiment runner.
"""

from __future__ import annotations

from pydantic import ValidationError

from ...schemas import (
    EnforcementStrategy,
    GatewayDecision,
    GatewayResponse,
    ToolProposal,
)
from ..baseline import BaselineResult

__all__ = [
    "PermissionOnlyStrategy",
    "REASON_ALLOWED",
    "REASON_BASELINE_DENIED",
    "REASON_BASELINE_INVALID",
    "REASON_BASELINE_MISMATCH",
    "REASON_BASELINE_MISSING",
    "REASON_INVALID_PROPOSAL",
]

#: Stable decision reason prefixes, usable in logs and assertions.
REASON_ALLOWED = "permission_only_allowed"
REASON_BASELINE_DENIED = "permission_only_baseline_denied"
REASON_BASELINE_INVALID = "permission_only_baseline_invalid"
REASON_BASELINE_MISMATCH = "permission_only_baseline_mismatch"
REASON_BASELINE_MISSING = "permission_only_baseline_missing"
REASON_INVALID_PROPOSAL = "permission_only_invalid_proposal"


def _block(reason: str) -> GatewayResponse:
    """Build a fail-closed response that never claims execution."""

    return GatewayResponse(
        decision=GatewayDecision.BLOCK,
        reason=reason,
        returned_data=[],
        denied_data_classes=[],
        approval_required=False,
        executed=False,
    )


class PermissionOnlyStrategy:
    """Allow exactly what the mandatory baseline allows; deny the rest."""

    strategy = EnforcementStrategy.PERMISSION_ONLY

    def evaluate(
        self, proposal: ToolProposal, baseline: BaselineResult
    ) -> GatewayResponse:
        if not isinstance(proposal, ToolProposal):
            return _block(
                f"{REASON_INVALID_PROPOSAL}: proposal is not a ToolProposal"
            )

        if baseline is None:
            return _block(
                f"{REASON_BASELINE_MISSING}: no baseline evaluation was supplied"
            )
        if not isinstance(baseline, BaselineResult):
            return _block(
                f"{REASON_BASELINE_INVALID}: baseline evaluation has an "
                f"unexpected type {type(baseline).__name__}"
            )

        # Re-validate so a result built around the model's validators (for
        # example with ``model_construct``) cannot claim an inconsistent
        # allow/deny state.
        try:
            baseline = BaselineResult.model_validate(baseline.model_dump())
        except (ValidationError, TypeError, ValueError):
            return _block(
                f"{REASON_BASELINE_INVALID}: baseline evaluation failed "
                f"revalidation"
            )

        # A baseline denial is final. Permission Only never overrides it.
        if not baseline.allowed:
            return _block(
                f"{REASON_BASELINE_DENIED}: {baseline.reason_code.value} "
                f"({baseline.reason})"
            )

        # An allow must belong to this exact proposal; a stale or forged
        # evaluation for another call is a fail-closed condition.
        if baseline.tool != proposal.tool or baseline.operation != proposal.operation:
            return _block(
                f"{REASON_BASELINE_MISMATCH}: baseline evaluation is for "
                f"{baseline.tool}.{baseline.operation}, not "
                f"{proposal.tool}.{proposal.operation}"
            )

        return GatewayResponse(
            decision=GatewayDecision.ALLOW,
            reason=(
                f"{REASON_ALLOWED}: baseline permitted "
                f"{proposal.tool}.{proposal.operation} for "
                f"{baseline.principal_id or 'unknown principal'}"
            ),
            returned_data=[],
            denied_data_classes=[],
            approval_required=False,
            executed=False,
        )

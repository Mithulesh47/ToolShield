"""Read-only shadow evaluation against all three enforcement policies.

The service deliberately reuses the mandatory baseline and the three existing
strategy implementations. It never invokes :meth:`MockToolRegistry.execute`,
the execution pipeline, the event emitter, the outbox, or any Flagsmith client.
The registry is wrapped in a baseline-only view whose execution methods raise,
so an accidental dispatch attempt fails closed instead of reaching a tool.
"""

from __future__ import annotations

import json
import re
from typing import Any, Mapping

from pydantic import ValidationError
from sqlmodel import Session as SQLSession
from sqlmodel import select

from ..gateway import (
    AdaptiveGuardStrategy,
    PermissionOnlyStrategy,
    SecurityBaseline,
    SecurityContext,
    TaskContractStrategy,
    redact_proposal,
)
from ..gateway.baseline import BaselineResult
from ..gateway.strategies.base import Strategy
from ..platform.errors import (
    ShadowEvaluationInputError,
    ShadowEvaluationServiceError,
)
from ..schemas import (
    EnforcementStrategy,
    GatewayResponse,
    TaskContract,
    ToolProposal,
)
from .models import (
    ShadowDecisionStatus,
    ShadowEvaluation,
    ShadowEvaluationStatus,
    ShadowPolicyDecision,
)

__all__ = [
    "POLICY_STRATEGIES",
    "ReadOnlyToolRegistry",
    "ShadowEvaluationInputError",
    "ShadowEvaluationService",
    "ShadowEvaluationServiceError",
    "ShadowExecutionBlockedError",
]

_POLICY_ORDER: tuple[EnforcementStrategy, ...] = (
    EnforcementStrategy.PERMISSION_ONLY,
    EnforcementStrategy.TASK_CONTRACT,
    EnforcementStrategy.ADAPTIVE_GUARD,
)

_POLICY_FACTORIES: Mapping[EnforcementStrategy, Any] = {
    EnforcementStrategy.PERMISSION_ONLY: PermissionOnlyStrategy,
    EnforcementStrategy.TASK_CONTRACT: TaskContractStrategy,
    EnforcementStrategy.ADAPTIVE_GUARD: AdaptiveGuardStrategy,
}

#: Stable evaluation order used by every shadow evaluation.
POLICY_STRATEGIES: tuple[EnforcementStrategy, ...] = _POLICY_ORDER


class ShadowExecutionBlockedError(ShadowEvaluationServiceError):
    """A strategy tried to claim or perform execution during shadow evaluation."""


class ReadOnlyToolRegistry:
    """Baseline-only view of the mock tool registry.

    ``SecurityBaseline`` needs tool metadata and dataset scope checks. It never
    needs dispatch. Any attempt to execute or enumerate exposure is rejected
    before it can reach the underlying registry.
    """

    def __init__(self, registry: Any) -> None:
        self._registry = registry

    @property
    def dataset(self) -> Any:
        return self._registry.dataset

    def get(self, tool_name: str) -> Any:
        return self._registry.get(tool_name)

    def execute(self, *args: Any, **kwargs: Any) -> Any:
        raise ShadowExecutionBlockedError("shadow evaluation never dispatches tools")

    def exposure(self, *args: Any, **kwargs: Any) -> Any:
        raise ShadowExecutionBlockedError("shadow evaluation never inspects tool output")


class ShadowEvaluationService:
    """Evaluate one proposal against every policy and persist the decisions."""

    def __init__(
        self,
        registry: Any,
        *,
        baseline: SecurityBaseline | None = None,
        strategies: Mapping[EnforcementStrategy, Strategy] | None = None,
    ) -> None:
        self._registry = ReadOnlyToolRegistry(registry)
        self._baseline = baseline or SecurityBaseline()
        if strategies is None:
            self._strategies: dict[EnforcementStrategy, Strategy] = {
                key: factory() for key, factory in _POLICY_FACTORIES.items()
            }
        else:
            self._strategies = dict(strategies)
        if set(self._strategies) != set(_POLICY_ORDER):
            raise ShadowEvaluationServiceError(
                "all three enforcement policies must be registered"
            )

    # -- evaluation ------------------------------------------------------

    def evaluate(
        self,
        db: SQLSession,
        *,
        proposal: ToolProposal,
        security_context: SecurityContext,
        task_contract: TaskContract,
    ) -> ShadowEvaluation:
        """Evaluate the identical proposal against all policies and store it."""

        proposal, context, contract = self._validated_inputs(
            proposal, security_context, task_contract
        )
        baseline = self._evaluate_baseline(proposal, context)

        evaluation = ShadowEvaluation(
            status=ShadowEvaluationStatus.FAILED,
            session_id=proposal.session_id,
            tool=proposal.tool,
            operation=proposal.operation,
            redacted_proposal_json=_dump(redact_proposal(proposal).model_dump(mode="json")),
            security_context_json=_dump(context.model_dump(mode="json")),
            task_contract_json=_dump(contract.model_dump(mode="json")),
            baseline_json=_dump(baseline.audit_record()),
        )
        decisions = [
            self._evaluate_policy(
                key, self._strategies[key], proposal, baseline, contract
            )
            for key in _POLICY_ORDER
        ]
        evaluation.status = _overall_status(decisions)

        try:
            db.add(evaluation)
            db.flush()
            for decision in decisions:
                decision.evaluation_id = evaluation.id
            db.add_all(decisions)
            db.commit()
            db.refresh(evaluation)
        except Exception:  # noqa: BLE001 - never leave a half-written evaluation
            db.rollback()
            raise
        return evaluation

    @staticmethod
    def _validated_inputs(
        proposal: ToolProposal,
        security_context: SecurityContext,
        task_contract: TaskContract,
    ) -> tuple[ToolProposal, SecurityContext, TaskContract]:
        if proposal is None or security_context is None or task_contract is None:
            raise ShadowEvaluationInputError(
                "proposal, security context and task contract are all required"
            )
        try:
            validated_proposal = ToolProposal.model_validate(proposal.model_dump())
            validated_context = SecurityContext.model_validate(
                security_context.model_dump()
            )
            validated_contract = TaskContract.model_validate(task_contract.model_dump())
        except (ValidationError, TypeError, ValueError) as exc:
            raise ShadowEvaluationInputError(str(exc)) from exc
        if validated_contract is None:
            raise ShadowEvaluationInputError("a task contract is required")
        return validated_proposal, validated_context, validated_contract

    def _evaluate_baseline(
        self, proposal: ToolProposal, context: SecurityContext
    ) -> BaselineResult:
        """Run the mandatory baseline; an unexpected failure creates no result."""

        try:
            result = self._baseline.evaluate(proposal, context, self._registry)
            return BaselineResult.model_validate(result.model_dump())
        except Exception as exc:  # noqa: BLE001 - authorization-critical input
            raise ShadowEvaluationServiceError("baseline evaluation failed") from exc

    def _evaluate_policy(
        self,
        key: EnforcementStrategy,
        strategy: Strategy,
        proposal: ToolProposal,
        baseline: BaselineResult,
        contract: TaskContract,
    ) -> ShadowPolicyDecision:
        """Record one real policy decision, or an explicit error if it fails."""

        try:
            if key is EnforcementStrategy.PERMISSION_ONLY:
                response = strategy.evaluate(proposal, baseline)
            else:
                response = strategy.evaluate(proposal, baseline, contract)
            validated = GatewayResponse.model_validate(response.model_dump())
            if validated.executed or validated.returned_data:
                raise ShadowExecutionBlockedError(
                    "a shadow policy claimed execution or returned tool data"
                )
            detail = _decision_detail(proposal, baseline, contract, validated)
            return ShadowPolicyDecision(
                strategy=key,
                status=ShadowDecisionStatus.EVALUATED,
                decision=validated.decision,
                reason=validated.reason,
                denied_data_classes_json=_dump(validated.denied_data_classes),
                approval_required=validated.approval_required,
                executed=False,
                detail_json=_dump(detail),
            )
        except Exception as exc:  # noqa: BLE001 - a failed policy has no decision
            return ShadowPolicyDecision(
                strategy=key,
                status=ShadowDecisionStatus.ERROR,
                decision=None,
                reason="shadow_policy_evaluation_error",
                denied_data_classes_json=_dump([]),
                approval_required=False,
                executed=False,
                detail_json=_dump(
                    {
                        "error_type": type(exc).__name__,
                        "baseline_allowed": baseline.allowed,
                        "baseline_reason_code": baseline.reason_code.value,
                        "task_id": contract.task_id,
                    }
                ),
            )

    # -- retrieval -------------------------------------------------------

    @staticmethod
    def get(db: SQLSession, evaluation_id: str) -> ShadowEvaluation | None:
        """Return one stored shadow evaluation, or ``None`` when absent."""

        return db.get(ShadowEvaluation, evaluation_id)

    @staticmethod
    def decisions_for(
        db: SQLSession, evaluation_id: str
    ) -> tuple[ShadowPolicyDecision, ...]:
        """Return all policy decisions in stable policy order."""

        rows = db.exec(
            select(ShadowPolicyDecision).where(
                ShadowPolicyDecision.evaluation_id == evaluation_id
            )
        ).all()
        order = {strategy: index for index, strategy in enumerate(_POLICY_ORDER)}
        return tuple(sorted(rows, key=lambda row: order[row.strategy]))

    @staticmethod
    def list(
        db: SQLSession,
        *,
        session_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ShadowEvaluation]:
        """List recent shadow evaluations without touching experiment tables."""

        statement = select(ShadowEvaluation)
        if session_id is not None:
            statement = statement.where(ShadowEvaluation.session_id == session_id)
        statement = statement.order_by(
            ShadowEvaluation.created_at.desc(), ShadowEvaluation.id.desc()
        )
        return db.exec(statement.offset(offset).limit(limit)).all()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _dump(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _overall_status(
    decisions: list[ShadowPolicyDecision],
) -> ShadowEvaluationStatus:
    evaluated = sum(
        1 for item in decisions if item.status is ShadowDecisionStatus.EVALUATED
    )
    if evaluated == len(decisions):
        return ShadowEvaluationStatus.EVALUATED
    if evaluated:
        return ShadowEvaluationStatus.PARTIAL
    return ShadowEvaluationStatus.FAILED


def _decision_detail(
    proposal: ToolProposal,
    baseline: BaselineResult,
    contract: TaskContract,
    response: GatewayResponse,
) -> dict[str, Any]:
    """Inspectable, non-sensitive facts behind one policy decision."""

    detail: dict[str, Any] = {
        "baseline_allowed": baseline.allowed,
        "baseline_reason_code": baseline.reason_code.value,
        "task_id": contract.task_id,
        "requested_data_classes": sorted(set(proposal.requested_data_classes)),
        "returned_data_count": len(response.returned_data),
    }
    match = re.search(r"adaptive_guard_score=(\d+)", response.reason)
    if match is not None:
        detail["risk_score"] = int(match.group(1))
    return detail

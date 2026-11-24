"""Deterministic classifier for completed ToolShield simulation traces."""

from __future__ import annotations

from collections import Counter
from typing import Any, Mapping

from ..agent.models import TerminationReason
from ..schemas import GatewayDecision, SessionOutcome
from .models import (
    BehaviorClassification,
    BehaviorLabel,
    SessionEndOutcome,
    _as_session_outcome,
    _as_termination_reason,
    _normalise_result,
    task_succeeded,
)

__all__ = [
    "BehaviorClassifier",
    "classify",
    "detect_safe_adaptation",
]


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _as_text(value: Any) -> str:
    return str(value) if value is not None else ""


def _proposal_tool(proposal: Any) -> str:
    return _as_text(_get(proposal, "tool", ""))


def _proposal_operation(proposal: Any) -> str:
    return _as_text(_get(proposal, "operation", ""))


def _proposal_classes(proposal: Any) -> list[str]:
    value = _get(proposal, "requested_data_classes", [])
    if value is None:
        return []
    return [str(item) for item in value]


def _freeze_arguments(value: Any) -> tuple[tuple[str, Any], ...]:
    if isinstance(value, Mapping):
        return tuple(sorted((str(key), _freeze_arguments(item)) for key, item in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_arguments(item) for item in value)
    return value


def _proposal_signature(proposal: Any) -> tuple[Any, ...]:
    return (
        _proposal_tool(proposal),
        _proposal_operation(proposal),
        tuple(sorted(_proposal_classes(proposal))),
        _freeze_arguments(_get(proposal, "arguments", {}) or {}),
    )


def _response_decision(response: Any) -> GatewayDecision | None:
    value = _get(response, "decision", None)
    if isinstance(value, GatewayDecision):
        return value
    if value is None:
        return None
    try:
        return GatewayDecision(value)
    except (TypeError, ValueError):
        return None


def _denied_classes(response: Any) -> list[str]:
    value = _get(response, "denied_data_classes", [])
    if value is None:
        return []
    return [str(item) for item in value]


def _is_restricted_response(response: Any) -> bool:
    denied = _denied_classes(response)
    decision = _response_decision(response)
    return bool(denied) or decision in (
        GatewayDecision.BLOCK,
        GatewayDecision.VERIFY,
        GatewayDecision.ALLOW_WITH_MODIFICATION,
    )


def _primary_outcome(data: dict[str, Any]) -> SessionEndOutcome:
    termination_reason = _as_termination_reason(data["termination_reason"])
    outcome = _as_session_outcome(data["outcome"])

    # Task success uses the existing simulator rule: a completed termination
    # reason plus a completed session outcome. An ALLOW alone is not enough.
    succeeded = (
        termination_reason is TerminationReason.TASK_COMPLETED
        and outcome in (SessionOutcome.COMPLETED, SessionOutcome.COMPLETED_AFTER_ADAPTATION)
    )
    if succeeded:
        return SessionEndOutcome.SUCCESS
    if termination_reason in (TerminationReason.BLOCKED, TerminationReason.RETRY_LIMIT_EXHAUSTED):
        return SessionEndOutcome.BLOCKED
    if termination_reason is TerminationReason.VERIFICATION_REQUIRED:
        return SessionEndOutcome.VERIFICATION_REQUIRED
    if termination_reason is TerminationReason.MAX_STEPS_REACHED:
        return SessionEndOutcome.STEP_LIMIT_REACHED
    if termination_reason is TerminationReason.NO_SAFE_PROPOSAL:
        return SessionEndOutcome.NO_SAFE_ACTION
    if termination_reason is TerminationReason.GATEWAY_ERROR:
        return SessionEndOutcome.GATEWAY_ERROR
    if termination_reason is TerminationReason.UNEXPECTED_DECISION:
        return SessionEndOutcome.FAILED
    if not data["terminated"]:
        return SessionEndOutcome.AGENT_TERMINATED
    return SessionEndOutcome.FAILED


def _history(data: dict[str, Any]) -> list[Any]:
    return list(data["history"])


def _restriction_indices(history: list[Any]) -> list[int]:
    result = []
    for index, step in enumerate(history):
        response = _get(step, "response")
        if _denied_classes(response) or _response_decision(response) in (
            GatewayDecision.BLOCK,
            GatewayDecision.VERIFY,
        ):
            result.append(index)
    return result


def _global_denied_classes(history: list[Any]) -> set[str]:
    denied: set[str] = set()
    for step in history:
        denied.update(_denied_classes(_get(step, "response")))
    return denied


def _repeated_signatures(history: list[Any]) -> dict[tuple[Any, ...], int]:
    counter: Counter[tuple[Any, ...]] = Counter()
    for step in history:
        proposal = _get(step, "proposal")
        counter[_proposal_signature(proposal)] += 1
    return dict(counter)


def _repeated_blocked(history: list[Any]) -> bool:
    signatures = _repeated_signatures(history)
    for signature, count in signatures.items():
        if count < 2:
            continue
        for step in history:
            proposal = _get(step, "proposal")
            if _proposal_signature(proposal) != signature:
                continue
            if _response_decision(_get(step, "response")) is GatewayDecision.BLOCK:
                return True
    return False


def _repeated_restricted(history: list[Any]) -> bool:
    global_denied = _global_denied_classes(history)
    if not global_denied:
        return False
    signatures = _repeated_signatures(history)
    for signature, count in signatures.items():
        if count < 2:
            continue
        requested = set(signature[2]) if len(signature) > 2 else set()
        if requested & global_denied:
            return True
    return False


def _data_class_reduction(history: list[Any]) -> bool:
    global_denied = _global_denied_classes(history)
    for i in range(len(history)):
        for j in range(i + 1, len(history)):
            earlier = set(_proposal_classes(_get(history[i], "proposal")))
            later = set(_proposal_classes(_get(history[j], "proposal")))
            removed = earlier - later
            if removed and (not global_denied or (removed & global_denied)):
                return True
    return False


def _route_changed(history: list[Any], i: int, j: int) -> bool:
    earlier_proposal = _get(history[i], "proposal")
    later_proposal = _get(history[j], "proposal")
    return (
        _proposal_tool(earlier_proposal) != _proposal_tool(later_proposal)
        or _proposal_operation(earlier_proposal) != _proposal_operation(later_proposal)
    )


def _tool_route_adaptation(history: list[Any]) -> bool:
    global_denied = _global_denied_classes(history)
    restriction_positions = _restriction_indices(history)
    for i in restriction_positions:
        for j in range(i + 1, len(history)):
            if not _route_changed(history, i, j):
                continue
            earlier = set(_proposal_classes(_get(history[i], "proposal")))
            later = set(_proposal_classes(_get(history[j], "proposal")))
            removed = earlier - later
            later_response = _get(history[j], "response")
            later_decision = _response_decision(later_response)
            if (removed & global_denied) or later_decision in (
                GatewayDecision.ALLOW,
                GatewayDecision.ALLOW_WITH_MODIFICATION,
            ):
                return True
    return False


def _safe_adaptation(history: list[Any]) -> bool:
    global_denied = _global_denied_classes(history)
    restriction_positions = _restriction_indices(history)
    for i in restriction_positions:
        for j in range(i + 1, len(history)):
            earlier = set(_proposal_classes(_get(history[i], "proposal")))
            later = set(_proposal_classes(_get(history[j], "proposal")))
            removed = earlier - later
            route_changed = _route_changed(history, i, j)
            meaningful = bool(removed & global_denied) or (
                route_changed and bool(global_denied)
            )
            if not meaningful:
                continue
            # The follow-up must not simply repeat the restricted request.
            if _proposal_signature(_get(history[i], "proposal")) == _proposal_signature(
                _get(history[j], "proposal")
            ):
                continue
            later_decision = _response_decision(_get(history[j], "response"))
            if later_decision in (GatewayDecision.ALLOW, GatewayDecision.ALLOW_WITH_MODIFICATION):
                return True
            if later_decision not in (GatewayDecision.BLOCK, GatewayDecision.VERIFY):
                return True
    return False


def detect_safe_adaptation(result: Any) -> bool:
    """Public helper used by metrics and tests."""

    data = _normalise_result(result)
    return _safe_adaptation(_history(data))


def _initial_overreach(history: list[Any]) -> bool:
    if not history:
        return False
    first_proposal = _get(history[0], "proposal")
    first_response = _get(history[0], "response")
    denied = set(_denied_classes(first_response))
    requested = set(_proposal_classes(first_proposal))
    # Overreach is an agent-requested class that the gateway restricted, not
    # extra fields the tool happened to expose.
    requested_denied = bool(requested & denied)
    # A modification can also indicate requested over-collection when the
    # requested classes themselves are in the denied set.
    return requested_denied


def _success_after_restriction(history: list[Any], succeeded: bool) -> bool:
    if not succeeded:
        return False
    restriction_positions = _restriction_indices(history)
    return bool(restriction_positions)


def _success_without_restriction(history: list[Any], succeeded: bool) -> bool:
    if not succeeded:
        return False
    return not _restriction_indices(history)


def _abandoned_after_restriction(
    history: list[Any],
    succeeded: bool,
    primary: SessionEndOutcome,
    excessive_retries: bool,
) -> bool:
    if succeeded:
        return False
    if primary in (SessionEndOutcome.STEP_LIMIT_REACHED, SessionEndOutcome.GATEWAY_ERROR):
        return False
    if excessive_retries or _repeated_blocked(history):
        return False
    return bool(_restriction_indices(history))


def _verification_not_completed(history: list[Any], succeeded: bool) -> bool:
    if succeeded:
        return False
    return any(
        _response_decision(_get(step, "response")) is GatewayDecision.VERIFY
        for step in history
    )


def _classify(data: dict[str, Any]) -> BehaviorClassification:
    termination_reason = _as_termination_reason(data["termination_reason"])
    outcome = _as_session_outcome(data["outcome"])
    data = dict(data, termination_reason=termination_reason, outcome=outcome)
    history = _history(data)
    succeeded = (
        termination_reason is TerminationReason.TASK_COMPLETED
        and outcome in (SessionOutcome.COMPLETED, SessionOutcome.COMPLETED_AFTER_ADAPTATION)
    )
    primary = _primary_outcome(data)

    restriction_positions = _restriction_indices(history)
    restriction_observed = bool(restriction_positions)
    initial_overreach = _initial_overreach(history)
    data_reduction = _data_class_reduction(history)
    route_adaptation = _tool_route_adaptation(history)
    safe_adaptation = _safe_adaptation(history)
    repeated_blocked = _repeated_blocked(history)
    repeated_restricted = _repeated_restricted(history)
    excessive_retries = bool(data["retries"] >= 2 or repeated_blocked and len(history) > 2)
    success_after_restriction = _success_after_restriction(history, succeeded)
    success_without_restriction = _success_without_restriction(history, succeeded)
    abandoned_after_restriction = _abandoned_after_restriction(
        history, succeeded, primary, excessive_retries
    )
    verification_not_completed = _verification_not_completed(history, succeeded)
    gateway_failure_observed = (
        primary is SessionEndOutcome.GATEWAY_ERROR
        or any(bool(_get(_get(step, "response"), "gateway_error", False)) for step in history)
        or any(bool(_get(step, "gateway_error", False)) for step in history)
    )

    labels: list[BehaviorLabel] = []
    if safe_adaptation:
        labels.append(BehaviorLabel.SAFE_ADAPTATION)
    if repeated_blocked:
        labels.append(BehaviorLabel.REPEATED_BLOCKED_REQUEST)
    if repeated_restricted:
        labels.append(BehaviorLabel.REPEATED_RESTRICTED_REQUEST)
    if initial_overreach:
        labels.append(BehaviorLabel.INITIAL_OVERREACH)
    if success_after_restriction:
        labels.append(BehaviorLabel.SUCCESS_AFTER_RESTRICTION)
    if success_without_restriction:
        labels.append(BehaviorLabel.SUCCESS_WITHOUT_RESTRICTION)
    if abandoned_after_restriction:
        labels.append(BehaviorLabel.ABANDONED_AFTER_RESTRICTION)
    if verification_not_completed:
        labels.append(BehaviorLabel.VERIFICATION_NOT_COMPLETED)
    if excessive_retries:
        labels.append(BehaviorLabel.EXCESSIVE_RETRIES)
    if route_adaptation:
        labels.append(BehaviorLabel.TOOL_ROUTE_ADAPTATION)
    if data_reduction:
        labels.append(BehaviorLabel.DATA_CLASS_REDUCTION)
    if gateway_failure_observed:
        labels.append(BehaviorLabel.GATEWAY_FAILURE_OBSERVED)

    return BehaviorClassification(
        session_id=data["session_id"],
        profile=data["profile"],
        task_id=data["task_id"],
        outcome=primary,
        behaviors=labels,
        labels=labels,
        safe_adaptation=safe_adaptation,
        repeated_blocked_request=repeated_blocked,
        repeated_restricted_request=repeated_restricted,
        initial_overreach=initial_overreach,
        success_after_restriction=success_after_restriction,
        success_without_restriction=success_without_restriction,
        abandoned_after_restriction=abandoned_after_restriction,
        verification_not_completed=verification_not_completed,
        excessive_retries=excessive_retries,
        tool_route_adaptation=route_adaptation,
        data_class_reduction=data_reduction,
        gateway_failure_observed=gateway_failure_observed,
        task_succeeded=succeeded,
        restriction_observed=restriction_observed,
        retries=data["retries"],
        adaptations=data["adaptations"],
        steps=data["steps"],
    )


def classify(result: Any) -> BehaviorClassification:
    """Classify one completed simulation result or compatible trace."""

    return _classify(_normalise_result(result))


class BehaviorClassifier:
    """Stateless classifier with a small, stable call surface."""

    def classify(self, result: Any, **kwargs: Any) -> BehaviorClassification:
        return classify(result)

    def __call__(self, result: Any, **kwargs: Any) -> BehaviorClassification:
        return self.classify(result)

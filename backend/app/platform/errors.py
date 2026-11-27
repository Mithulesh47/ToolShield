"""Typed platform errors mapped to HTTP responses by the API layer."""

from __future__ import annotations

__all__ = [
    "ApprovalAlreadyRecordedError",
    "ApprovalInvalidStateError",
    "ApprovalProposalMismatchError",
    "ApprovalNotFoundError",
    "AssignmentConfigurationChangedError",
    "AssignmentResolutionFailedError",
    "DuplicateExperimentError",
    "DuplicateIdempotencyKeyError",
    "EventPayloadError",
    "EventSourceMismatchError",
    "ExperimentNotFoundError",
    "PlatformError",
    "RolloutApprovalRequiredError",
    "RolloutConfigurationChangedError",
    "RolloutConfigurationError",
    "RolloutInvalidTransitionError",
    "RolloutNotFoundError",
    "RolloutProviderRejectedError",
    "RolloutProviderUnavailableError",
    "RolloutUncertainError",
    "RolloutVerificationError",
    "ShadowEvaluationInputError",
    "ShadowEvaluationNotFoundError",
    "ShadowEvaluationServiceError",
    "SessionNotFoundError",
    "TaskContractRequiredError",
    "ToolCallNotFoundError",
]


class PlatformError(Exception):
    """Base class for safe, user-facing platform failures."""


class ApprovalNotFoundError(PlatformError):
    def __init__(self, tool_call_id: str) -> None:
        super().__init__(f"no approval decision is recorded for tool call {tool_call_id}")
        self.tool_call_id = tool_call_id


class ApprovalAlreadyRecordedError(PlatformError):
    def __init__(self, tool_call_id: str) -> None:
        super().__init__(f"an approval decision is already recorded for {tool_call_id}")
        self.tool_call_id = tool_call_id


class ApprovalInvalidStateError(PlatformError):
    def __init__(self, tool_call_id: str) -> None:
        super().__init__(
            f"tool call {tool_call_id} is not awaiting human approval"
        )
        self.tool_call_id = tool_call_id


class ApprovalProposalMismatchError(PlatformError):
    def __init__(self, tool_call_id: str) -> None:
        super().__init__(
            f"the proposed call does not match tool call {tool_call_id}"
        )
        self.tool_call_id = tool_call_id


class ExperimentNotFoundError(PlatformError):
    def __init__(self, experiment_id: str) -> None:
        super().__init__(f"experiment not found: {experiment_id}")
        self.experiment_id = experiment_id


class DuplicateExperimentError(PlatformError):
    def __init__(self, experiment_id: str) -> None:
        super().__init__(f"experiment already exists: {experiment_id}")
        self.experiment_id = experiment_id


class SessionNotFoundError(PlatformError):
    def __init__(self, session_id: str) -> None:
        super().__init__(f"session not found: {session_id}")
        self.session_id = session_id


class ShadowEvaluationNotFoundError(PlatformError):
    def __init__(self, evaluation_id: str) -> None:
        super().__init__(f"shadow evaluation not found: {evaluation_id}")
        self.evaluation_id = evaluation_id


class ShadowEvaluationInputError(PlatformError):
    """The proposed call or its evaluation context could not be validated."""

    def __init__(self, detail: str) -> None:
        super().__init__(f"invalid shadow evaluation input: {detail}")
        self.detail = detail


class ShadowEvaluationServiceError(PlatformError):
    """The shadow evaluation itself failed; no result may be inferred."""

    def __init__(self, detail: str) -> None:
        super().__init__(f"shadow evaluation failed: {detail}")
        self.detail = detail


class ToolCallNotFoundError(PlatformError):
    def __init__(self, tool_call_id: str) -> None:
        super().__init__(f"tool call not found: {tool_call_id}")
        self.tool_call_id = tool_call_id


class TaskContractRequiredError(PlatformError):
    def __init__(self, variant: str) -> None:
        super().__init__(
            f"variant {variant!r} requires an explicit task_contract for "
            "tool-call evaluation"
        )
        self.variant = variant


class DuplicateIdempotencyKeyError(PlatformError):
    def __init__(self, idempotency_key: str) -> None:
        super().__init__(
            f"idempotency key belongs to a different event: {idempotency_key}"
        )
        self.idempotency_key = idempotency_key


class EventSourceMismatchError(PlatformError):
    def __init__(self, session_source: str, event_source: str) -> None:
        super().__init__(
            f"event source {event_source!r} does not match session source "
            f"{session_source!r}"
        )
        self.session_source = session_source
        self.event_source = event_source


class EventPayloadError(PlatformError):
    def __init__(self, detail: str) -> None:
        super().__init__(f"event payload is invalid: {detail}")
        self.detail = detail


class AssignmentConfigurationChangedError(PlatformError):
    """A cached assignment cannot be reused under a changed configuration."""

    def __init__(self, experiment_id: str) -> None:
        super().__init__(
            f"assignment configuration changed for experiment {experiment_id}; "
            "cached assignment was preserved"
        )
        self.experiment_id = experiment_id


class AssignmentResolutionFailedError(PlatformError):
    """No cached assignment exists and the resolver failed."""

    def __init__(self, experiment_id: str) -> None:
        super().__init__(f"assignment could not be resolved for {experiment_id}")
        self.experiment_id = experiment_id


class RolloutNotFoundError(PlatformError):
    def __init__(self, rollout_id: str) -> None:
        super().__init__(f"rollout not found: {rollout_id}")
        self.rollout_id = rollout_id


class RolloutApprovalRequiredError(PlatformError):
    def __init__(self, rollout_id: str) -> None:
        super().__init__(f"explicit operator approval is required: {rollout_id}")
        self.rollout_id = rollout_id


class RolloutInvalidTransitionError(PlatformError):
    def __init__(self, current: str, requested: str) -> None:
        super().__init__(f"cannot {requested} a rollout in state {current!r}")
        self.current = current
        self.requested = requested


class RolloutVerificationError(PlatformError):
    """External flag state could not be confirmed; success is not reported."""

    def __init__(self, rollout_id: str) -> None:
        super().__init__(f"flagsmith verification failed for rollout {rollout_id}")
        self.rollout_id = rollout_id


class RolloutConfigurationError(PlatformError):
    """The proposed flag configuration is not valid for the target flag."""

    def __init__(self, detail: str) -> None:
        super().__init__(f"invalid rollout configuration: {detail}")
        self.detail = detail


class RolloutConfigurationChangedError(PlatformError):
    """The live flag configuration changed after a proposal was made."""

    def __init__(self, rollout_id: str) -> None:
        super().__init__(
            f"live flag configuration changed since rollout {rollout_id} was proposed"
        )
        self.rollout_id = rollout_id


class RolloutProviderUnavailableError(PlatformError):
    """No Management API client is configured; nothing was written."""

    def __init__(self, rollout_id: str) -> None:
        super().__init__(f"flagsmith management api is unavailable for rollout {rollout_id}")
        self.rollout_id = rollout_id


class RolloutProviderRejectedError(PlatformError):
    """The provider rejected the write; success must never be reported."""

    def __init__(self, rollout_id: str) -> None:
        super().__init__(f"flagsmith rejected the rollout operation for {rollout_id}")
        self.rollout_id = rollout_id


class RolloutUncertainError(PlatformError):
    """The provider did not confirm the result (for example, a timeout)."""

    def __init__(self, rollout_id: str) -> None:
        super().__init__(
            f"flagsmith did not confirm the rollout operation for {rollout_id}; "
            "state is uncertain"
        )
        self.rollout_id = rollout_id

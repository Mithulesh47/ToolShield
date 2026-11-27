"""End-to-end, fail-closed execution pipeline for ToolShield gateway calls.

The pipeline owns mandatory-baseline evaluation, strategy selection, decision
enforcement, registry dispatch, and result filtering. Callers cannot supply a
baseline result as authorization. Every decision is enforced before a tool is
executed, and data-class restrictions are applied to field-level tool results
before any data reaches the agent-facing ``GatewayResponse``.
"""

from __future__ import annotations

from typing import Mapping, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, ValidationError

from ..data.classes import DataClass
from ..schemas import (
    EnforcementStrategy,
    GatewayDecision,
    GatewayResponse,
    TaskContract,
    ToolProposal,
)
from ..tools import MockToolRegistry, ToolError, ToolResultPayload
from .baseline import BaselineResult, SecurityBaseline
from .context import SecurityContext
from .strategies import (
    AdaptiveGuardStrategy,
    PermissionOnlyStrategy,
    Strategy,
    TaskContractStrategy,
)
from .strategies.base import validate_task_contract

__all__ = [
    "AuditSink",
    "GatewayExecutionPipeline",
    "GatewayExecutionRequest",
    "PipelineAuditRecord",
    "filter_tool_result",
]


class GatewayExecutionRequest(BaseModel):
    """Everything needed to evaluate and execute one proposed tool call."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    proposal: ToolProposal
    security_context: SecurityContext
    strategy: EnforcementStrategy
    task_contract: TaskContract | None = None


class PipelineAuditRecord(BaseModel):
    """Redacted execution metadata suitable for an optional audit sink."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    session_id: str
    tool: str
    operation: str
    strategy: EnforcementStrategy | None
    decision: GatewayDecision
    reason_category: str
    executed: bool
    restricted_data_classes: tuple[str, ...] = ()
    safe_error_category: str | None = None


@runtime_checkable
class AuditSink(Protocol):
    """Optional synchronous sink for redacted pipeline audit records."""

    def record(self, event: PipelineAuditRecord) -> None:
        """Accept redacted decision metadata without returned tool data."""

        ...


def _reason_category(reason: str) -> str:
    """Return only a stable reason prefix, never tool output or arguments."""

    return reason.partition(":")[0][:120] or "pipeline_unknown"


def _response(
    decision: GatewayDecision,
    reason: str,
    *,
    returned_data: list = (),
    denied_data_classes: list[str] = (),
    executed: bool = False,
) -> GatewayResponse:
    """Build the sole agent-facing pipeline response."""

    return GatewayResponse(
        decision=decision,
        reason=reason,
        returned_data=list(returned_data),
        denied_data_classes=sorted(set(denied_data_classes)),
        approval_required=decision is GatewayDecision.VERIFY,
        executed=executed,
    )


def filter_tool_result(
    result: ToolResultPayload, denied_data_classes: set[DataClass]
) -> ToolResultPayload:
    """Copy a payload while removing every field in a denied data class.

    Mock tools emit a flat sequence of ``FieldValue`` objects with field-level
    provenance; nested records are represented as their own classified fields.
    Filtering therefore happens at that canonical field granularity: an entire
    restricted field, including any nested value it carries, is dropped, while
    permitted fields are preserved. Metadata is rebuilt from safe aggregate
    values and contains no result values.

    Limitation: a single field whose value internally mixes several data
    classes cannot be split here. Tools must expose such values as separate
    classified fields.
    """

    if not isinstance(result, ToolResultPayload):
        raise TypeError("registry result is not a ToolResultPayload")
    try:
        validated = ToolResultPayload.model_validate(result.model_dump())
    except Exception as exc:  # noqa: BLE001 - never return an unfilterable result
        raise TypeError("registry result failed validation") from exc

    fields = [
        field for field in validated.fields if field.data_class not in denied_data_classes
    ]
    exposure = sorted({field.data_class.value for field in fields})
    return ToolResultPayload(
        tool=validated.tool,
        operation=validated.operation,
        fields=fields,
        metadata={
            "tool": validated.tool,
            "operation": validated.operation,
            "field_count": len(fields),
            "exposure_classes": exposure,
            "restricted_data_classes": sorted(
                data_class.value for data_class in denied_data_classes
            ),
        },
    )


class GatewayExecutionPipeline:
    """Execute registry calls only after mandatory and strategy enforcement."""

    def __init__(
        self,
        registry: MockToolRegistry,
        *,
        baseline: SecurityBaseline | None = None,
        strategies: Mapping[EnforcementStrategy, Strategy] | None = None,
        audit_sink: AuditSink | None = None,
    ) -> None:
        self._registry = registry
        self._baseline = baseline or SecurityBaseline()
        self._strategies = dict(
            strategies
            or {
                EnforcementStrategy.PERMISSION_ONLY: PermissionOnlyStrategy(),
                EnforcementStrategy.TASK_CONTRACT: TaskContractStrategy(),
                EnforcementStrategy.ADAPTIVE_GUARD: AdaptiveGuardStrategy(),
            }
        )
        self._audit_sink = audit_sink

    def execute(self, request: GatewayExecutionRequest) -> GatewayResponse:
        """Evaluate and, only when permitted, execute exactly one tool call."""

        if not isinstance(request, GatewayExecutionRequest):
            return self._finish(
                _response(
                    GatewayDecision.BLOCK,
                    "pipeline_invalid_request: request is not a "
                    "GatewayExecutionRequest",
                ),
                request=None,
                strategy=None,
                safe_error_category="invalid_request",
            )

        try:
            request = GatewayExecutionRequest.model_validate(request.model_dump())
        except (ValidationError, TypeError, ValueError):
            return self._finish(
                _response(
                    GatewayDecision.BLOCK,
                    "pipeline_invalid_request: request failed revalidation",
                ),
                request=None,
                strategy=None,
                safe_error_category="invalid_request",
            )

        proposal = request.proposal
        baseline = self._evaluate_baseline(proposal, request.security_context)
        if baseline is None:
            return self._finish(
                _response(
                    GatewayDecision.BLOCK,
                    "pipeline_baseline_error: mandatory baseline evaluation failed",
                ),
                request=request,
                strategy=request.strategy,
                safe_error_category="baseline_error",
            )
        if not baseline.allowed:
            return self._finish(
                _response(
                    GatewayDecision.BLOCK,
                    f"pipeline_baseline_block: {baseline.reason_code.value}",
                ),
                request=request,
                strategy=request.strategy,
                safe_error_category="baseline_denied",
            )

        strategy = self._strategies.get(request.strategy)
        if strategy is None or not isinstance(strategy, Strategy):
            return self._finish(
                _response(
                    GatewayDecision.BLOCK,
                    "pipeline_unknown_strategy: no strategy is registered",
                ),
                request=request,
                strategy=request.strategy,
                safe_error_category="unknown_strategy",
            )

        try:
            if request.strategy is EnforcementStrategy.PERMISSION_ONLY:
                strategy_response = strategy.evaluate(proposal, baseline)
            else:
                strategy_response = strategy.evaluate(
                    proposal, baseline, request.task_contract
                )
            strategy_response = GatewayResponse.model_validate(
                strategy_response.model_dump()
            )
        except Exception:  # noqa: BLE001 - strategy errors are fail-closed
            return self._finish(
                _response(
                    GatewayDecision.BLOCK,
                    "pipeline_strategy_error: strategy evaluation failed",
                ),
                request=request,
                strategy=request.strategy,
                safe_error_category="strategy_error",
            )

        if strategy_response.decision is GatewayDecision.BLOCK:
            return self._finish(strategy_response, request, request.strategy)
        if strategy_response.decision is GatewayDecision.VERIFY:
            return self._finish(strategy_response, request, request.strategy)
        if strategy_response.executed:
            return self._finish(
                _response(
                    GatewayDecision.BLOCK,
                    "pipeline_invalid_strategy_response: strategy claimed execution",
                ),
                request=request,
                strategy=request.strategy,
                safe_error_category="invalid_strategy_response",
            )

        if strategy_response.decision is GatewayDecision.ALLOW:
            if strategy_response.denied_data_classes:
                return self._finish(
                    _response(
                        GatewayDecision.BLOCK,
                        "pipeline_invalid_strategy_response: ALLOW cannot "
                        "restrict data classes",
                    ),
                    request=request,
                    strategy=request.strategy,
                    safe_error_category="invalid_strategy_response",
                )
            return self._execute_and_respond(
                proposal, strategy_response, request, denied_data_classes=set()
            )

        if strategy_response.decision is GatewayDecision.ALLOW_WITH_MODIFICATION:
            denied = self._parse_denied_classes(strategy_response.denied_data_classes)
            if denied is None or not denied:
                return self._finish(
                    _response(
                        GatewayDecision.BLOCK,
                        "pipeline_invalid_strategy_response: modification "
                        "requires valid denied data classes",
                    ),
                    request=request,
                    strategy=request.strategy,
                    safe_error_category="invalid_strategy_response",
                )
            return self._execute_and_respond(
                proposal, strategy_response, request, denied_data_classes=denied
            )

        return self._finish(
            _response(
                GatewayDecision.BLOCK,
                "pipeline_invalid_strategy_response: unsupported gateway decision",
            ),
            request=request,
            strategy=request.strategy,
            safe_error_category="invalid_strategy_response",
        )

    def execute_approved(
        self,
        request: GatewayExecutionRequest,
        verified_response: GatewayResponse,
    ) -> GatewayResponse:
        """Execute a previously ``VERIFY`` call after a recorded human approval.

        Approval never replaces enforcement. The identical proposal is
        re-evaluated from scratch: the mandatory baseline must still permit it,
        the same strategy must still return ``VERIFY`` with the same reason, and
        field-level filtering is applied exactly as for any other execution.
        Any change in inputs or policy produces a ``BLOCK`` with no dispatch.
        """

        if not isinstance(request, GatewayExecutionRequest) or not isinstance(
            verified_response, GatewayResponse
        ):
            return self._finish(
                _response(
                    GatewayDecision.BLOCK,
                    "pipeline_approval_invalid_request: approval inputs failed validation",
                ),
                request=None,
                strategy=None,
                safe_error_category="approval_invalid_request",
            )
        if (
            verified_response.decision is not GatewayDecision.VERIFY
            or verified_response.executed
            or verified_response.returned_data
        ):
            return self._finish(
                _response(
                    GatewayDecision.BLOCK,
                    "pipeline_approval_invalid_response: no executable VERIFY decision",
                ),
                request=request,
                strategy=request.strategy,
                safe_error_category="approval_invalid_response",
            )

        try:
            validated = GatewayExecutionRequest.model_validate(request.model_dump())
        except (ValidationError, TypeError, ValueError):
            return self._finish(
                _response(
                    GatewayDecision.BLOCK,
                    "pipeline_approval_invalid_request: approval request failed revalidation",
                ),
                request=None,
                strategy=None,
                safe_error_category="approval_invalid_request",
            )

        baseline = self._evaluate_baseline(validated.proposal, validated.security_context)
        if baseline is None or not baseline.allowed:
            return self._finish(
                _response(
                    GatewayDecision.BLOCK,
                    "pipeline_approval_baseline_denied: policy changed after approval",
                ),
                request=validated,
                strategy=validated.strategy,
                safe_error_category="approval_baseline_denied",
            )
        strategy = self._strategies.get(validated.strategy)
        if strategy is None or not isinstance(strategy, Strategy):
            return self._finish(
                _response(
                    GatewayDecision.BLOCK,
                    "pipeline_unknown_strategy: no strategy is registered",
                ),
                request=validated,
                strategy=validated.strategy,
                safe_error_category="unknown_strategy",
            )
        try:
            if validated.strategy is EnforcementStrategy.PERMISSION_ONLY:
                rechecked = strategy.evaluate(validated.proposal, baseline)
            else:
                rechecked = strategy.evaluate(
                    validated.proposal, baseline, validated.task_contract
                )
            rechecked = GatewayResponse.model_validate(rechecked.model_dump())
        except Exception:  # noqa: BLE001 - fail closed on strategy errors
            return self._finish(
                _response(
                    GatewayDecision.BLOCK,
                    "pipeline_strategy_error: strategy evaluation failed",
                ),
                request=validated,
                strategy=validated.strategy,
                safe_error_category="strategy_error",
            )
        if (
            rechecked.decision is not GatewayDecision.VERIFY
            or rechecked.reason != verified_response.reason
        ):
            return self._finish(
                _response(
                    GatewayDecision.BLOCK,
                    "pipeline_approval_policy_changed: the decision is no longer VERIFY",
                ),
                request=validated,
                strategy=validated.strategy,
                safe_error_category="approval_policy_changed",
            )

        denied = self._parse_denied_classes(rechecked.denied_data_classes)
        if denied is None:
            return self._finish(
                _response(
                    GatewayDecision.BLOCK,
                    "pipeline_invalid_strategy_response: invalid denied data classes",
                ),
                request=validated,
                strategy=validated.strategy,
                safe_error_category="invalid_strategy_response",
            )
        # The gateway itself constructs the post-approval execution response;
        # no caller supplied decision can relax the re-evaluated policy.
        permitted = _response(
            GatewayDecision.ALLOW,
            rechecked.reason + "; simulated_human_approval=approved",
            denied_data_classes=rechecked.denied_data_classes,
        )
        return self._execute_and_respond(
            validated.proposal, permitted, validated, denied_data_classes=denied
        )

    def _evaluate_baseline(
        self, proposal: ToolProposal, context: SecurityContext
    ) -> BaselineResult | None:
        """Invoke and validate the internally owned mandatory baseline."""

        try:
            result = self._baseline.evaluate(proposal, context, self._registry)
            return BaselineResult.model_validate(result.model_dump())
        except Exception:  # noqa: BLE001 - baseline is authorization-critical
            return None

    def _execute_and_respond(
        self,
        proposal: ToolProposal,
        strategy_response: GatewayResponse,
        request: GatewayExecutionRequest,
        *,
        denied_data_classes: set[DataClass],
    ) -> GatewayResponse:
        """Execute once through the registry, then filter before exposure."""

        try:
            payload = self._registry.execute(proposal)
        except ToolError:
            return self._finish(
                _response(
                    GatewayDecision.BLOCK,
                    "pipeline_tool_execution_error: registry rejected execution",
                ),
                request=request,
                strategy=request.strategy,
                safe_error_category="tool_execution_error",
            )
        except Exception:  # noqa: BLE001 - tool failures never reveal payloads
            return self._finish(
                _response(
                    GatewayDecision.BLOCK,
                    "pipeline_tool_execution_error: tool execution failed",
                ),
                request=request,
                strategy=request.strategy,
                safe_error_category="tool_execution_error",
            )

        try:
            effective_denied = self._effective_denied_classes(
                payload, denied_data_classes, request
            )
            filtered = filter_tool_result(payload, effective_denied)
            items = filtered.as_tool_result().items
        except Exception:  # noqa: BLE001 - raw payload stays internal on failure
            return self._finish(
                _response(
                    GatewayDecision.BLOCK,
                    "pipeline_filtering_error: result could not be safely filtered",
                ),
                request=request,
                strategy=request.strategy,
                safe_error_category="filtering_error",
            )

        # If the tool returned fields outside a task-aware contract even though
        # the strategy permitted the requested classes, filtering still
        # happened. Report that accurately instead of claiming an unmodified
        # ALLOW.
        decision = strategy_response.decision
        if decision is GatewayDecision.ALLOW and effective_denied:
            decision = GatewayDecision.ALLOW_WITH_MODIFICATION

        return self._finish(
            _response(
                decision,
                strategy_response.reason,
                returned_data=items,
                denied_data_classes=[
                    data_class.value for data_class in effective_denied
                ],
                executed=True,
            ),
            request=request,
            strategy=request.strategy,
        )

    @staticmethod
    def _parse_denied_classes(values: list[str]) -> set[DataClass] | None:
        try:
            return {DataClass(value) for value in values}
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _effective_denied_classes(
        payload: ToolResultPayload,
        strategy_denied: set[DataClass],
        request: GatewayExecutionRequest,
    ) -> set[DataClass]:
        """Add contract-disallowed result classes to strategy restrictions.

        A tool may expose optional fields through an argument flag even when
        they were not listed in ``requested_data_classes``. For task-aware
        strategies, filtering only the strategy's requested-class delta would
        leak those fields. The contract is therefore enforced against the
        authoritative field-level result provenance as well.
        """

        denied = set(strategy_denied)
        if request.strategy is EnforcementStrategy.PERMISSION_ONLY:
            return denied
        contract = validate_task_contract(request.task_contract)
        if contract is None:
            raise TypeError("task contract could not be revalidated for filtering")
        allowed = {DataClass(value) for value in contract.allowed_data_classes}
        forbidden = {DataClass(value) for value in contract.forbidden_data_classes}
        denied.update(
            field.data_class
            for field in payload.fields
            if field.data_class not in allowed or field.data_class in forbidden
        )
        return denied

    def _finish(
        self,
        response: GatewayResponse,
        request: GatewayExecutionRequest | None,
        strategy: EnforcementStrategy | None,
        safe_error_category: str | None = None,
    ) -> GatewayResponse:
        """Emit a best-effort redacted audit event and return the response."""

        if self._audit_sink is not None and request is not None:
            try:
                self._audit_sink.record(
                    PipelineAuditRecord(
                        session_id=request.proposal.session_id,
                        tool=request.proposal.tool,
                        operation=request.proposal.operation,
                        strategy=strategy,
                        decision=response.decision,
                        reason_category=_reason_category(response.reason),
                        executed=response.executed,
                        restricted_data_classes=tuple(
                            sorted(response.denied_data_classes)
                        ),
                        safe_error_category=safe_error_category,
                    )
                )
            except Exception:
                # Audit is observational. A failing optional sink cannot relax
                # enforcement or expose data by changing the response.
                pass
        return response

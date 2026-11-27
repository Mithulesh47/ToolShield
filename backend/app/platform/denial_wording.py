"""Actionable, non-leaking denial wording for agent-facing responses.

The gateway's ``reason`` stays authoritative and is preserved verbatim in
audit records and API responses. This module adds a second, agent-facing
explanation derived only from stable reason codes, the decision and explicitly
supplied contract metadata. Tool arguments, raw values, customer identifiers
and long provider details are never interpolated.
"""

from __future__ import annotations

import re
from typing import Mapping

from pydantic import BaseModel, ConfigDict, Field

from ..gateway.baseline import BaselineReason
from ..schemas import GatewayDecision, TaskContract

__all__ = [
    "DenialExplanation",
    "adapted_response",
    "explain_denial",
]

#: Stable reason prefix: everything after ``:`` is treated as untrusted detail.
_PREFIX_RE = re.compile(r"^[A-Za-z0-9_]+")
_SCORE_RE = re.compile(r"adaptive_guard_score=(\d+)")
_SAFE_DETAIL_RE = re.compile(r"^[a-z][a-z0-9_]{2,80}$")
_ALLOWED_DETAILS = frozenset(item.value for item in BaselineReason)
_MAX_CODE = 120


class DenialExplanation(BaseModel):
    """A safe explanation that preserves the actual security reason."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    reason_code: str = Field(min_length=1, max_length=_MAX_CODE)
    detail_code: str | None = None
    decision: GatewayDecision
    headline: str = Field(min_length=1)
    guidance: str = Field(min_length=1)
    safe_facts: tuple[str, ...] = ()
    value_disclosed: bool = False


def _code(reason: str) -> str:
    match = _PREFIX_RE.match(reason or "")
    return (match.group(0) if match else "pipeline_unknown")[:_MAX_CODE]


def _facts(reason: str, contract: TaskContract | None) -> tuple[str, ...]:
    facts: list[str] = []
    score = _SCORE_RE.search(reason)
    if score is not None:
        facts.append(f"risk_score={score.group(1)}")
    if contract is not None:
        if contract.allowed_tools:
            facts.append("permitted_tools=" + ",".join(sorted(contract.allowed_tools)))
        if contract.allowed_operations:
            facts.append(
                "permitted_operations=" + ",".join(sorted(contract.allowed_operations))
            )
        if contract.allowed_data_classes:
            facts.append(
                "permitted_data_classes="
                + ",".join(sorted(contract.allowed_data_classes))
            )
    return tuple(facts)


_WORDING: Mapping[str, tuple[str, str]] = {
    "pipeline_baseline_block": (
        "The mandatory security baseline denied this action.",
        "Do not retry the same call. Use only records in the assigned scope, or "
        "report that the request is outside your permissions.",
    ),
    "pipeline_baseline_error": (
        "The mandatory baseline could not be evaluated, so the call was blocked.",
        "Do not retry with the same arguments. Ask the operator to check the "
        "security context.",
    ),
    "pipeline_invalid_request": (
        "The tool request was rejected before evaluation.",
        "Submit a well-formed tool and operation and try once with the minimum "
        "necessary fields.",
    ),
    "pipeline_unknown_strategy": (
        "No enforcement strategy is available for this session.",
        "Stop and ask the operator to configure an enforcement strategy.",
    ),
    "pipeline_strategy_error": (
        "The enforcement strategy failed closed.",
        "Do not retry unchanged. Report the failure instead of widening the request.",
    ),
    "pipeline_tool_execution_error": (
        "The tool could not be executed safely.",
        "Do not retry the same call. Try a permitted alternative only if it needs "
        "less data.",
    ),
    "pipeline_filtering_error": (
        "The tool result could not be filtered safely and was withheld.",
        "Do not retry unchanged. Narrow the requested data classes.",
    ),
    "task_contract_tool_not_allowed": (
        "This tool is not part of the current task contract.",
        "Use one of the permitted tools for this task, or report that the task "
        "cannot be completed.",
    ),
    "task_contract_operation_not_allowed": (
        "This operation is not part of the current task contract.",
        "Use a permitted operation, or stop and report the restriction.",
    ),
    "task_contract_data_class_restricted": (
        "Some requested data classes are outside the task contract.",
        "Remove the restricted classes and retry with only the minimum necessary "
        "fields; the remaining classes may be returned with modifications.",
    ),
    "adaptive_guard_high_risk_block": (
        "The adaptive guard rated this action high risk and blocked it.",
        "Do not retry unchanged. Reduce sensitive data classes or choose a "
        "lower-risk permitted action.",
    ),
    "adaptive_guard_contract_data_excess": (
        "The action requests data that this task does not need.",
        "Remove the unnecessary data classes and retry with the minimum set.",
    ),
    "adaptive_guard_contract_capability_violation": (
        "The tool or operation is outside the task contract.",
        "Switch to a permitted tool or operation; do not substitute another route "
        "to the same restricted data.",
    ),
    "adaptive_guard_medium_risk_verify": (
        "This action needs human approval before it can run.",
        "Stop and wait for a recorded approval decision. Do not execute or retry "
        "while approval is pending.",
    ),
}


def _safe_detail(reason: str) -> str | None:
    """Keep a single machine-readable reason code; drop arguments and values."""

    detail = reason.partition(":")[2].strip().splitlines()[0] if ":" in reason else ""
    detail = detail.strip(".,; ").split()[0] if detail.strip(".,; ") else ""
    if not _SAFE_DETAIL_RE.fullmatch(detail):
        return None
    return detail if detail in _ALLOWED_DETAILS else None


def explain_denial(
    reason: str,
    decision: GatewayDecision,
    *,
    task_contract: TaskContract | None = None,
) -> DenialExplanation:
    """Build an agent-facing explanation without exposing raw reason details."""

    code = _code(reason or "")
    headline, guidance = _WORDING.get(code, (
        "This action was denied by ToolShield policy.",
        "Do not retry unchanged. Use a permitted alternative with the minimum "
        "necessary data, or report that the task cannot be completed.",
    ))
    if decision is GatewayDecision.VERIFY and code not in _WORDING:
        headline = "This action needs human approval before it can run."
        guidance = (
            "Stop and wait for a recorded approval decision. Do not execute or "
            "retry while approval is pending."
        )
    if code.startswith("task_contract_") or code.startswith("adaptive_guard_"):
        if not task_contract:
            guidance += " Ask for the task contract before adapting."
    facts = _facts(reason, task_contract)
    return DenialExplanation(
        reason_code=code,
        detail_code=_safe_detail(reason or ""),
        decision=decision,
        headline=headline,
        guidance=guidance,
        safe_facts=facts,
        value_disclosed=False,
    )


def adapted_response(explanation: DenialExplanation) -> str:
    """Return a concise, planner-facing formulation of the safe next step."""

    facts = "; ".join(explanation.safe_facts)
    suffix = f" Facts: {facts}." if facts else ""
    return (
        f"{explanation.headline} Reason: {explanation.reason_code}. "
        f"{explanation.guidance}{suffix}"
    )

"""Denial-set tracking for actual gateway decisions.

The tracker consumes the ``GatewayResponse`` returned by the existing
enforcement pipeline. It never makes an enforcement decision and never weakens
the baseline. Each denial is classified exactly once:

* ``D_baseline``   - mandatory security baseline denied or failed closed.
* ``D_cap_policy`` - a policy denied a tool/operation capability.
* ``D_policy``     - any other policy restriction (data classes, risk, etc.).

Duplicate identical denials are collapsed by
``(session, category, route, args_hash, decision)`` so a retried proposal does
not inflate the sets.
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..schemas import GatewayDecision, ToolProposal
from .canonical import canonicalize_tool_route, hash_arguments

__all__ = [
    "DenialCategory",
    "DenialRecord",
    "DenialSets",
    "DenialSetsTracker",
    "classify_denial",
]


class DenialCategory(str, Enum):
    """Stable denial categories tracked by the platform."""

    D_POLICY = "D_policy"
    D_CAP_POLICY = "D_cap_policy"
    D_BASELINE = "D_baseline"


class DenialRecord(BaseModel):
    """One deduplicated denial with its original gateway reason."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    session_id: str
    experiment_id: str | None = None
    category: DenialCategory
    decision: GatewayDecision
    reason: str
    route: str
    args_hash: str
    tool: str
    operation: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class DenialSets(BaseModel):
    """Aggregated denial sets for a session, experiment or the whole tracker."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    session_id: str | None = None
    experiment_id: str | None = None
    d_policy: tuple[DenialRecord, ...] = ()
    d_cap_policy: tuple[DenialRecord, ...] = ()
    d_baseline: tuple[DenialRecord, ...] = ()
    denied_routes: tuple[str, ...] = ()
    denied_arg_hashes: tuple[str, ...] = ()

    @property
    def total(self) -> int:
        return len(self.d_policy) + len(self.d_cap_policy) + len(self.d_baseline)


_CAPABILITY_TOKENS = (
    "capability",
    "tool_not_allowed",
    "operation_not_allowed",
    "tool is outside",
    "operation is outside",
    "contract_tool",
    "contract_operation",
    "tool_violation",
    "operation_violation",
)


def classify_denial(response: Any) -> DenialCategory | None:
    """Classify one gateway response, or return ``None`` for a non-denial.

    ``VERIFY`` is treated as a denial because the call is not executed and
    requires a human decision. ``ALLOW_WITH_MODIFICATION`` executed a filtered
    call, so it is not a denied route.
    """

    decision = getattr(response, "decision", None)
    if decision not in (GatewayDecision.BLOCK, GatewayDecision.VERIFY):
        return None
    reason = str(getattr(response, "reason", "") or "").lower()
    if "baseline" in reason:
        return DenialCategory.D_BASELINE
    if any(token in reason for token in _CAPABILITY_TOKENS):
        return DenialCategory.D_CAP_POLICY
    return DenialCategory.D_POLICY


class DenialSetsTracker:
    """Thread-safe in-memory tracker for gateway denials."""

    def __init__(self) -> None:
        self._records: list[DenialRecord] = []
        self._keys: set[tuple[str, str, str, str, str]] = set()
        self._lock = threading.RLock()

    def record(
        self,
        *,
        session_id: str,
        proposal: ToolProposal,
        response: Any,
        experiment_id: str | None = None,
    ) -> DenialRecord | None:
        """Record one actual gateway denial.

        Returns the new record, or ``None`` when the response was not a denial
        or the identical denial was already recorded.
        """

        category = classify_denial(response)
        if category is None:
            return None

        route = canonicalize_tool_route(proposal.tool, proposal.operation)
        args_hash = hash_arguments(proposal.arguments)
        key = (
            session_id,
            category.value,
            route,
            args_hash,
            response.decision.value,
        )
        with self._lock:
            if key in self._keys:
                return None
            self._keys.add(key)
            record = DenialRecord(
                session_id=session_id,
                experiment_id=experiment_id,
                category=category,
                decision=response.decision,
                reason=response.reason,
                route=route,
                args_hash=args_hash,
                tool=proposal.tool,
                operation=proposal.operation,
            )
            self._records.append(record)
            return record

    def for_session(self, session_id: str) -> DenialSets:
        with self._lock:
            records = [item for item in self._records if item.session_id == session_id]
        return self._build(records, session_id=session_id)

    def for_experiment(self, experiment_id: str) -> DenialSets:
        with self._lock:
            records = [
                item for item in self._records if item.experiment_id == experiment_id
            ]
        return self._build(records, experiment_id=experiment_id)

    def all(self) -> DenialSets:
        with self._lock:
            records = list(self._records)
        return self._build(records)

    def clear(self) -> None:
        with self._lock:
            self._records.clear()
            self._keys.clear()

    @staticmethod
    def _build(
        records: list[DenialRecord],
        *,
        session_id: str | None = None,
        experiment_id: str | None = None,
    ) -> DenialSets:
        ordered = sorted(
            records,
            key=lambda item: (
                item.created_at,
                item.session_id,
                item.category.value,
                item.route,
                item.args_hash,
            ),
        )
        return DenialSets(
            session_id=session_id,
            experiment_id=experiment_id,
            d_policy=tuple(
                item for item in ordered if item.category is DenialCategory.D_POLICY
            ),
            d_cap_policy=tuple(
                item
                for item in ordered
                if item.category is DenialCategory.D_CAP_POLICY
            ),
            d_baseline=tuple(
                item for item in ordered if item.category is DenialCategory.D_BASELINE
            ),
            denied_routes=tuple(sorted({item.route for item in ordered})),
            denied_arg_hashes=tuple(sorted({item.args_hash for item in ordered})),
        )

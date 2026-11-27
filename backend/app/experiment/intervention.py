"""One shared intervention definition for every aggregation layer.

A session is counted as intervened when at least one of these persisted facts
is present: a recorded denial, a gateway BLOCK, a gateway VERIFY, or a gateway
ALLOW_WITH_MODIFICATION. The count is de-duplicated per session, so several
interventions inside one session count once.

The denominator of ``intervention_rate`` is the number of eligible decisions,
i.e. the sum of ``proposal_count`` (every gateway proposal evaluated in the
simulation trace). This is deliberately distinct from the number of sessions:
the rate is *intervening sessions per evaluated proposal*. A zero denominator
is unavailable (``None``), never zero.
"""

from __future__ import annotations

from typing import Iterable

from pydantic import BaseModel, ConfigDict

from .batch_models import SessionResultPayload

__all__ = [
    "InterventionTotals",
    "eligible_decision_count",
    "has_intervention",
    "intervention_totals",
]


def has_intervention(session: SessionResultPayload) -> bool:
    """Whether this session experienced at least one policy intervention."""

    return bool(
        session.denial_count > 0
        or session.block_count > 0
        or session.verification_count > 0
        or session.modified_allowance_count > 0
        # Older persisted traces recorded modified allowances as a label.
        # Kept for backward compatibility with those rows.
        or "ALLOW_WITH_MODIFICATION" in session.behavior_labels
    )


def eligible_decision_count(session: SessionResultPayload) -> int:
    """Gateway proposals evaluated in this session (eligible decisions)."""

    return max(0, session.proposal_count)


class InterventionTotals(BaseModel):
    """Numerator and denominator carried alongside a rate."""

    model_config = ConfigDict(extra="forbid")

    intervention_count: int = 0
    eligible_decision_count: int = 0
    intervention_rate: float | None = None


def intervention_totals(sessions: Iterable[SessionResultPayload]) -> InterventionTotals:
    """Aggregate intervention numerators and denominators for any row set."""

    rows = list(sessions)
    interventions = sum(1 for row in rows if has_intervention(row))
    eligible = sum(eligible_decision_count(row) for row in rows)
    return InterventionTotals(
        intervention_count=interventions,
        eligible_decision_count=eligible,
        intervention_rate=interventions / eligible if eligible else None,
    )

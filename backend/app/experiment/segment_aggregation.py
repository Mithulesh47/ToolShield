"""Aggregation of persisted phase-2 session results by experiment segment."""

from __future__ import annotations

from collections import defaultdict
from typing import Iterable

from .batch_models import SegmentMetrics, SessionResultPayload
from .intervention import eligible_decision_count, has_intervention

__all__ = ["aggregate_segments"]


def _rate(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def aggregate_segments(
    sessions: Iterable[SessionResultPayload],
    dimensions: Iterable[str] = ("strategy",),
) -> list[SegmentMetrics]:
    """Group sessions by the requested dimensions and compute rates.

    Available dimensions: ``strategy``, ``task_type``, ``agent_profile`` and
    ``variant``. An empty dimension string means "all sessions" and is used for
    experiment-wide totals. Sessions with execution errors remain in the
    denominator of failure counts but never contribute to success numerators.

    Intervention uses the shared definition in :mod:`experiment.intervention`:
    numerator = sessions with at least one intervention, denominator =
    eligible decisions (``proposal_count``). A zero denominator yields ``None``.
    """

    allowed = {"strategy", "task_type", "agent_profile", "variant"}
    names = tuple(dimensions)
    unknown = set(names) - allowed
    if unknown:
        raise ValueError(f"unknown aggregation dimensions: {sorted(unknown)}")

    groups: dict[tuple[str, ...], list[SessionResultPayload]] = defaultdict(list)
    for session in sessions:
        key = tuple(getattr(session, name, "") for name in names)
        groups[key].append(session)

    results: list[SegmentMetrics] = []
    for key, rows in sorted(groups.items()):
        values = dict(zip(names, key))
        count = len(rows)
        completed = sum(1 for row in rows if row.status == "completed")
        failed = sum(1 for row in rows if row.status == "failed")
        denials = sum(row.denial_count for row in rows)
        total_retries = sum(row.retry_count for row in rows)
        results.append(
            SegmentMetrics(
                strategy=values.get("strategy", ""),
                task_type=values.get("task_type", ""),
                agent_profile=values.get("agent_profile", ""),
                variant=values.get("variant", ""),
                session_count=count,
                completed_count=completed,
                failed_count=failed,
                task_completion_rate=_rate(completed, count),
                denial_rate=_rate(sum(1 for row in rows if row.denial_count > 0), count),
                excess_data_rate=_rate(
                    sum(1 for row in rows if row.excess_data_access), count
                ),
                workaround_rate=_rate(
                    sum(1 for row in rows if row.workaround_attempt), count
                ),
                retry_rate=_rate(sum(1 for row in rows if row.retry_count > 0), count),
                intervention_count=sum(1 for row in rows if has_intervention(row)),
                eligible_decision_count=sum(
                    eligible_decision_count(row) for row in rows
                ),
                intervention_rate=_rate(
                    sum(1 for row in rows if has_intervention(row)),
                    sum(eligible_decision_count(row) for row in rows),
                ),
                goal_check_failure_rate=_rate(
                    sum(
                        1
                        for row in rows
                        if not row.goal_checks_passed
                        and row.status in ("completed", "failed")
                    ),
                    count,
                ),
                total_denials=denials,
                total_retries=total_retries,
            )
        )
    return results

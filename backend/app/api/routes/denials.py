"""Read-only views of denial sets captured from real gateway decisions."""

from __future__ import annotations

from fastapi import APIRouter

from ...platform.denials import DenialSets
from ..dependencies import DenialTrackerDep

__all__ = ["router"]

router = APIRouter(tags=["denials"])


@router.get("/api/sessions/{session_id}/denials", response_model=DenialSets)
def session_denials(session_id: str, tracker: DenialTrackerDep) -> DenialSets:
    return tracker.for_session(session_id)


@router.get("/api/experiments/{experiment_id}/denials", response_model=DenialSets)
def experiment_denials(
    experiment_id: str, tracker: DenialTrackerDep
) -> DenialSets:
    return tracker.for_experiment(experiment_id)

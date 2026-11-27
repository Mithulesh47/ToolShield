"""Optional Experiment Setup Agent endpoints.

Recommendations are stored with their version but are never executed here.
Accepting a recommendation only records operator approval; creating or running
an experiment remains an explicit, separate action.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request, status

from ...agent.setup_agent import ExperimentSetupAgent, SetupRecommendationError
from ...llm.factory import provider_from_environment
from ...llm.models import LLMConfig
from ...platform.models import SetupRecommendation
from ...platform.repositories import ExperimentRepository
from ..dependencies import DbSession
from ..schemas import (
    SetupAcceptRequest,
    SetupRecommendRequest,
    SetupRecommendationRead,
)

__all__ = ["router"]

router = APIRouter(prefix="/api/setup", tags=["setup-agent"])


def _agent(request: Request) -> ExperimentSetupAgent:
    state = request.app.state
    if state.setup_agent is None:
        state.setup_agent = ExperimentSetupAgent(
            provider_from_environment(), config=LLMConfig()
        )
    return state.setup_agent


@router.post(
    "/recommend",
    status_code=status.HTTP_201_CREATED,
    response_model=SetupRecommendationRead,
)
def recommend(
    payload: SetupRecommendRequest, db: DbSession, request: Request
) -> SetupRecommendationRead:
    if payload.experiment_id:
        if ExperimentRepository(db).get(payload.experiment_id) is None:
            raise HTTPException(status_code=404, detail="experiment not found")
    try:
        recommendation = _agent(request).recommend(payload.objective)
    except SetupRecommendationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail=f"setup agent unavailable ({type(exc).__name__})"
        ) from None
    record = SetupRecommendation(
        experiment_id=payload.experiment_id,
        objective=payload.objective,
        recommendation_json=ExperimentSetupAgent.store_payload(recommendation),
        version=recommendation.version,
        provider_json=json.dumps(
            {"provider": recommendation.provider}, sort_keys=True
        ),
        prompt_fingerprint=recommendation.prompt_fingerprint,
        approved=False,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return SetupRecommendationRead.model_validate(record)


@router.get(
    "/recommendations/{recommendation_id}",
    response_model=SetupRecommendationRead,
)
def get_recommendation(
    recommendation_id: str, db: DbSession
) -> SetupRecommendationRead:
    record = db.get(SetupRecommendation, recommendation_id)
    if record is None:
        raise HTTPException(status_code=404, detail="recommendation not found")
    return SetupRecommendationRead.model_validate(record)


@router.post(
    "/recommendations/{recommendation_id}/accept",
    response_model=SetupRecommendationRead,
)
def accept_recommendation(
    recommendation_id: str, payload: SetupAcceptRequest, db: DbSession
) -> SetupRecommendationRead:
    record = db.get(SetupRecommendation, recommendation_id)
    if record is None:
        raise HTTPException(status_code=404, detail="recommendation not found")
    if not payload.approved:
        raise HTTPException(
            status_code=403, detail="explicit operator approval is required"
        )
    record.approved = True
    record.approved_by = payload.actor
    db.add(record)
    db.commit()
    db.refresh(record)
    return SetupRecommendationRead.model_validate(record)

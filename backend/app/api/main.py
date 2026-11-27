"""FastAPI entry point for the ToolShield platform API.

The application is created by a factory so tests can inject an in-memory
database, a real gateway pipeline built from test fixtures and a fresh denial
tracker. The module-level ``app`` is the production entry point:

    uvicorn backend.app.api.main:app
"""

from __future__ import annotations

import os
import threading
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.engine import Engine
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..gateway import GatewayExecutionPipeline, SecurityContext
from ..integrations.flagsmith.errors import AssignmentConfigurationError
from ..platform.database import create_platform_engine, init_database
from ..platform.denials import DenialSetsTracker
from ..platform.errors import (
    ApprovalAlreadyRecordedError,
    ApprovalInvalidStateError,
    ApprovalNotFoundError,
    ApprovalProposalMismatchError,
    AssignmentConfigurationChangedError,
    AssignmentResolutionFailedError,
    DuplicateExperimentError,
    DuplicateIdempotencyKeyError,
    EventPayloadError,
    EventSourceMismatchError,
    ExperimentNotFoundError,
    PlatformError,
    RolloutApprovalRequiredError,
    RolloutConfigurationChangedError,
    RolloutConfigurationError,
    RolloutInvalidTransitionError,
    RolloutNotFoundError,
    RolloutProviderRejectedError,
    RolloutProviderUnavailableError,
    RolloutUncertainError,
    RolloutVerificationError,
    ShadowEvaluationInputError,
    ShadowEvaluationNotFoundError,
    ShadowEvaluationServiceError,
    SessionNotFoundError,
    TaskContractRequiredError,
    ToolCallNotFoundError,
)
from .routes import (
    approvals,
    assignments,
    demos,
    dashboard,
    denials,
    events,
    experiment_runs,
    experiments,
    health,
    results,
    redteam,
    rollout_proposals,
    rollouts,
    sessions,
    task_contracts,
    setup,
    shadow_evaluations,
    tool_calls,
)

__all__ = ["app", "create_app"]

_ERROR_RESPONSES: tuple[tuple[type[PlatformError], int, str], ...] = (
    (ApprovalNotFoundError, 404, "approval_not_found"),
    (ApprovalAlreadyRecordedError, 409, "approval_already_recorded"),
    (ApprovalInvalidStateError, 409, "approval_invalid_state"),
    (ApprovalProposalMismatchError, 409, "approval_proposal_mismatch"),
    (ExperimentNotFoundError, 404, "experiment_not_found"),
    (SessionNotFoundError, 404, "session_not_found"),
    (ToolCallNotFoundError, 404, "tool_call_not_found"),
    (DuplicateExperimentError, 409, "experiment_exists"),
    (DuplicateIdempotencyKeyError, 409, "idempotency_key_conflict"),
    (EventSourceMismatchError, 409, "event_source_mismatch"),
    (TaskContractRequiredError, 422, "task_contract_required"),
    (ShadowEvaluationInputError, 422, "shadow_evaluation_input_invalid"),
    (ShadowEvaluationNotFoundError, 404, "shadow_evaluation_not_found"),
    (ShadowEvaluationServiceError, 500, "shadow_evaluation_failed"),
    (EventPayloadError, 422, "event_payload_invalid"),
    (AssignmentConfigurationChangedError, 409, "assignment_configuration_changed"),
    (AssignmentConfigurationError, 502, "assignment_configuration_error"),
    (AssignmentResolutionFailedError, 502, "assignment_resolution_failed"),
    (RolloutNotFoundError, 404, "rollout_not_found"),
    (RolloutApprovalRequiredError, 403, "operator_approval_required"),
    (RolloutConfigurationError, 422, "rollout_configuration_invalid"),
    (RolloutConfigurationChangedError, 409, "rollout_configuration_changed"),
    (RolloutInvalidTransitionError, 409, "rollout_invalid_transition"),
    (RolloutProviderUnavailableError, 502, "flagsmith_unavailable"),
    (RolloutProviderRejectedError, 502, "flagsmith_write_rejected"),
    (RolloutUncertainError, 502, "flagsmith_result_uncertain"),
    (RolloutVerificationError, 502, "flagsmith_verification_failed"),
)


def _error_payload(detail: str, code: str, errors: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"detail": detail, "code": code}
    if errors is not None:
        payload["errors"] = errors
    return payload


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Create platform tables on startup and release owned resources on shutdown."""

    init_database(app.state.engine)
    app.state.database_initialized = True
    try:
        yield
    finally:
        if app.state.owns_engine:
            app.state.engine.dispose()
        app.state.database_initialized = False


def create_app(
    *,
    engine: Engine | None = None,
    pipeline: GatewayExecutionPipeline | None = None,
    security_context: SecurityContext | None = None,
    denial_tracker: DenialSetsTracker | None = None,
    db_path: str | Path | None = None,
) -> FastAPI:
    """Build a configured platform application.

    Injecting ``engine`` keeps tests isolated. Injecting ``pipeline`` and
    ``security_context`` is supported for alternative deployments, but the
    default remains the existing enforcement gateway with its synthetic
    development principal — never a bypass.
    """

    owns_engine = engine is None
    if engine is None:
        engine = create_platform_engine(db_path)

    app = FastAPI(
        title="ToolShield Platform API",
        version="1.0.0",
        description="Session, tool-call and event foundation for ToolShield.",
        lifespan=lifespan,
    )
    app.state.engine = engine
    app.state.owns_engine = owns_engine
    app.state.database_initialized = False
    app.state.database_lock = threading.Lock()
    app.state.pipeline = pipeline
    app.state.security_context = security_context
    app.state.denial_tracker = denial_tracker or DenialSetsTracker()
    app.state.batch_runner = None
    app.state.results_reader = None
    app.state.provider_results_reader = None
    app.state.assignment_resolver = None
    app.state.assignment_cache = None
    app.state.outbox_dispatcher = None
    app.state.flagsmith_admin = None
    app.state.flagsmith_admin_configured = None
    app.state.setup_agent = None
    app.state.shadow_evaluation_service = None

    # The React dashboard (Vite) runs on a separate origin during development.
    # Restrict the allowed origins explicitly; no credentials or cookies are
    # accepted, so this cannot expose server-side secrets to the browser.
    origins = os.environ.get(
        "TOOLSHIELD_CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:4200,http://127.0.0.1:4200",
    )
    allowed = [item.strip() for item in origins.split(",") if item.strip()]
    if allowed:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=allowed,
            allow_methods=["GET", "POST", "PATCH"],
            allow_headers=["Content-Type"],
            allow_credentials=False,
        )

    @app.exception_handler(PlatformError)
    async def platform_error_handler(request: Request, exc: PlatformError) -> JSONResponse:  # noqa: ARG001
        status, code = 400, "platform_error"
        for error_type, error_status, error_code in _ERROR_RESPONSES:
            if isinstance(exc, error_type):
                status, code = error_status, error_code
                break
        return JSONResponse(
            status_code=status, content=_error_payload(str(exc), code)
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(
        request: Request, exc: StarletteHTTPException  # noqa: ARG001
    ) -> JSONResponse:
        code = "not_found" if exc.status_code == 404 else "http_error"
        if isinstance(exc.detail, dict):
            payload = dict(exc.detail)
            code = str(payload.pop("code", code))
            detail = str(payload.pop("detail", payload))
            return JSONResponse(
                status_code=exc.status_code,
                content=_error_payload(detail, code, payload or None),
            )
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload(str(exc.detail), code),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError  # noqa: ARG001
    ) -> JSONResponse:
        errors = [
            {
                "loc": list(item.get("loc", ())),
                "msg": str(item.get("msg", "")),
                "type": str(item.get("type", "")),
            }
            for item in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=_error_payload(
                "request validation failed", "validation_error", errors
            ),
        )

    app.include_router(health.router)
    app.include_router(experiments.router)
    app.include_router(sessions.router)
    app.include_router(tool_calls.router)
    app.include_router(approvals.router)
    app.include_router(events.router)
    app.include_router(denials.router)
    app.include_router(experiment_runs.router)
    app.include_router(dashboard.router)
    app.include_router(results.router)
    app.include_router(assignments.router)
    app.include_router(rollouts.router)
    app.include_router(rollout_proposals.router)
    app.include_router(setup.router)
    app.include_router(shadow_evaluations.router)
    app.include_router(task_contracts.router)
    app.include_router(redteam.router)
    app.include_router(demos.router)
    return app


app = create_app()

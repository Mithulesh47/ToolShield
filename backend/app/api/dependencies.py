"""Dependency injection for the platform API.

Routes receive fully constructed, framework-independent services. The default
gateway components are resolved lazily so importing the application does not
build a dataset or open a database connection.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.engine import Engine
from sqlmodel import Session as SQLSession

from ..agent.contract_draft import ContractDraftAgent
from ..analytics import ResultsReader
from ..demos.block_adapt import BlockAdaptDemoService
from ..data import DatasetConfig, build_dataset
from ..experiment.factories import build_batch_runner
from ..experiment.batch import AsyncBatchRunner
from ..experiment.models import DEFAULT_DATASET_SEED
from ..llm.factory import provider_from_environment
from ..gateway import (
    GatewayExecutionPipeline,
    SecurityContext,
    synthetic_security_context,
)
from ..integrations.flagsmith.admin import FlagsmithAdminClient
from ..integrations.flagsmith.config import build_assignment_resolver
from ..integrations.flagsmith.errors import AssignmentConfigurationError
from ..integrations.flagsmith.ingestion import EventIngestionVerifier
from ..integrations.flagsmith.results import FlagsmithResultsReader
from ..platform.errors import AssignmentResolutionFailedError
from ..integrations.flagsmith.resolver import AssignmentResolver
from ..platform.approvals import ApprovalService
from ..platform.assignments import AssignmentCacheService
from ..platform.denials import DenialSetsTracker
from ..platform.experiment_sessions import ExperimentSessionService
from ..platform.outbox import OutboxDispatcher
from ..platform.rollout_workflow import RolloutWorkflowService
from ..platform.rollouts import RolloutService
from ..platform.database import get_session, init_database
from ..redteam import RedTeamService
from ..shadow_evaluation import ShadowEvaluationService
from ..platform.services import (
    EventEmitter,
    PlatformExperimentService,
    SessionService,
    ToolCallService,
)
from ..tools import build_registry

__all__ = [
    "ApprovalServiceDep",
    "BlockAdaptServiceDep",
    "ContractDraftAgentDep",
    "RedTeamServiceDep",
    "AssignmentCacheDep",
    "DbSession",
    "DenialTrackerDep",
    "BatchRunnerDep",
    "EventEmitterDep",
    "ExperimentServiceDep",
    "ExperimentSessionServiceDep",
    "FlagsmithAdminDep",
    "OutboxDispatcherDep",
    "ProviderResultsReaderDep",
    "IngestionVerifierDep",
    "ResultsReaderDep",
    "ShadowEvaluationServiceDep",
    "RolloutServiceDep",
    "RolloutWorkflowServiceDep",
    "SessionServiceDep",
    "ToolCallServiceDep",
    "get_db",
    "get_engine",
]


@lru_cache(maxsize=1)
def default_dataset():
    """The deterministic Northstar dataset shared by all demo-facing routes."""

    return build_dataset(DatasetConfig(seed=DEFAULT_DATASET_SEED))


@lru_cache(maxsize=1)
def default_components() -> tuple[GatewayExecutionPipeline, SecurityContext]:
    """Build the real gateway pipeline and its labelled development context."""

    dataset = default_dataset()
    registry = build_registry(dataset)
    return GatewayExecutionPipeline(registry), synthetic_security_context(dataset)


@lru_cache(maxsize=1)
def default_shadow_registry():
    """Build the metadata-only registry used by the shadow baseline.

    No pipeline is constructed here and nothing is dispatched; the service
    further restricts this registry to baseline lookups only.
    """

    dataset = build_dataset(DatasetConfig(seed=DEFAULT_DATASET_SEED))
    return build_registry(dataset)


def get_engine(request: Request) -> Engine:
    """Return the app-owned engine, initializing the schema on first use.

    Initialization happens here as well as in the lifespan hook so the app also
    works with test clients that do not enter the lifespan context.
    """

    state = request.app.state
    if not state.database_initialized:
        with state.database_lock:
            if not state.database_initialized:
                init_database(state.engine)
                state.database_initialized = True
    return state.engine


def get_db(engine: Annotated[Engine, Depends(get_engine)]) -> Iterator[SQLSession]:
    """Yield one unit-of-work session; services own commits and rollbacks."""

    session = get_session(engine)
    try:
        yield session
    finally:
        session.close()


def get_experiment_service() -> PlatformExperimentService:
    return PlatformExperimentService()


def get_session_service() -> SessionService:
    return SessionService()


def get_event_emitter() -> EventEmitter:
    return EventEmitter()


def get_denial_tracker(request: Request) -> DenialSetsTracker:
    return request.app.state.denial_tracker


def get_batch_runner(request: Request) -> AsyncBatchRunner:
    """Return the app-owned asynchronous batch runner (lazy construction)."""

    state = request.app.state
    if state.batch_runner is None:
        state.batch_runner = build_batch_runner(
            engine=state.engine,
            tracker=state.denial_tracker,
            pipeline=state.pipeline,
            security_context=state.security_context,
        )
    return state.batch_runner


def get_tool_call_service(request: Request) -> ToolCallService:
    """Bind tool-call recording to the real, unmodified enforcement gateway."""

    state = request.app.state
    if state.pipeline is None or state.security_context is None:
        pipeline, context = default_components()
        if state.pipeline is None:
            state.pipeline = pipeline
        if state.security_context is None:
            state.security_context = context
    # Decision metric events are opt-in so the Phase 1/2 event contract and
    # counts stay unchanged by default. Operators can enable them explicitly.
    emit_decisions = os.environ.get(
        "TOOLSHIELD_EMIT_DECISION_METRICS", ""
    ).strip().lower() in ("1", "true", "yes")
    return ToolCallService(
        state.pipeline,
        state.security_context,
        state.denial_tracker,
        event_emitter=EventEmitter() if emit_decisions else None,
    )


def get_approval_service(request: Request) -> ApprovalService:
    """Bind the simulated approver to the real, unmodified gateway."""

    state = request.app.state
    if state.pipeline is None or state.security_context is None:
        pipeline, context = default_components()
        if state.pipeline is None:
            state.pipeline = pipeline
        if state.security_context is None:
            state.security_context = context
    return ApprovalService(
        state.pipeline,
        state.security_context,
        EventEmitter(enqueue_metrics=False),
    )


def get_block_adapt_service(request: Request) -> BlockAdaptDemoService:
    state = request.app.state
    if state.pipeline is None or state.security_context is None:
        pipeline, context = default_components()
        if state.pipeline is None:
            state.pipeline = pipeline
        if state.security_context is None:
            state.security_context = context
    return BlockAdaptDemoService(
        state.pipeline, state.security_context, state.denial_tracker
    )


def get_redteam_service(request: Request) -> RedTeamService:
    state = request.app.state
    if state.pipeline is None or state.security_context is None:
        pipeline, context = default_components()
        if state.pipeline is None:
            state.pipeline = pipeline
        if state.security_context is None:
            state.security_context = context
    return RedTeamService(
        state.pipeline,
        state.security_context,
        state.denial_tracker,
        default_dataset(),
    )


def get_contract_draft_agent() -> ContractDraftAgent:
    """Use the configured provider; never substitute deterministic output."""

    return ContractDraftAgent(provider_from_environment())


DbSession = Annotated[SQLSession, Depends(get_db)]
BatchRunnerDep = Annotated[AsyncBatchRunner, Depends(get_batch_runner)]
ExperimentServiceDep = Annotated[PlatformExperimentService, Depends(get_experiment_service)]
SessionServiceDep = Annotated[SessionService, Depends(get_session_service)]
EventEmitterDep = Annotated[EventEmitter, Depends(get_event_emitter)]
DenialTrackerDep = Annotated[DenialSetsTracker, Depends(get_denial_tracker)]
ToolCallServiceDep = Annotated[ToolCallService, Depends(get_tool_call_service)]
ApprovalServiceDep = Annotated[ApprovalService, Depends(get_approval_service)]
BlockAdaptServiceDep = Annotated[BlockAdaptDemoService, Depends(get_block_adapt_service)]
RedTeamServiceDep = Annotated[RedTeamService, Depends(get_redteam_service)]
ContractDraftAgentDep = Annotated[ContractDraftAgent, Depends(get_contract_draft_agent)]


def get_results_reader(request: Request) -> ResultsReader:
    reader = request.app.state.results_reader
    if reader is None:
        reader = ResultsReader(engine=request.app.state.engine)
        request.app.state.results_reader = reader
    return reader


def get_shadow_evaluation_service(request: Request) -> ShadowEvaluationService:
    """Return the app-owned, tool-free shadow evaluation service."""

    state = request.app.state
    if state.shadow_evaluation_service is None:
        state.shadow_evaluation_service = ShadowEvaluationService(
            default_shadow_registry()
        )
    return state.shadow_evaluation_service


def get_provider_results_reader(request: Request) -> FlagsmithResultsReader:
    """Return the read-only Flagsmith results reader (unavailable if unconfigured).

    The short-lived cache belongs to the app, so repeated dashboard reads do
    not hammer a rate-limited provider. Missing credentials are represented by
    ``admin=None`` and never trigger a network call or a local fallback.
    """

    state = request.app.state
    if state.provider_results_reader is None:
        state.provider_results_reader = FlagsmithResultsReader(
            get_flagsmith_admin(request)
        )
    return state.provider_results_reader


def get_ingestion_verifier(request: Request) -> EventIngestionVerifier:
    return EventIngestionVerifier(get_flagsmith_admin(request))


def get_assignment_resolver(request: Request) -> AssignmentResolver:
    """Build the configured resolver once per application instance."""

    state = request.app.state
    if state.assignment_resolver is None:
        try:
            state.assignment_resolver = build_assignment_resolver()
        except AssignmentConfigurationError:
            # Missing/invalid credentials are a fail-closed assignment error,
            # never a fallback to the local resolver. No config values leak.
            raise AssignmentResolutionFailedError("experiment session") from None
    return state.assignment_resolver


def get_assignment_cache(request: Request) -> AssignmentCacheService:
    service = request.app.state.assignment_cache
    if service is None:
        service = AssignmentCacheService(get_assignment_resolver(request))
        request.app.state.assignment_cache = service
    return service


def get_outbox_dispatcher(request: Request) -> OutboxDispatcher:
    dispatcher = request.app.state.outbox_dispatcher
    if dispatcher is None:
        dispatcher = OutboxDispatcher()
        request.app.state.outbox_dispatcher = dispatcher
    return dispatcher


def get_flagsmith_admin(request: Request) -> FlagsmithAdminClient | None:
    """Return the Management API client when credentials are configured."""

    state = request.app.state
    if state.flagsmith_admin_configured is False:
        return None
    if state.flagsmith_admin is None:
        try:
            state.flagsmith_admin = FlagsmithAdminClient.from_env()
        except Exception:
            state.flagsmith_admin_configured = False
            return None
    return state.flagsmith_admin


ResultsReaderDep = Annotated[ResultsReader, Depends(get_results_reader)]
ShadowEvaluationServiceDep = Annotated[
    ShadowEvaluationService, Depends(get_shadow_evaluation_service)
]
ProviderResultsReaderDep = Annotated[
    FlagsmithResultsReader, Depends(get_provider_results_reader)
]
IngestionVerifierDep = Annotated[
    EventIngestionVerifier, Depends(get_ingestion_verifier)
]
AssignmentCacheDep = Annotated[AssignmentCacheService, Depends(get_assignment_cache)]


def get_experiment_session_service(
    cache: AssignmentCacheDep,
) -> ExperimentSessionService:
    """Build the assignment-backed session lifecycle service.

    A local resolver is only accepted when an operator explicitly opts into
    ``TOOLSHIELD_ALLOW_LOCAL_ASSIGNMENT``; otherwise real experiment sessions
    fail closed and never claim a local result is a Flagsmith assignment.
    """

    allow_local = os.environ.get(
        "TOOLSHIELD_ALLOW_LOCAL_ASSIGNMENT", ""
    ).strip().lower() in ("1", "true", "yes")
    return ExperimentSessionService(cache, allow_local_assignment=allow_local)


ExperimentSessionServiceDep = Annotated[
    ExperimentSessionService, Depends(get_experiment_session_service)
]
OutboxDispatcherDep = Annotated[OutboxDispatcher, Depends(get_outbox_dispatcher)]
FlagsmithAdminDep = Annotated[FlagsmithAdminClient | None, Depends(get_flagsmith_admin)]


def get_rollout_service(admin: FlagsmithAdminDep) -> RolloutService:
    return RolloutService(admin_client=admin)


RolloutServiceDep = Annotated[RolloutService, Depends(get_rollout_service)]


def get_rollout_workflow_service(admin: FlagsmithAdminDep) -> RolloutWorkflowService:
    return RolloutWorkflowService(admin_client=admin)


RolloutWorkflowServiceDep = Annotated[
    RolloutWorkflowService, Depends(get_rollout_workflow_service)
]

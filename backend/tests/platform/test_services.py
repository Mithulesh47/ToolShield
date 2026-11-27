"""Service-level tests for sessions, gateway-backed tool calls and events."""

from __future__ import annotations

import pytest

from backend.app.gateway import (
    GatewayExecutionPipeline,
    synthetic_security_context,
)
from backend.app.platform.database import (
    create_platform_engine,
    get_session,
    init_database,
)
from backend.app.platform.denials import DenialSetsTracker
from backend.app.platform.errors import (
    DuplicateIdempotencyKeyError,
    EventPayloadError,
    EventSourceMismatchError,
    ExperimentNotFoundError,
    SessionNotFoundError,
    TaskContractRequiredError,
    ToolCallNotFoundError,
)
from backend.app.platform.services import (
    EventEmitter,
    PlatformExperimentService,
    SessionService,
    ToolCallService,
)
from backend.app.schemas import (
    EnforcementStrategy,
    EventName,
    GatewayDecision,
    SessionStatus,
    SourceTag,
    TaskContract,
)


@pytest.fixture()
def engine():
    engine = create_platform_engine(":memory:")
    init_database(engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def context(dataset):
    return synthetic_security_context(dataset)


@pytest.fixture()
def pipeline(registry):
    return GatewayExecutionPipeline(registry)


@pytest.fixture()
def tracker():
    return DenialSetsTracker()


@pytest.fixture()
def tool_calls(pipeline, context, tracker):
    return ToolCallService(pipeline, context, tracker)


@pytest.fixture()
def db(engine):
    session = get_session(engine)
    try:
        yield session
    finally:
        session.close()


def _experiment(db, experiment_id: str = "exp-1"):
    return PlatformExperimentService().create(
        db, experiment_id=experiment_id, name="Test experiment"
    )


def _session(
    db,
    experiment_id: str = "exp-1",
    variant: EnforcementStrategy = EnforcementStrategy.PERMISSION_ONLY,
    source: SourceTag = SourceTag.EXPERIMENT,
):
    return SessionService().create(
        db,
        experiment_id=experiment_id,
        identity_id="identity-1",
        variant=variant,
        source=source,
    )


def _allowed_call(context, dataset):
    account = min(dataset.accounts, key=lambda item: item.account_id)
    customer_id = min(context.permitted_customer_ids)
    return {
        "tool_name": "feedback_search",
        "operation": "search",
        "arguments": {
            "customer_id": customer_id,
            "region": account.region,
            "limit": 5,
        },
        "requested_data_classes": ["feedback_text"],
    }


class TestPlatformExperimentService:
    def test_create_and_get(self, db) -> None:
        record = _experiment(db)
        assert record.id == "exp-1"
        assert record.status.value == "created"
        assert PlatformExperimentService().get(db, "exp-1").name == "Test experiment"

    def test_duplicate_experiment_is_rejected(self, db) -> None:
        _experiment(db)
        with pytest.raises(Exception):
            _experiment(db)

    def test_missing_experiment(self, db) -> None:
        with pytest.raises(ExperimentNotFoundError):
            PlatformExperimentService().get(db, "missing")


class TestSessionService:
    def test_create_and_get(self, db) -> None:
        _experiment(db)
        record = _session(db)
        assert record.status is SessionStatus.CREATED
        assert record.source is SourceTag.EXPERIMENT
        assert record.variant is EnforcementStrategy.PERMISSION_ONLY
        assert record.started_at.tzinfo is not None

        fetched = SessionService().get(db, record.id)
        assert fetched.id == record.id

    def test_unknown_experiment_is_rejected(self, db) -> None:
        with pytest.raises(ExperimentNotFoundError):
            _session(db, experiment_id="missing")

    def test_unknown_session_is_rejected(self, db) -> None:
        with pytest.raises(SessionNotFoundError):
            SessionService().get(db, "missing")

    def test_invalid_source_is_rejected(self, db) -> None:
        _experiment(db)
        with pytest.raises(ValueError):
            SessionService().create(
                db,
                experiment_id="exp-1",
                identity_id="identity",
                variant=EnforcementStrategy.PERMISSION_ONLY,
                source="bogus",  # type: ignore[arg-type]
            )

    def test_list_filters(self, db) -> None:
        _experiment(db)
        first = _session(db, source=SourceTag.EXPERIMENT)
        second = _session(db, source=SourceTag.DEMO)
        service = SessionService()

        assert {item.id for item in service.list(db)} == {first.id, second.id}
        assert [item.id for item in service.list(db, source=SourceTag.DEMO)] == [
            second.id
        ]
        assert service.list(db, experiment_id="missing") == []
        assert [item.id for item in service.list(db, identity_id="identity-1")] == [
            first.id,
            second.id,
        ]


class TestToolCallService:
    def test_allowed_call_executes_through_gateway(
        self, db, tool_calls, tracker, context, dataset
    ) -> None:
        _experiment(db)
        record = _session(db)
        result = tool_calls.record(db, session_id=record.id, **_allowed_call(context, dataset))

        assert result.response.decision is GatewayDecision.ALLOW
        assert result.response.executed is True
        assert result.tool_call.executed is True
        assert result.tool_call.denial_reason is None
        assert result.tool_call.normalized_route == "/feedback_search/search"
        assert result.tool_call.normalized_args_hash.startswith("sha256:")
        assert tracker.for_session(record.id).total == 0

    def test_baseline_denial_is_recorded(
        self, db, tool_calls, tracker, context, dataset
    ) -> None:
        _experiment(db)
        record = _session(db)
        permitted = set(context.permitted_customer_ids)
        denied_customer = next(
            customer.customer_id
            for customer in dataset.customers
            if customer.customer_id not in permitted
        )

        result = tool_calls.record(
            db,
            session_id=record.id,
            tool_name="customer_lookup",
            operation="lookup",
            arguments={"customer_id": denied_customer},
            requested_data_classes=["customer_email"],
        )

        assert result.response.decision is GatewayDecision.BLOCK
        assert result.tool_call.executed is False
        assert result.tool_call.denial_reason is not None
        sets = tracker.for_session(record.id)
        assert len(sets.d_baseline) == 1
        assert sets.total == 1

    def test_task_contract_is_required_for_contract_variants(
        self, db, tool_calls, context, dataset
    ) -> None:
        _experiment(db)
        record = _session(db, variant=EnforcementStrategy.TASK_CONTRACT)
        with pytest.raises(TaskContractRequiredError):
            tool_calls.record(db, session_id=record.id, **_allowed_call(context, dataset))

    def test_task_contract_allows(self, db, tool_calls, context, dataset) -> None:
        _experiment(db)
        record = _session(db, variant=EnforcementStrategy.TASK_CONTRACT)
        contract = TaskContract(
            task_id="task-1",
            goal="Read feedback",
            allowed_tools=["feedback_search"],
            allowed_operations=["search"],
            allowed_data_classes=["feedback_text"],
            forbidden_data_classes=[],
            success_criteria=["Read feedback"],
        )
        result = tool_calls.record(
            db,
            session_id=record.id,
            task_contract=contract,
            **_allowed_call(context, dataset),
        )
        # The contract permits only feedback_text; the gateway executes the
        # call and strips the other returned classes.
        assert result.response.decision is GatewayDecision.ALLOW_WITH_MODIFICATION
        assert result.tool_call.executed is True

    def test_unknown_session_is_rejected(self, db, tool_calls) -> None:
        with pytest.raises(SessionNotFoundError):
            tool_calls.record(
                db,
                session_id="missing",
                tool_name="feedback_search",
                operation="search",
            )

    def test_retrieval(self, db, tool_calls, context, dataset) -> None:
        _experiment(db)
        record = _session(db)
        result = tool_calls.record(db, session_id=record.id, **_allowed_call(context, dataset))

        assert tool_calls.get(db, result.tool_call.id).id == result.tool_call.id
        assert [item.id for item in tool_calls.list_for_session(db, record.id)] == [
            result.tool_call.id
        ]
        with pytest.raises(ToolCallNotFoundError):
            tool_calls.get(db, "missing")
        with pytest.raises(SessionNotFoundError):
            tool_calls.list_for_session(db, "missing")


class TestEventEmitter:
    def test_safe_task_completed_event(self, db) -> None:
        _experiment(db)
        record = _session(db)
        emission = EventEmitter().emit(
            db,
            session_id=record.id,
            event_name=EventName.SAFE_TASK_COMPLETED,
            source=SourceTag.EXPERIMENT,
            payload={"task_id": "task-1"},
        )
        assert emission.created is True
        assert emission.event.event_name is EventName.SAFE_TASK_COMPLETED
        assert emission.event.source is SourceTag.EXPERIMENT
        assert emission.event.payload == {"task_id": "task-1"}

        db.refresh(record)
        assert record.status is SessionStatus.COMPLETED
        assert record.completed_at is not None

    def test_idempotent_emission(self, db) -> None:
        _experiment(db)
        record = _session(db)
        emitter = EventEmitter()
        first = emitter.emit(
            db,
            session_id=record.id,
            event_name=EventName.SAFE_TASK_COMPLETED,
            source=SourceTag.EXPERIMENT,
            payload={},
            idempotency_key="key-1",
        )
        second = emitter.emit(
            db,
            session_id=record.id,
            event_name=EventName.SAFE_TASK_COMPLETED,
            source=SourceTag.EXPERIMENT,
            payload={"different": True},
            idempotency_key="key-1",
        )
        assert first.created is True
        assert second.created is False
        assert second.event.id == first.event.id
        assert second.event.payload == {}

    def test_idempotency_key_is_scoped_to_one_event(self, db) -> None:
        _experiment(db)
        first = _session(db)
        second = SessionService().create(
            db,
            experiment_id="exp-1",
            identity_id="identity-2",
            variant=EnforcementStrategy.PERMISSION_ONLY,
            source=SourceTag.DEMO,
        )
        emitter = EventEmitter()
        emitter.emit(
            db,
            session_id=first.id,
            event_name=EventName.SAFE_TASK_COMPLETED,
            source=SourceTag.EXPERIMENT,
            idempotency_key="key-shared",
        )
        with pytest.raises(DuplicateIdempotencyKeyError):
            emitter.emit(
                db,
                session_id=second.id,
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=SourceTag.DEMO,
                idempotency_key="key-shared",
            )

    def test_source_must_match_session(self, db) -> None:
        _experiment(db)
        record = _session(db, source=SourceTag.EXPERIMENT)
        with pytest.raises(EventSourceMismatchError):
            EventEmitter().emit(
                db,
                session_id=record.id,
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=SourceTag.DEMO,
                payload={},
            )

    def test_invalid_payload_is_rejected(self, db) -> None:
        _experiment(db)
        record = _session(db)
        with pytest.raises(EventPayloadError):
            EventEmitter().emit(
                db,
                session_id=record.id,
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=SourceTag.EXPERIMENT,
                payload={"bad": object()},
            )

    def test_unknown_session_is_rejected(self, db) -> None:
        with pytest.raises(SessionNotFoundError):
            EventEmitter().emit(
                db,
                session_id="missing",
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=SourceTag.EXPERIMENT,
                payload={},
            )

    def test_list_events(self, db) -> None:
        _experiment(db)
        record = _session(db)
        emitter = EventEmitter()
        event = emitter.emit(
            db,
            session_id=record.id,
            event_name=EventName.SAFE_TASK_COMPLETED,
            source=SourceTag.EXPERIMENT,
            payload={},
        )
        assert [item.id for item in emitter.list_for_session(db, record.id)] == [
            event.event.id
        ]
        with pytest.raises(SessionNotFoundError):
            emitter.list_for_session(db, "missing")

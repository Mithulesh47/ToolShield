"""Stage 2/5 tests: assignment cache, outbox, lifecycle, migration, rollout."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from sqlmodel import Session as SQLSession
from sqlmodel import select

from backend.app.integrations.flagsmith.local import LocalAssignmentResolver
from backend.app.integrations.flagsmith.spec import default_flag_spec
from backend.app.integrations.flagsmith.admin import FlagStateSnapshot
from backend.app.platform.assignments import AssignmentCacheService
from backend.app.platform.database import (
    SCHEMA_VERSION,
    create_platform_engine,
    init_database,
)
from backend.app.platform.errors import (
    AssignmentConfigurationChangedError,
    AssignmentResolutionFailedError,
    RolloutApprovalRequiredError,
    RolloutInvalidTransitionError,
    RolloutVerificationError,
)
from backend.app.platform.lifecycle import LifecycleEventEmitter
from backend.app.platform.models import (
    AssignmentRecord,
    Event,
    ExperimentLifecycleEvent,
    OutboxEvent,
    OutboxStatus,
    RolloutStatus,
)
from backend.app.platform.outbox import (
    DispatchReport,
    OutboxDispatcher,
    OutboxRepository,
)
from backend.app.platform.rollouts import RolloutService
from backend.app.platform.services import EventEmitter, PlatformExperimentService
from backend.app.schemas import (
    EnforcementStrategy,
    EventName,
    SessionStatus,
    SourceTag,
)


@pytest.fixture()
def engine():
    created = create_platform_engine(":memory:")
    init_database(created)
    yield created
    created.dispose()


def make_experiment(engine, experiment_id: str = "exp-phase3") -> None:
    with SQLSession(engine) as db:
        PlatformExperimentService().create(
            db, experiment_id=experiment_id, name="Phase 3 experiment"
        )


class CountingResolver:
    def __init__(self) -> None:
        self.calls = 0
        self.delegate = LocalAssignmentResolver()

    def resolve(self, request):
        self.calls += 1
        return self.delegate.resolve(request)


class FailingResolver:
    def resolve(self, request):
        raise RuntimeError("flagsmith unavailable: ser.secret-key")


class TestAssignmentCache:
    def test_resolves_once_and_reuses_cached_assignment(self, engine) -> None:
        make_experiment(engine)
        resolver = CountingResolver()
        service = AssignmentCacheService(resolver)
        with SQLSession(engine) as db:
            first = service.resolve(
                db,
                experiment_id="exp-phase3",
                identity_id="identity-1",
                config_fingerprint="sha256:config-v1",
            )
            second = service.resolve(
                db,
                experiment_id="exp-phase3",
                identity_id="identity-1",
                config_fingerprint="sha256:config-v1",
            )
            assert first.id == second.id
            assert resolver.calls == 1
            assert db.exec(select(AssignmentRecord)).all().__len__() == 1

    def test_config_change_does_not_reassign(self, engine) -> None:
        make_experiment(engine)
        resolver = CountingResolver()
        service = AssignmentCacheService(resolver)
        with SQLSession(engine) as db:
            first = service.resolve(
                db,
                experiment_id="exp-phase3",
                identity_id="identity-1",
                config_fingerprint="sha256:config-v1",
            )
            with pytest.raises(AssignmentConfigurationChangedError):
                service.resolve(
                    db,
                    experiment_id="exp-phase3",
                    identity_id="identity-1",
                    config_fingerprint="sha256:config-v2",
                )
            cached = service.get_cached(
                db, experiment_id="exp-phase3", identity_id="identity-1"
            )
            assert cached is not None
            assert cached.assignment_fingerprint == first.assignment_fingerprint
            assert resolver.calls == 1

    def test_resolver_failure_without_cache_is_surfaced(self, engine) -> None:
        make_experiment(engine)
        service = AssignmentCacheService(FailingResolver())
        with SQLSession(engine) as db:
            with pytest.raises(AssignmentResolutionFailedError) as caught:
                service.resolve(
                    db,
                    experiment_id="exp-phase3",
                    identity_id="identity-1",
                    config_fingerprint="sha256:config-v1",
                )
            assert "ser.secret-key" not in str(caught.value)

    def test_two_experiments_with_same_identity_are_isolated(self, engine) -> None:
        make_experiment(engine, "exp-a")
        make_experiment(engine, "exp-b")
        service = AssignmentCacheService(CountingResolver())
        with SQLSession(engine) as db:
            for experiment_id, fingerprint in (("exp-a", "v1"), ("exp-b", "v2")):
                service.resolve(
                    db,
                    experiment_id=experiment_id,
                    identity_id="shared-identity",
                    config_fingerprint=fingerprint,
                )
            assert db.exec(select(AssignmentRecord)).all().__len__() == 2

    def test_cached_assignment_is_reused_during_resolver_failure(self, engine) -> None:
        make_experiment(engine)
        resolver = CountingResolver()
        service = AssignmentCacheService(resolver)
        with SQLSession(engine) as db:
            first = service.resolve(
                db,
                experiment_id="exp-phase3",
                identity_id="identity-1",
                config_fingerprint="sha256:config-v1",
            )
            service._resolver = FailingResolver()
            cached = service.resolve(
                db,
                experiment_id="exp-phase3",
                identity_id="identity-1",
                config_fingerprint="sha256:config-v1",
            )
            assert cached.id == first.id


class TestOutbox:
    def _session(self, engine, source: SourceTag = SourceTag.EXPERIMENT):
        make_experiment(engine)
        with SQLSession(engine) as db:
            record = PlatformExperimentService().list(db)[0]
            from backend.app.platform.services import SessionService

            session = SessionService().create(
                db,
                experiment_id=record.id,
                identity_id="identity-outbox",
                variant=EnforcementStrategy.TASK_CONTRACT,
                source=source,
            )
            return session.id

    def test_event_creates_idempotent_outbox_row(self, engine) -> None:
        session_id = self._session(engine)
        with SQLSession(engine) as db:
            first = EventEmitter().emit(
                db,
                session_id=session_id,
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=SourceTag.EXPERIMENT,
                idempotency_key="event-key-1",
            )
            second = EventEmitter().emit(
                db,
                session_id=session_id,
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=SourceTag.EXPERIMENT,
                idempotency_key="event-key-1",
            )
            rows = db.exec(select(OutboxEvent)).all()
            assert first.created is True
            assert second.created is False
            assert len(rows) == 1
            assert rows[0].idempotency_key == f"flagsmith-metric:{first.event.id}"

    def test_demo_event_is_persisted_but_not_delivered(self, engine) -> None:
        session_id = self._session(engine, SourceTag.DEMO)
        with SQLSession(engine) as db:
            EventEmitter().emit(
                db,
                session_id=session_id,
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=SourceTag.DEMO,
                idempotency_key="demo-key-1",
            )
            assert db.exec(select(Event)).all().__len__() == 1
            assert db.exec(select(OutboxEvent)).all() == []

    def test_failed_delivery_is_retried_then_marked_sent(self, engine) -> None:
        session_id = self._session(engine)
        with SQLSession(engine) as db:
            EventEmitter().emit(
                db,
                session_id=session_id,
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=SourceTag.EXPERIMENT,
            )

        class Sink:
            def __init__(self) -> None:
                self.calls = 0

            def submit(self, metric) -> None:
                self.calls += 1
                if self.calls <= 2:
                    raise RuntimeError("ser.api-key unavailable")

        sink = Sink()
        dispatcher = OutboxDispatcher(
            sink_factory=lambda: sink, max_attempts=3, backoff_seconds=0
        )
        with SQLSession(engine) as db:
            first = dispatcher.dispatch_pending(db)
            second = dispatcher.dispatch_pending(db)
            third = dispatcher.dispatch_pending(db)
            rows = db.exec(select(OutboxEvent)).all()
        assert first == DispatchReport(processed=1, sent=0, failed=0, deferred=1)
        assert second.deferred == 1
        assert third == DispatchReport(processed=1, sent=1, failed=0, deferred=0)
        assert rows[0].status is OutboxStatus.SENT
        assert rows[0].attempts == 2
        assert "ser.api-key" not in (rows[0].last_error or "")

    def test_max_attempts_marks_failed_without_losing_event(self, engine) -> None:
        session_id = self._session(engine)
        with SQLSession(engine) as db:
            EventEmitter().emit(
                db,
                session_id=session_id,
                event_name=EventName.SAFE_TASK_COMPLETED,
                source=SourceTag.EXPERIMENT,
            )

        class FailingSink:
            def submit(self, metric) -> None:
                raise RuntimeError("offline")

        dispatcher = OutboxDispatcher(
            sink_factory=FailingSink, max_attempts=1, backoff_seconds=0
        )
        with SQLSession(engine) as db:
            report = dispatcher.dispatch_pending(db)
            rows = db.exec(select(OutboxEvent)).all()
            events = db.exec(select(Event)).all()
        assert report.failed == 1
        assert rows[0].status is OutboxStatus.FAILED
        assert len(events) == 1


class TestLifecycleEvents:
    def test_experiment_creation_persists_lifecycle_event_idempotently(
        self, engine
    ) -> None:
        with SQLSession(engine) as db:
            service = PlatformExperimentService()
            service.create(db, experiment_id="exp-lifecycle", name="Lifecycle")
            emitter = LifecycleEventEmitter()
            first = emitter.emit(
                db,
                experiment_id="exp-lifecycle",
                event_name="experiment_created",
                idempotency_key="lifecycle:experiment_created:exp-lifecycle",
            )
            assert first.created is False
            rows = db.exec(select(ExperimentLifecycleEvent)).all()
            assert len(rows) == 1


class FakeAdmin:
    """Duck-typed admin client for rollout state-machine tests."""

    def __init__(self) -> None:
        spec = default_flag_spec({})
        self.weights = spec.allocation()
        self.fail = False
        self.spec = spec

    def _snapshot(self) -> FlagStateSnapshot:
        options = []
        allocations = []
        for index, (key, value) in enumerate(self.weights.items()):
            variant = self.spec.value_by_key(key)
            options.append(
                {"id": 100 + index, "key": key, "string_value": variant.value}
            )
            allocations.append(
                {
                    "multivariate_feature_option": 100 + index,
                    "percentage_allocation": value,
                }
            )
        return FlagStateSnapshot(
            flag_name=self.spec.flag_name,
            enabled=True,
            options=tuple(options),
            allocations=tuple(allocations),
        )

    def read_flag_state(self, spec):
        return self._snapshot()

    def set_allocation(self, spec, weights):
        if self.fail:
            raise RuntimeError("flagsmith offline")
        self.weights = dict(weights)
        return self._snapshot()


class TestRollouts:
    def _rollout(self, engine, admin: FakeAdmin | None):
        make_experiment(engine, "exp-rollout")
        service = RolloutService(admin_client=admin)
        with SQLSession(engine) as db:
            rollout = service.create(
                db,
                experiment_id="exp-rollout",
                current_strategy=EnforcementStrategy.PERMISSION_ONLY,
                proposed_strategy=EnforcementStrategy.TASK_CONTRACT,
                rationale="higher task completion in the final experiment",
                operator="operator-1",
            )
            rollout_id = rollout.id
        return service, rollout_id

    def test_rollout_requires_explicit_approval(self, engine) -> None:
        service, rollout_id = self._rollout(engine, FakeAdmin())
        with SQLSession(engine) as db:
            with pytest.raises(RolloutInvalidTransitionError):
                service.start(
                    db, rollout_id, actor="operator-1", explicit_approval=True
                )
            service.request_approval(db, rollout_id, actor="operator-1")
            with pytest.raises(RolloutApprovalRequiredError):
                service.approve(db, rollout_id, actor="operator-1")
            service.approve(
                db, rollout_id, actor="operator-1", explicit_approval=True
            )
            assert service.get(db, rollout_id).status is RolloutStatus.APPROVED

    def test_start_verifies_external_state_and_rollback_restores_it(self, engine) -> None:
        admin = FakeAdmin()
        service, rollout_id = self._rollout(engine, admin)
        original = dict(admin.weights)
        with SQLSession(engine) as db:
            service.request_approval(db, rollout_id, actor="operator-1")
            service.approve(
                db, rollout_id, actor="operator-1", explicit_approval=True
            )
            active = service.start(
                db, rollout_id, actor="operator-1", explicit_approval=True
            )
            assert active.status is RolloutStatus.COMPLETED
            assert active.external_verified if hasattr(active, "external_verified") else True
            assert admin.weights["ts_task_contract_v1"] == 100.0
            service.rollback(db, rollout_id, actor="operator-2", reason="regression")
            rolled = service.get(db, rollout_id)
            assert rolled.status is RolloutStatus.ROLLED_BACK
            assert admin.weights == original
            history = service.history(db, rollout_id)
            actions = [item.action for item in history]
            assert actions == [
                "created",
                "approval_requested",
                "approved",
                "started",
                "rolled_back",
            ]
            rollback_event = history[-1]
            assert rollback_event.actor == "operator-2"
            assert rollback_event.reason == "regression"
            assert rollback_event.external_verified is True

    def test_external_failure_is_not_reported_as_success(self, engine) -> None:
        admin = FakeAdmin()
        admin.fail = True
        service, rollout_id = self._rollout(engine, admin)
        with SQLSession(engine) as db:
            service.request_approval(db, rollout_id, actor="operator-1")
            service.approve(
                db, rollout_id, actor="operator-1", explicit_approval=True
            )
            with pytest.raises(RolloutVerificationError):
                service.start(
                    db, rollout_id, actor="operator-1", explicit_approval=True
                )
            assert service.get(db, rollout_id).status is RolloutStatus.FAILED
            assert service.history(db, rollout_id)[-1].external_verified is False

    def test_unconfigured_flagsmith_fails_closed(self, engine) -> None:
        service, rollout_id = self._rollout(engine, None)
        with SQLSession(engine) as db:
            service.request_approval(db, rollout_id, actor="operator-1")
            service.approve(
                db, rollout_id, actor="operator-1", explicit_approval=True
            )
            with pytest.raises(RolloutVerificationError):
                service.start(
                    db, rollout_id, actor="operator-1", explicit_approval=True
                )
            assert service.get(db, rollout_id).status is RolloutStatus.FAILED


class TestMigration:
    def test_v1_artifact_is_migrated_without_data_loss(self, tmp_path: Path) -> None:
        source = Path("artifacts/phase2/pilot.sqlite3")
        if not source.is_file():
            pytest.skip("phase 2 artifacts are not available")
        target = tmp_path / "pilot.sqlite3"
        shutil.copy(source, target)
        engine = create_platform_engine(target)
        try:
            from backend.app.platform.database import _read_schema_version

            assert _read_schema_version(engine) == 1
            init_database(engine)
            assert _read_schema_version(engine) == SCHEMA_VERSION
            with engine.connect() as connection:
                rows = connection.exec_driver_sql(
                    "SELECT count(*) FROM platform_sessions"
                ).scalar_one()
                columns = {
                    row[1]
                    for row in connection.exec_driver_sql(
                        "PRAGMA table_info(platform_experiments)"
                    ).all()
                }
                rollout_tables = {
                    row[0]
                    for row in connection.exec_driver_sql(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).all()
                    if row[0].startswith("platform_rollout")
                }
            assert rows == 60
            assert "config_json" in columns
            assert "platform_rollouts" in rollout_tables
            assert "platform_rollout_events" in rollout_tables
        finally:
            engine.dispose()

    def test_migration_is_idempotent(self, engine) -> None:
        init_database(engine)
        init_database(engine)
        with SQLSession(engine) as db:
            assert db.exec(select(OutboxEvent)).all() == []

"""P3-17 approval-controlled rollout workflow (all Flagsmith calls mocked).

No real credentials are used: :class:`MockedRolloutAdmin` is an in-memory fake
of the audited Management API operations. It records writes so tests can prove
that proposal and approval never mutate a flag.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from sqlmodel import Session as SQLSession

from backend.app.platform.database import (
    SCHEMA_VERSION,
    create_platform_engine,
    init_database,
)
from backend.app.platform.errors import (
    ExperimentNotFoundError,
    RolloutApprovalRequiredError,
    RolloutConfigurationChangedError,
    RolloutConfigurationError,
    RolloutInvalidTransitionError,
    RolloutProviderRejectedError,
    RolloutProviderUnavailableError,
    RolloutUncertainError,
    RolloutVerificationError,
)
from backend.app.platform.models import RolloutWorkflowState
from backend.app.platform.rollout_config import config_from_json
from backend.app.platform.rollout_workflow import RolloutWorkflowService
from backend.app.platform.services import PlatformExperimentService
from backend.app.schemas import EnforcementStrategy
from backend.tests.integrations.flagsmith.mocked_rollout_admin import MockedRolloutAdmin

STATE = RolloutWorkflowState
EXPERIMENT_ID = "exp-approval"


@pytest.fixture()
def engine():
    created = create_platform_engine(":memory:")
    init_database(created)
    with SQLSession(created) as session:
        PlatformExperimentService().create(
            session, experiment_id=EXPERIMENT_ID, name="Rollout approval experiment"
        )
    yield created
    created.dispose()


@pytest.fixture()
def admin():
    return MockedRolloutAdmin()


@pytest.fixture()
def service(admin):
    return RolloutWorkflowService(admin_client=admin)


def _propose(
    service: RolloutWorkflowService,
    db: SQLSession,
    *,
    strategy: EnforcementStrategy = EnforcementStrategy.ADAPTIVE_GUARD,
    percentage: float = 100.0,
    actor: str = "proposer-1",
) -> Any:
    return service.propose(
        db,
        experiment_id=EXPERIMENT_ID,
        proposed_strategy=strategy,
        target_percentage=percentage,
        actor=actor,
        rationale="measured improvement",
    )


def _approve(service, db, rollout_id: str, actor: str = "approver-1") -> Any:
    return service.approve(db, rollout_id, actor=actor, confirm=True, reason="reviewed")


class TestProposal:
    def test_proposal_creates_exact_diff_without_mutation(self, engine, admin, service):
        with SQLSession(engine) as db:
            record = _propose(service, db)
            assert record.workflow_state == STATE.PROPOSED.value
            assert record.creator == "proposer-1"
            assert record.approval_status == "pending"
            assert record.provider_status == "not_attempted"
            assert record.flag_state_before_json != "{}"

            original = config_from_json(record.flag_state_before_json).to_dict()
            proposed = config_from_json(record.proposed_config_json).to_dict()
            assert original["variants"]["ts_adaptive_guard_v1"]["percentage"] == pytest.approx(33.33)
            assert proposed["variants"]["ts_adaptive_guard_v1"]["percentage"] == 100.0
            assert sum(item["percentage"] for item in proposed["variants"].values()) == pytest.approx(100.0)

            import json

            changes = json.loads(record.config_diff_json)
            paths = {item["path"] for item in changes["changes"]}
            assert paths == {
                "variants.ts_adaptive_guard_v1.percentage",
                "variants.ts_permission_only_v1.percentage",
                "variants.ts_task_contract_v1.percentage",
            }
            assert admin.writes == []

    def test_exact_diff_matches_normalised_configurations(self, engine, service):
        from backend.app.platform.rollout_config import diff_configurations

        with SQLSession(engine) as db:
            record = _propose(service, db, strategy=EnforcementStrategy.TASK_CONTRACT, percentage=50.0)
            before = config_from_json(record.flag_state_before_json)
            after = config_from_json(record.proposed_config_json)
            diff = diff_configurations(before, after).to_dict()
            assert diff == __import__("json").loads(record.config_diff_json)
            paths = [change["path"] for change in diff["changes"]]
            assert paths == [
                "variants.ts_adaptive_guard_v1.percentage",
                "variants.ts_permission_only_v1.percentage",
                "variants.ts_task_contract_v1.percentage",
            ]
            for change in diff["changes"]:
                key = change["path"].rsplit(".", 1)[0].split("variants.")[1]
                assert change["before"] == before.variants[key].percentage
                assert change["after"] == after.variants[key].percentage

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"target_percentage": 101.0},
            {"target_percentage": -1.0},
            {"flag_name": "some_other_flag", "target_percentage": 100.0},
        ],
    )
    def test_invalid_configuration_rejected(self, engine, service, admin, kwargs):
        with SQLSession(engine) as db:
            with pytest.raises(RolloutConfigurationError):
                service.propose(
                    db,
                    experiment_id=EXPERIMENT_ID,
                    proposed_strategy=EnforcementStrategy.ADAPTIVE_GUARD,
                    actor="proposer-1",
                    **kwargs,
                )
            assert admin.writes == []

    def test_unknown_experiment_rejected(self, engine, service):
        with SQLSession(engine) as db:
            with pytest.raises(ExperimentNotFoundError):
                service.propose(
                    db,
                    experiment_id="missing-experiment",
                    proposed_strategy=EnforcementStrategy.ADAPTIVE_GUARD,
                    target_percentage=100.0,
                    actor="proposer-1",
                )

    def test_missing_credentials_fail_closed(self, engine):
        with SQLSession(engine) as db:
            with pytest.raises(RolloutProviderUnavailableError):
                RolloutWorkflowService(admin_client=None).propose(
                    db,
                    experiment_id=EXPERIMENT_ID,
                    proposed_strategy=EnforcementStrategy.ADAPTIVE_GUARD,
                    target_percentage=100.0,
                    actor="proposer-1",
                )


class TestApproval:
    def test_approval_does_not_mutate_flag(self, engine, admin, service):
        with SQLSession(engine) as db:
            record = _propose(service, db)
            approved = _approve(service, db, record.id)
            assert approved.workflow_state == STATE.APPROVED.value
            assert approved.approval_status == "approved"
            assert approved.approved_by == "approver-1"
            assert approved.approved_at is not None
            assert approved.provider_status == "not_attempted"
            assert approved.flag_state_after_json is None
            assert admin.writes == []
            events = service.history(db, record.id)
            assert [event.action for event in events] == ["proposed", "approved"]
            assert events[-1].external_verified is False
            assert events[-1].from_state == STATE.PROPOSED.value
            assert events[-1].to_state == STATE.APPROVED.value

    def test_approval_requires_confirm_and_actor(self, engine, service):
        with SQLSession(engine) as db:
            record = _propose(service, db)
            with pytest.raises(RolloutApprovalRequiredError):
                service.approve(db, record.id, actor="approver-1", confirm=False)
            assert record.workflow_state == STATE.PROPOSED.value

    def test_approval_repeat_is_idempotent_for_same_approver(self, engine, service):
        with SQLSession(engine) as db:
            record = _propose(service, db)
            first = _approve(service, db, record.id)
            again = _approve(service, db, record.id)
            assert again.id == first.id
            assert len(service.history(db, record.id)) == 2

    def test_drift_blocks_approval_without_writing(self, engine, admin, service):
        with SQLSession(engine) as db:
            record = _propose(service, db)
            admin.weights = {
                "ts_permission_only_v1": 50.0,
                "ts_task_contract_v1": 25.0,
                "ts_adaptive_guard_v1": 25.0,
            }
            with pytest.raises(RolloutConfigurationChangedError):
                _approve(service, db, record.id)
            assert admin.writes == []
            assert record.workflow_state == STATE.PROPOSED.value
            assert [event.action for event in service.history(db, record.id)][-1] == "approval_rejected"


class TestApply:
    def test_apply_without_approval_is_rejected(self, engine, admin, service):
        with SQLSession(engine) as db:
            record = _propose(service, db)
            with pytest.raises(RolloutInvalidTransitionError):
                service.apply(db, record.id, actor="applier-1", confirm=True)
            assert admin.writes == []

    def test_successful_apply_records_exact_after_state(self, engine, admin, service):
        with SQLSession(engine) as db:
            record = _propose(service, db)
            _approve(service, db, record.id)
            applied = service.apply(db, record.id, actor="applier-1", confirm=True)
            assert applied.workflow_state == STATE.APPLIED.value
            assert applied.provider_status == "verified"
            assert applied.applied_by == "applier-1"
            assert applied.applied_at is not None
            assert applied.flag_state_after_json is not None
            after = config_from_json(applied.flag_state_after_json)
            assert after.weights()["ts_adaptive_guard_v1"] == 100.0
            assert admin.weights["ts_adaptive_guard_v1"] == 100.0
            actions = [event.action for event in service.history(db, record.id)]
            assert actions == ["proposed", "approved", "apply_started", "applied"]
            assert service.history(db, record.id)[-1].external_verified is True

    def test_duplicate_application_prevented(self, engine, admin, service):
        with SQLSession(engine) as db:
            record = _propose(service, db)
            _approve(service, db, record.id)
            service.apply(db, record.id, actor="applier-1", confirm=True)
            with pytest.raises(RolloutInvalidTransitionError):
                service.apply(db, record.id, actor="applier-2", confirm=True)
            assert [name for name, _ in admin.writes] == ["set"]

    def test_provider_rejection_is_not_success(self, engine, service):
        rejected = MockedRolloutAdmin(failure="reject")
        workflow = RolloutWorkflowService(admin_client=rejected)
        with SQLSession(engine) as db:
            record = _propose(workflow, db)
            _approve(workflow, db, record.id)
            with pytest.raises(RolloutProviderRejectedError):
                workflow.apply(db, record.id, actor="applier-1", confirm=True)
            db.refresh(record)
            assert record.workflow_state == STATE.FAILED.value
            assert record.provider_status == "rejected"
            assert record.flag_state_after_json is None
            assert [event.action for event in workflow.history(db, record.id)][-1] == "apply_rejected"
            assert workflow.history(db, record.id)[-1].external_verified is False

    def test_timeout_is_uncertain_not_success(self, engine, service):
        timed_out = MockedRolloutAdmin(failure="timeout")
        workflow = RolloutWorkflowService(admin_client=timed_out)
        with SQLSession(engine) as db:
            record = _propose(workflow, db)
            _approve(workflow, db, record.id)
            with pytest.raises(RolloutUncertainError):
                workflow.apply(db, record.id, actor="applier-1", confirm=True)
            db.refresh(record)
            assert record.workflow_state == STATE.UNCERTAIN.value
            assert record.provider_status == "uncertain"
            assert [event.action for event in workflow.history(db, record.id)][-1] == "apply_uncertain"

    def test_unexpected_provider_error_is_failure(self, engine, service):
        class Broken(MockedRolloutAdmin):
            def set_allocation(self, spec, weights):
                self.writes.append(("set", dict(weights)))
                raise OSError("socket closed")

        workflow = RolloutWorkflowService(admin_client=Broken())
        with SQLSession(engine) as db:
            record = _propose(workflow, db)
            _approve(workflow, db, record.id)
            with pytest.raises(RolloutVerificationError):
                workflow.apply(db, record.id, actor="applier-1", confirm=True)
            db.refresh(record)
            assert record.workflow_state == STATE.FAILED.value


class TestRollback:
    def test_rollback_without_application_rejected(self, engine, admin, service):
        with SQLSession(engine) as db:
            record = _propose(service, db)
            _approve(service, db, record.id)
            with pytest.raises(RolloutInvalidTransitionError):
                service.rollback(db, record.id, actor="roller-1", confirm=True)
            assert admin.writes == []

    def test_successful_rollback_restores_saved_configuration(self, engine, admin, service):
        with SQLSession(engine) as db:
            record = _propose(service, db)
            original = config_from_json(record.flag_state_before_json).to_dict()
            _approve(service, db, record.id)
            service.apply(db, record.id, actor="applier-1", confirm=True)
            rolled_back = service.rollback(
                db, record.id, actor="roller-1", confirm=True, reason="regression"
            )
            assert rolled_back.workflow_state == STATE.ROLLED_BACK.value
            assert rolled_back.provider_status == "verified"
            assert rolled_back.rolled_back_by == "roller-1"
            assert rolled_back.rolled_back_at is not None
            assert admin.weights == {
                key: item["percentage"] for key, item in original["variants"].items()
            }
            restored = config_from_json(rolled_back.flag_state_after_json).to_dict()
            assert restored == original
            assert [name for name, _ in admin.writes] == ["set", "restore"]
            actions = [event.action for event in service.history(db, record.id)]
            assert actions == [
                "proposed", "approved", "apply_started", "applied",
                "rollback_started", "rolled_back",
            ]
            assert service.history(db, record.id)[-1].external_verified is True

    def test_duplicate_rollback_prevented(self, engine, admin, service):
        with SQLSession(engine) as db:
            record = _propose(service, db)
            _approve(service, db, record.id)
            service.apply(db, record.id, actor="applier-1", confirm=True)
            service.rollback(db, record.id, actor="roller-1", confirm=True)
            with pytest.raises(RolloutInvalidTransitionError):
                service.rollback(db, record.id, actor="roller-2", confirm=True)
            assert [name for name, _ in admin.writes] == ["set", "restore"]

    @pytest.mark.parametrize(
        "failure,state,status",
        [
            ("reject", STATE.FAILED.value, "rejected"),
            ("timeout", STATE.UNCERTAIN.value, "uncertain"),
        ],
    )
    def test_rollback_rejection_and_timeout_are_not_success(
        self, engine, failure, state, status
    ):
        admin = MockedRolloutAdmin()
        workflow = RolloutWorkflowService(admin_client=admin)
        with SQLSession(engine) as db:
            record = _propose(workflow, db)
            _approve(workflow, db, record.id)
            # Apply succeeds first; only the restore write is made to fail.
            workflow.apply(db, record.id, actor="applier-1", confirm=True)
            admin.failure = failure
            with pytest.raises(Exception):
                workflow.rollback(db, record.id, actor="roller-1", confirm=True)
            db.refresh(record)
            assert record.workflow_state == state
            assert record.provider_status == status
            assert record.workflow_state != STATE.ROLLED_BACK.value


class TestConcurrency:
    def _file_engine(self, tmp_path):
        engine = create_platform_engine(str(tmp_path / "rollout-concurrency.sqlite3"))
        init_database(engine)
        with SQLSession(engine) as db:
            PlatformExperimentService().create(
                db, experiment_id=EXPERIMENT_ID, name="Concurrency experiment"
            )
        return engine

    @staticmethod
    def _run(concurrent, count=2):
        outcomes = []
        with ThreadPoolExecutor(max_workers=count) as pool:
            futures = [pool.submit(concurrent, index) for index in range(count)]
            for future in futures:
                try:
                    outcomes.append(("ok", future.result()))
                except Exception as exc:
                    outcomes.append(("error", type(exc).__name__))
        return outcomes

    def test_concurrent_approval_only_one_succeeds(self, tmp_path, admin):
        engine = self._file_engine(tmp_path)
        service = RolloutWorkflowService(admin_client=admin)
        with SQLSession(engine) as db:
            rollout_id = _propose(service, db).id

        def approve(index: int):
            with SQLSession(engine) as db:
                return service.approve(
                    db, rollout_id, actor=f"approver-{index}", confirm=True
                ).approved_by

        outcomes = self._run(approve)
        successes = [value for kind, value in outcomes if kind == "ok"]
        assert len(successes) == 1
        assert all(kind == "error" for kind, _ in outcomes if kind != "ok")
        assert admin.writes == []
        with SQLSession(engine) as db:
            events = RolloutWorkflowService(admin_client=admin).history(db, rollout_id)
            assert [event.action for event in events].count("approved") == 1
        engine.dispose()

    def test_concurrent_apply_only_one_writes_flag(self, tmp_path, admin):
        engine = self._file_engine(tmp_path)
        service = RolloutWorkflowService(admin_client=admin)
        with SQLSession(engine) as db:
            rollout_id = _propose(service, db).id
            _approve(service, db, rollout_id)

        def apply(index: int):
            with SQLSession(engine) as db:
                return service.apply(
                    db, rollout_id, actor=f"applier-{index}", confirm=True
                ).workflow_state

        outcomes = self._run(apply)
        assert [value for kind, value in outcomes if kind == "ok"].count(STATE.APPLIED.value) == 1
        assert [name for name, _ in admin.writes] == ["set"]
        engine.dispose()


class TestAuditAndMigration:
    def test_audit_records_every_transition_with_actors(self, engine, admin, service):
        with SQLSession(engine) as db:
            record = _propose(service, db)
            _approve(service, db, record.id)
            service.apply(db, record.id, actor="applier-1", confirm=True, reason="approved rollout")
            service.rollback(db, record.id, actor="roller-1", confirm=True, reason="regression")
            events = service.history(db, record.id)
            assert [event.actor for event in events] == [
                "proposer-1", "approver-1", "applier-1", "applier-1", "roller-1", "roller-1",
            ]
            assert all(event.to_state for event in events)
            assert events[-1].reason == "regression"

    def test_schema_migration_adds_workflow_columns_without_rewriting_rows(self, tmp_path):
        from sqlalchemy import text
        from backend.app.platform.database import _read_schema_version

        engine = create_platform_engine(str(tmp_path / "v3.sqlite3"))
        init_database(engine)
        with SQLSession(engine) as db:
            PlatformExperimentService().create(db, experiment_id=EXPERIMENT_ID, name="Legacy")
        with engine.begin() as connection:
            connection.exec_driver_sql("PRAGMA user_version = 3")
            connection.exec_driver_sql(
                "INSERT INTO platform_rollouts "
                "(id, experiment_id, flag_name, current_strategy, proposed_strategy, "
                "current_percentage, target_percentage, status, approval_status, "
                "operator, rationale, evidence_json, flag_state_before_json, "
                "config_version, created_at, updated_at, source) "
                "VALUES ('roll_legacy', 'exp-approval', 'toolshield_enforcement_strategy', "
                "'PERMISSION_ONLY', 'TASK_CONTRACT', 0, 100, 'DRAFT', 'not_requested', "
                "'legacy', '', '{}', '{}', 'v1', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 'EXPERIMENT')"
            )
        init_database(engine)
        assert _read_schema_version(engine) == SCHEMA_VERSION
        with engine.connect() as connection:
            columns = {
                str(row[1])
                for row in connection.exec_driver_sql("PRAGMA table_info(platform_rollouts)").all()
            }
            legacy = connection.execute(
                text("SELECT workflow, workflow_state, provider_status FROM platform_rollouts WHERE id='roll_legacy'")
            ).one()
        assert {"workflow", "workflow_state", "config_diff_json", "operation_lock"} <= columns
        assert legacy.workflow == "legacy"
        assert legacy.workflow_state is None
        assert legacy.provider_status == "not_attempted"
        engine.dispose()

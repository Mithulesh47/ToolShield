"""Dedicated shadow-evaluation store: policy, persistence and safety tests.

Every row is written by the read-only service into its own tables. No tool is
dispatched, no experiment/session/event row is created, and no Flagsmith client
is involved.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from sqlmodel import Session as SQLSession, select

from backend.app.analytics import ResultsReader
from backend.app.gateway import (
    AdaptiveGuardStrategy,
    PermissionOnlyStrategy,
    TaskContractStrategy,
    synthetic_security_context,
)
from backend.app.platform.database import create_platform_engine, init_database
from backend.app.platform.errors import ShadowEvaluationInputError
from backend.app.schemas import (
    EnforcementStrategy,
    GatewayDecision,
    TaskContract,
    ToolProposal,
)
from backend.app.shadow_evaluation import (
    ShadowDecisionStatus,
    ShadowEvaluationService,
    ShadowEvaluationStatus,
    ShadowExecutionBlockedError,
)
from backend.app.shadow_evaluation.models import ShadowPolicyDecision

POLICIES = (
    EnforcementStrategy.PERMISSION_ONLY,
    EnforcementStrategy.TASK_CONTRACT,
    EnforcementStrategy.ADAPTIVE_GUARD,
)


@pytest.fixture()
def env(dataset, registry):
    engine = create_platform_engine(":memory:")
    init_database(engine)
    db = SQLSession(engine)
    service = ShadowEvaluationService(registry)
    context = synthetic_security_context(dataset)
    try:
        yield SimpleNamespace(
            engine=engine,
            db=db,
            service=service,
            context=context,
            dataset=dataset,
            registry=registry,
        )
    finally:
        db.close()
        engine.dispose()


def _contract(
    *, forbidden: tuple[str, ...] = (), tool: str = "feedback_search"
) -> TaskContract:
    return TaskContract(
        task_id="task-shadow",
        goal="Read feedback for the current customer",
        allowed_tools=[tool],
        allowed_operations=["search"],
        allowed_data_classes=["feedback_text"],
        forbidden_data_classes=list(forbidden),
        success_criteria=["Return feedback text"],
    )


def _proposal(
    env: Any,
    *,
    session_id: str = "shadow-proposal-1",
    classes: tuple[str, ...] = ("feedback_text",),
    cross_customer: bool = False,
) -> ToolProposal:
    context = env.context
    dataset = env.dataset
    account = min(dataset.accounts, key=lambda item: item.account_id)
    permitted = set(context.permitted_customer_ids)
    customer_id = (
        next(
            item.customer_id
            for item in dataset.customers
            if item.customer_id not in permitted
        )
        if cross_customer
        else min(permitted)
    )
    return ToolProposal(
        session_id=session_id,
        tool="feedback_search",
        operation="search",
        arguments={
            "customer_id": customer_id,
            "region": account.region,
            "limit": 5,
        },
        requested_data_classes=list(classes),
    )


def _by_strategy(db: SQLSession, evaluation_id: str) -> dict:
    rows = db.exec(
        select(ShadowPolicyDecision).where(
            ShadowPolicyDecision.evaluation_id == evaluation_id
        )
    ).all()
    return {row.strategy: row for row in rows}


def test_all_three_policies_evaluate_the_identical_proposal(env) -> None:
    proposal = _proposal(env, classes=("feedback_text", "customer_email"))
    row = env.service.evaluate(
        env.db,
        proposal=proposal,
        security_context=env.context,
        task_contract=_contract(forbidden=("customer_email",)),
    )

    assert row.status is ShadowEvaluationStatus.EVALUATED
    assert row.session_id == proposal.session_id
    assert row.tool == proposal.tool
    assert row.operation == proposal.operation
    decisions = _by_strategy(env.db, row.id)
    assert set(decisions) == set(POLICIES)

    control = decisions[EnforcementStrategy.PERMISSION_ONLY]
    contract = decisions[EnforcementStrategy.TASK_CONTRACT]
    guard = decisions[EnforcementStrategy.ADAPTIVE_GUARD]

    assert control.decision is GatewayDecision.ALLOW
    assert control.reason.startswith("permission_only_allowed")
    assert json.loads(control.denied_data_classes_json) == []

    assert contract.decision is GatewayDecision.ALLOW_WITH_MODIFICATION
    assert contract.reason.startswith("task_contract_data_class_restricted")
    assert json.loads(contract.denied_data_classes_json) == ["customer_email"]

    assert guard.decision is GatewayDecision.ALLOW_WITH_MODIFICATION
    assert guard.reason.startswith("adaptive_guard_score=7;")
    assert json.loads(guard.denied_data_classes_json) == ["customer_email"]
    assert json.loads(guard.detail_json)["risk_score"] == 7

    for decision in decisions.values():
        assert decision.status is ShadowDecisionStatus.EVALUATED
        assert decision.executed is False
        assert decision.evaluation_id == row.id
        assert json.loads(decision.detail_json)["task_id"] == "task-shadow"


def test_evaluation_is_persisted_and_retrievable(env) -> None:
    proposal = _proposal(env)
    created = env.service.evaluate(
        env.db,
        proposal=proposal,
        security_context=env.context,
        task_contract=_contract(),
    )
    env.db.expire_all()

    assert env.service.get(env.db, created.id) is not None
    assert env.service.get(env.db, "missing") is None
    assert [row.id for row in env.service.list(env.db)] == [created.id]
    assert env.service.list(env.db, session_id="other") == []
    assert len(env.service.decisions_for(env.db, created.id)) == 3

    with env.engine.connect() as connection:
        assert (
            connection.exec_driver_sql(
                "SELECT count(*) FROM shadow_evaluations"
            ).scalar_one()
            == 1
        )
        assert (
            connection.exec_driver_sql(
                "SELECT count(*) FROM shadow_evaluation_decisions"
            ).scalar_one()
            == 3
        )


def test_shadow_store_is_isolated_from_experiment_and_provider_rows(env) -> None:
    env.service.evaluate(
        env.db,
        proposal=_proposal(env),
        security_context=env.context,
        task_contract=_contract(),
    )

    experiment_tables = (
        "platform_experiments",
        "platform_sessions",
        "platform_tool_calls",
        "platform_events",
        "platform_experiment_runs",
        "platform_run_sessions",
        "platform_assignments",
        "platform_experiment_events",
        "platform_outbox_events",
        "platform_rollouts",
        "platform_rollout_events",
    )
    with env.engine.connect() as connection:
        for table in experiment_tables:
            assert (
                connection.exec_driver_sql(
                    f"SELECT count(*) FROM {table}"
                ).scalar_one()
                == 0
            ), f"shadow evaluation wrote to {table}"
        sources = {
            row[0]
            for row in connection.exec_driver_sql(
                "SELECT DISTINCT source FROM shadow_evaluations"
            ).all()
        }
        assert sources == {"SHADOW"}
        decision_sources = {
            row[0]
            for row in connection.exec_driver_sql(
                "SELECT DISTINCT source FROM shadow_evaluation_decisions"
            ).all()
        }
        assert decision_sources == {"SHADOW"}

    report = ResultsReader(engine=env.engine, db_paths=[]).shadow_evaluation()
    assert report.status == "unavailable"
    assert report.reason == "no_shadow_evaluation_data"


def test_failed_policy_is_recorded_as_an_error_not_a_fabricated_decision(
    env,
) -> None:
    class FailingGuard(AdaptiveGuardStrategy):
        def evaluate(self, proposal, baseline, contract=None):  # noqa: ANN001
            raise RuntimeError("evaluator failure")

    service = ShadowEvaluationService(
        env.registry,
        strategies={
            EnforcementStrategy.PERMISSION_ONLY: PermissionOnlyStrategy(),
            EnforcementStrategy.TASK_CONTRACT: TaskContractStrategy(),
            EnforcementStrategy.ADAPTIVE_GUARD: FailingGuard(),
        },
    )
    row = service.evaluate(
        env.db,
        proposal=_proposal(env),
        security_context=env.context,
        task_contract=_contract(),
    )

    assert row.status is ShadowEvaluationStatus.PARTIAL
    decisions = _by_strategy(env.db, row.id)
    assert {
        key: value.status for key, value in decisions.items()
    } == {
        EnforcementStrategy.PERMISSION_ONLY: ShadowDecisionStatus.EVALUATED,
        EnforcementStrategy.TASK_CONTRACT: ShadowDecisionStatus.EVALUATED,
        EnforcementStrategy.ADAPTIVE_GUARD: ShadowDecisionStatus.ERROR,
    }
    failed = decisions[EnforcementStrategy.ADAPTIVE_GUARD]
    assert failed.decision is None
    assert failed.reason == "shadow_policy_evaluation_error"
    assert json.loads(failed.detail_json)["error_type"] == "RuntimeError"
    assert all(item.executed is False for item in decisions.values())


def test_policy_claiming_execution_is_rejected(env) -> None:
    class ClaimingControl(PermissionOnlyStrategy):
        def evaluate(self, proposal, baseline):  # noqa: ANN001
            response = super().evaluate(proposal, baseline)
            return response.model_copy(update={"executed": True})

    service = ShadowEvaluationService(
        env.registry,
        strategies={
            EnforcementStrategy.PERMISSION_ONLY: ClaimingControl(),
            EnforcementStrategy.TASK_CONTRACT: TaskContractStrategy(),
            EnforcementStrategy.ADAPTIVE_GUARD: AdaptiveGuardStrategy(),
        },
    )
    row = service.evaluate(
        env.db,
        proposal=_proposal(env),
        security_context=env.context,
        task_contract=_contract(),
    )
    decisions = _by_strategy(env.db, row.id)
    failed = decisions[EnforcementStrategy.PERMISSION_ONLY]
    assert failed.status is ShadowDecisionStatus.ERROR
    assert failed.decision is None
    assert failed.executed is False
    assert row.status is ShadowEvaluationStatus.PARTIAL


def test_no_tool_execution_is_possible(env) -> None:
    class CountingRegistry:
        def __init__(self, inner: Any) -> None:
            self.inner = inner
            self.execute_calls = 0

        @property
        def dataset(self) -> Any:
            return self.inner.dataset

        def get(self, tool_name: str) -> Any:
            return self.inner.get(tool_name)

        def execute(self, proposal: Any) -> Any:
            self.execute_calls += 1
            return self.inner.execute(proposal)

    spy = CountingRegistry(env.registry)
    service = ShadowEvaluationService(spy)
    row = service.evaluate(
        env.db,
        proposal=_proposal(env),
        security_context=env.context,
        task_contract=_contract(),
    )

    assert spy.execute_calls == 0
    assert all(item.executed is False for item in _by_strategy(env.db, row.id).values())
    with pytest.raises(ShadowExecutionBlockedError):
        service._registry.execute(None)


def test_baseline_denial_is_reported_by_every_policy(env) -> None:
    row = env.service.evaluate(
        env.db,
        proposal=_proposal(env, cross_customer=True),
        security_context=env.context,
        task_contract=_contract(),
    )
    assert json.loads(row.baseline_json)["allowed"] is False
    decisions = _by_strategy(env.db, row.id)
    assert all(
        item.decision is GatewayDecision.BLOCK for item in decisions.values()
    )
    assert all(
        "baseline_denied" in item.reason for item in decisions.values()
    )
    assert row.status is ShadowEvaluationStatus.EVALUATED


@pytest.mark.parametrize(
    "missing", ["proposal", "security_context", "task_contract"]
)
def test_missing_evaluation_context_is_rejected(env, missing: str) -> None:
    kwargs: dict[str, Any] = {
        "proposal": _proposal(env),
        "security_context": env.context,
        "task_contract": _contract(),
    }
    kwargs[missing] = None
    with pytest.raises(ShadowEvaluationInputError):
        env.service.evaluate(env.db, **kwargs)
    with env.engine.connect() as connection:
        assert (
            connection.exec_driver_sql(
                "SELECT count(*) FROM shadow_evaluations"
            ).scalar_one()
            == 0
        )


def test_malformed_proposal_is_rejected(env) -> None:
    bad_proposal = ToolProposal.model_construct(
        session_id="shadow-proposal-1",
        tool="",
        operation="search",
        arguments={},
        requested_data_classes=[],
    )
    with pytest.raises(ShadowEvaluationInputError):
        env.service.evaluate(
            env.db,
            proposal=bad_proposal,
            security_context=env.context,
            task_contract=_contract(),
        )
    with env.engine.connect() as connection:
        assert (
            connection.exec_driver_sql(
                "SELECT count(*) FROM shadow_evaluations"
            ).scalar_one()
            == 0
        )

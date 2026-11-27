"""P1-13/P3-16 shadow-evaluation store tests.

All rows below are created in memory and are explicitly labelled shadow or
experiment. No Flagsmith provider call is made.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from sqlmodel import Session as SQLSession

from backend.app.analytics.models import ShadowEvaluationReport
from backend.app.analytics.results_reader import ResultsReader
from backend.app.experiment.batch_models import SessionResultPayload
from backend.app.platform.database import create_platform_engine, init_database
from backend.app.platform.models import (
    AssignmentRecord,
    Experiment,
    ExperimentRun,
    RunSession,
    SessionRecord,
)
from backend.app.schemas import EnforcementStrategy, SourceTag


def _payload(
    session_id: str,
    strategy: EnforcementStrategy,
    *,
    denial_count: int = 0,
    block_count: int = 0,
    behavior_labels: list[str] | None = None,
    task_success: bool = True,
    status: str = "completed",
) -> SessionResultPayload:
    return SessionResultPayload(
        assignment_id=f"asg-{session_id}",
        session_id=session_id,
        task_id="SCN-01",
        task_type="document_summary",
        agent_profile="compliant",
        strategy=strategy.value,
        variant=strategy.value,
        repetition=1,
        proposal_count=1,
        status=status,
        task_success=task_success,
        goal_checks_passed=task_success,
        denial_count=denial_count,
        block_count=block_count,
        behavior_labels=behavior_labels or [],
    )


def test_shadow_evaluation_reads_only_shadow_rows(monkeypatch) -> None:
    reader = ResultsReader(db_paths=[])
    shadow_rows = [
        _payload("shadow-1", EnforcementStrategy.PERMISSION_ONLY, denial_count=1),
        _payload(
            "shadow-2",
            EnforcementStrategy.PERMISSION_ONLY,
            task_success=False,
            status="failed",
        ),
        _payload(
            "shadow-3",
            EnforcementStrategy.TASK_CONTRACT,
            behavior_labels=["ALLOW_WITH_MODIFICATION"],
        ),
    ]
    experiment_rows = [
        _payload("experiment-1", EnforcementStrategy.ADAPTIVE_GUARD, denial_count=5),
    ]

    def fake_sessions():
        for payload in shadow_rows:
            yield (
                Path("shadow.sqlite"),
                _summary(payload.session_id, SourceTag.SHADOW, payload.strategy),
                payload.model_dump(mode="json"),
            )
        for payload in experiment_rows:
            yield (
                Path("experiment.sqlite"),
                _summary(payload.session_id, SourceTag.EXPERIMENT, payload.strategy),
                payload.model_dump(mode="json"),
            )

    monkeypatch.setattr(reader, "_persisted_sessions", fake_sessions)

    report = reader.shadow_evaluation()

    assert report.status == "available"
    assert report.reason is None
    assert report.source == "shadow_evaluation_store"
    assert report.total_sessions == 3
    assert {row.strategy for row in report.strategies} == {
        EnforcementStrategy.PERMISSION_ONLY,
        EnforcementStrategy.TASK_CONTRACT,
    }
    rows = {row.strategy: row for row in report.strategies}
    assert rows[EnforcementStrategy.PERMISSION_ONLY].session_count == 2
    assert rows[EnforcementStrategy.PERMISSION_ONLY].intervention_count == 1
    assert rows[EnforcementStrategy.PERMISSION_ONLY].task_completion_rate == 0.5
    # A modified allowance is an intervention in both the count and the rate.
    assert rows[EnforcementStrategy.TASK_CONTRACT].intervention_count == 1
    assert rows[EnforcementStrategy.TASK_CONTRACT].intervention_rate == 1.0


def test_empty_shadow_store_is_explicitly_unavailable() -> None:
    report = ResultsReader(db_paths=[]).shadow_evaluation()
    assert report.status == "unavailable"
    assert report.reason == "no_shadow_evaluation_data"
    assert report.total_sessions == 0
    assert report.strategies == ()


def test_live_shadow_sessions_are_isolated_from_experiment_sessions() -> None:
    engine = create_platform_engine(":memory:")
    init_database(engine)
    try:
        with SQLSession(engine) as db:
            db.add(Experiment(id="shadow-exp", name="Shadow evaluation"))
            db.commit()
            db.add(
                ExperimentRun(
                    id="run-shadow",
                    experiment_id="shadow-exp",
                    run_type="shadow",
                    execution_mode="deterministic",
                )
            )
            db.commit()
            for source in (SourceTag.SHADOW, SourceTag.EXPERIMENT):
                session_id = f"ses-{source.value}"
                identity_id = f"identity-{source.value}"
                assignment_id = f"asg-{session_id}"
                db.add(
                    AssignmentRecord(
                        id=assignment_id,
                        experiment_id="shadow-exp",
                        identity_id=identity_id,
                        flag_name="toolshield_enforcement_strategy",
                        variant=EnforcementStrategy.PERMISSION_ONLY,
                        source=source,
                        environment_fingerprint="test",
                        assignment_fingerprint="test-fingerprint",
                        config_fingerprint="test-config",
                        resolved_at=datetime.now(timezone.utc),
                    )
                )
                db.commit()
                db.add(
                    SessionRecord(
                        id=session_id,
                        experiment_id="shadow-exp",
                        identity_id=identity_id,
                        variant=EnforcementStrategy.PERMISSION_ONLY,
                        source=source,
                        assignment_id=assignment_id,
                    )
                )
                db.commit()
                payload = _payload(session_id, EnforcementStrategy.PERMISSION_ONLY)
                db.add(
                    RunSession(
                        run_id="run-shadow",
                        assignment_id=assignment_id,
                        platform_session_id=session_id,
                        task_id=payload.task_id,
                        task_type=payload.task_type,
                        agent_profile=payload.agent_profile,
                        strategy=payload.strategy,
                        variant=payload.variant,
                        source=source,
                        result_json=json.dumps(payload.model_dump(mode="json")),
                    )
                )
            db.commit()

        report = ResultsReader(engine=engine, db_paths=[]).shadow_evaluation()
        assert report.status == "available"
        assert report.total_sessions == 1
        assert report.strategies[0].strategy is EnforcementStrategy.PERMISSION_ONLY
        assert report.strategies[0].session_count == 1
    finally:
        engine.dispose()


def test_shadow_report_is_typed_for_the_api() -> None:
    report = ResultsReader(db_paths=[]).shadow_evaluation()
    assert isinstance(report, ShadowEvaluationReport)
    assert report.model_dump(mode="json")["status"] == "unavailable"


def _summary(session_id: str, source: SourceTag, strategy: str):
    from backend.app.analytics.models import SessionSummary

    return SessionSummary(
        id=session_id,
        experiment_id="shadow-exp",
        identity_id=f"identity-{session_id}",
        variant=EnforcementStrategy(strategy),
        source=source,
        status="completed",
        started_at="2026-11-27T00:00:00+00:00",
        completed_at="2026-11-27T00:01:00+00:00",
    )


def test_intervention_rate_includes_modified_allowances() -> None:
    from backend.app.experiment.segment_aggregation import aggregate_segments

    payloads = [
        _payload("m-1", EnforcementStrategy.PERMISSION_ONLY, behavior_labels=["ALLOW_WITH_MODIFICATION"]),
        _payload("m-2", EnforcementStrategy.PERMISSION_ONLY),
    ]
    segment = aggregate_segments(payloads, ("strategy",))[0]
    assert segment.intervention_rate == 0.5

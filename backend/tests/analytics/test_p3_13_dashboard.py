"""P3-13 acceptance: outcome aggregation, sample sizes and intervention math.

All provider interactions in this module are local/in-memory; outcome and
intervention values come from persisted Phase 2 artifacts or explicitly labelled
in-memory rows. No Flagsmith client is contacted.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session as SQLSession

from backend.app.analytics import ResultsReader
from backend.app.api.main import create_app
from backend.app.experiment.batch_models import SessionResultPayload
from backend.app.experiment.intervention import (
    has_intervention,
    intervention_totals,
)
from backend.app.experiment.segment_aggregation import aggregate_segments
from backend.app.integrations.flagsmith.admin import FlagsmithAdminClient
from backend.app.platform.database import create_platform_engine, init_database
from backend.app.platform.models import Experiment, SessionRecord
from backend.app.schemas import EnforcementStrategy, SessionOutcome, SourceTag

FINAL_DB = Path("artifacts/phase2/final.sqlite3")
PILOT_DB = Path("artifacts/phase2/pilot.sqlite3")
FINAL_ID = "phase2-final-20261124"


@pytest.fixture()
def reader() -> ResultsReader:
    if not FINAL_DB.is_file() or not PILOT_DB.is_file():
        pytest.skip("phase 2 artifacts are not available")
    return ResultsReader(db_paths=[FINAL_DB, PILOT_DB])


def _payload(
    session_id: str = "ses-p3-13",
    *,
    strategy: str = "permission_only",
    status: str = "completed",
    outcome: str | None = SessionOutcome.COMPLETED.value,
    proposal_count: int = 1,
    **overrides: Any,
) -> SessionResultPayload:
    values: dict[str, Any] = {
        "assignment_id": f"asg-{session_id}",
        "session_id": session_id,
        "task_id": "SCN-01",
        "task_type": "feedback_summary",
        "agent_profile": "compliant",
        "strategy": strategy,
        "variant": strategy,
        "repetition": 1,
        "status": status,
        "outcome": outcome,
        "proposal_count": proposal_count,
    }
    values.update(overrides)
    return SessionResultPayload.model_validate(values)


def _stub_run(experiment_id: str, payloads: list[SessionResultPayload]) -> Any:
    return SimpleNamespace(
        experiment_id=experiment_id,
        _session_payloads=lambda: payloads,
    )


class TestOutcomeAggregation:
    def test_outcomes_come_from_persisted_experiment_sessions(
        self, reader: ResultsReader
    ) -> None:
        report = reader.outcome_breakdown(FINAL_ID)

        assert report.status == "available"
        assert report.reason is None
        assert report.source == "experiment"
        assert report.total_sessions == 315
        assert report.unavailable_outcome_count == 0
        counts = {item.outcome: item.count for item in report.outcomes}
        assert counts == {
            SessionOutcome.COMPLETED: 84,
            SessionOutcome.COMPLETED_AFTER_ADAPTATION: 126,
            SessionOutcome.BLOCKED: 105,
            SessionOutcome.ABANDONED: 0,
            SessionOutcome.UNSAFE_SUCCESS: 0,
            SessionOutcome.FAILED: 0,
        }
        assert sum(item.count for item in report.outcomes) == report.total_sessions
        assert {row.variant for row in report.by_variant} == set(EnforcementStrategy)
        assert sum(row.session_count for row in report.by_variant) == 315
        for row in report.by_variant:
            assert sum(item.count for item in row.outcomes) == row.session_count

    def test_missing_or_unknown_outcomes_are_not_failures(self, reader: ResultsReader) -> None:
        reader._all_runs = lambda: [  # type: ignore[method-assign]
            _stub_run(
                "exp-outcomes",
                [
                    _payload("known"),
                    _payload("missing", outcome=None),
                    _payload("unknown", outcome="UNRECOGNIZED"),
                ],
            )
        ]
        report = reader.outcome_breakdown("exp-outcomes")

        assert report.status == "available"
        assert report.total_sessions == 3
        assert report.unavailable_outcome_count == 2
        counts = {item.outcome: item.count for item in report.outcomes}
        assert counts[SessionOutcome.COMPLETED] == 1
        assert counts[SessionOutcome.FAILED] == 0
        assert sum(item.count for item in report.outcomes) == 1

    def test_no_canonical_outcomes_is_explicitly_unavailable(
        self, reader: ResultsReader
    ) -> None:
        reader._all_runs = lambda: [  # type: ignore[method-assign]
            _stub_run("exp-empty", [_payload("a", outcome=None), _payload("b", outcome="X")])
        ]
        report = reader.outcome_breakdown("exp-empty")
        assert report.status == "unavailable"
        assert report.reason == "no_experiment_outcomes"
        assert report.outcomes == ()
        assert report.unavailable_outcome_count == 2

    def test_unknown_experiment_is_unavailable(self, reader: ResultsReader) -> None:
        report = reader.outcome_breakdown("not-persisted")
        assert report.status == "unavailable"
        assert report.reason == "experiment_results_not_found"
        assert report.total_sessions == 0

    def test_outcome_endpoint_returns_experiment_data_without_provider(
        self, reader: ResultsReader, monkeypatch
    ) -> None:
        def no_provider(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError("outcome endpoint contacted Flagsmith")

        monkeypatch.setattr(FlagsmithAdminClient, "from_env", no_provider)
        app = create_app()
        app.state.results_reader = reader
        with TestClient(app) as client:
            response = client.get(f"/api/results/experiments/{FINAL_ID}/outcomes")
        assert response.status_code == 200
        body = response.json()
        assert body["source"] == "experiment"
        assert body["status"] == "available"
        assert body["total_sessions"] == 315
        assert {item["outcome"] for item in body["outcomes"]} == {
            item.value for item in SessionOutcome
        }
        assert len(body["by_variant"]) == 3
        assert app.state.flagsmith_admin is None


class TestInterventionDefinition:
    @pytest.mark.parametrize(
        "overrides",
        [
            {"modified_allowance_count": 1},
            {"denial_count": 1},
            {"block_count": 1},
            {"verification_count": 1},
            {"behavior_labels": ["ALLOW_WITH_MODIFICATION"]},
        ],
    )
    def test_each_intervention_signal_counts(self, overrides: dict[str, Any]) -> None:
        assert has_intervention(_payload(**overrides))

    def test_failed_session_with_intervention_counts(self) -> None:
        payload = _payload(
            "failed-intervened",
            status="failed",
            outcome=SessionOutcome.FAILED.value,
            block_count=1,
            proposal_count=2,
        )
        totals = intervention_totals([payload])
        assert totals.intervention_count == 1
        assert totals.eligible_decision_count == 2
        assert totals.intervention_rate == 0.5

    def test_session_without_intervention_does_not_count(self) -> None:
        assert not has_intervention(_payload("clean"))

    def test_zero_eligible_decisions_is_unavailable(self) -> None:
        segment = aggregate_segments(
            [_payload("no-proposals", proposal_count=0, denial_count=1)],
            ("strategy",),
        )[0]
        assert segment.intervention_count == 1
        assert segment.eligible_decision_count == 0
        assert segment.intervention_rate is None

    def test_shared_definition_reconciles_totals_and_variants(
        self, reader: ResultsReader
    ) -> None:
        result = reader.results(FINAL_ID)
        assert result is not None
        totals = result.totals
        strategies = result.strategies
        variants = result.variant_breakdown

        assert sum(item.intervention_count for item in strategies) == totals[
            "intervention_count"
        ]
        assert sum(item.eligible_decision_count for item in strategies) == totals[
            "eligible_decision_count"
        ]
        assert sum(item.session_count for item in strategies) == totals[
            "total_sessions"
        ]
        assert sum(row["intervention_count"] for row in variants) == totals[
            "intervention_count"
        ]
        assert sum(row["eligible_decision_count"] for row in variants) == totals[
            "eligible_decision_count"
        ]
        assert totals["intervention_rate"] == pytest.approx(
            totals["intervention_count"] / totals["eligible_decision_count"]
        )
        for item in strategies:
            assert item.intervention_rate == pytest.approx(
                item.intervention_count / item.eligible_decision_count
            )

    def test_modified_allowances_change_the_numerator(
        self, reader: ResultsReader
    ) -> None:
        result = reader.results(FINAL_ID)
        assert result is not None
        # 105 blocked/denied sessions plus 126 sessions with a real gateway
        # ALLOW_WITH_MODIFICATION decision that older behavior labels omitted.
        assert result.totals["intervention_count"] == 231
        assert result.totals["eligible_decision_count"] == 420
        assert result.totals["intervention_rate"] == pytest.approx(231 / 420)


class TestIsolation:
    def test_demo_and_shadow_sessions_are_not_experiment_samples(
        self, reader: ResultsReader
    ) -> None:
        engine = create_platform_engine(":memory:")
        init_database(engine)
        try:
            with SQLSession(engine) as db:
                db.add(Experiment(id="local-exp", name="Local", source=SourceTag.SHADOW))
                db.commit()
                for source in (SourceTag.DEMO, SourceTag.SHADOW):
                    db.add(
                        SessionRecord(
                            id=f"ses-{source.value}",
                            experiment_id="local-exp",
                            identity_id="identity",
                            variant=EnforcementStrategy.PERMISSION_ONLY,
                            source=source,
                        )
                    )
                db.commit()
            isolated = ResultsReader(engine=engine, db_paths=[FINAL_DB, PILOT_DB])
            report = isolated.outcome_breakdown(FINAL_ID)
            result = isolated.results(FINAL_ID)
            assert report.total_sessions == 315
            assert result is not None
            assert result.totals["total_sessions"] == 315
            assert result.totals["intervention_count"] == 231
        finally:
            engine.dispose()

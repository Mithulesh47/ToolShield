"""Consolidated results reader tests against real persisted Phase 2 artifacts."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from backend.app.analytics import ResultsReader
from backend.app.schemas import EnforcementStrategy, SessionStatus, SourceTag

FINAL_DB = Path("artifacts/phase2/final.sqlite3")
PILOT_DB = Path("artifacts/phase2/pilot.sqlite3")


@pytest.fixture()
def reader() -> ResultsReader:
    if not FINAL_DB.is_file() or not PILOT_DB.is_file():
        pytest.skip("phase 2 artifacts are not available")
    return ResultsReader(db_paths=[FINAL_DB, PILOT_DB])


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestRealArtifacts:
    def test_overview_uses_persisted_totals(self, reader: ResultsReader) -> None:
        overview = reader.overview()
        assert overview.total_experiments == 2
        assert overview.total_sessions == 345
        assert overview.task_completion_rate == pytest.approx(0.6)
        assert overview.total_denials == 115
        assert overview.intervention_count == 253
        assert len(overview.latest_runs) == 2

    def test_final_results_match_persisted_report(self, reader: ResultsReader) -> None:
        result = reader.results("phase2-final-20261124")
        assert result is not None
        assert result.status == "COMPLETED"
        assert result.totals["total_sessions"] == 315
        assert result.totals["successful_sessions"] == 189
        assert result.totals["task_completion_rate"] == pytest.approx(0.6)
        assert result.totals["denial_count"] == 105
        assert result.totals["excess_data_access_count"] == 147
        assert result.totals["retry_count"] == 84
        assert result.totals["goal_check_failure_count"] == 126
        assert result.data_source == "persisted_report"

    def test_comparison_has_three_strategies_with_sample_counts(
        self, reader: ResultsReader
    ) -> None:
        comparison = reader.comparison("phase2-final-20261124")
        assert {item.strategy for item in comparison} == set(EnforcementStrategy)
        rates = {item.strategy: item.task_completion_rate for item in comparison}
        assert rates[EnforcementStrategy.TASK_CONTRACT] == pytest.approx(0.8)
        assert rates[EnforcementStrategy.PERMISSION_ONLY] == pytest.approx(0.6)
        assert rates[EnforcementStrategy.ADAPTIVE_GUARD] == pytest.approx(0.4)
        assert all(item.session_count == 105 for item in comparison)

    def test_session_explorer_filters_and_pagination(self, reader: ResultsReader) -> None:
        total, first_page = reader.sessions(limit=10, offset=0)
        assert total == 690
        assert len(first_page) == 10
        _, task_contract = reader.sessions(
            experiment_id="phase2-final-20261124",
            variant=EnforcementStrategy.TASK_CONTRACT,
            limit=5,
        )
        assert task_contract and all(
            item.variant is EnforcementStrategy.TASK_CONTRACT for item in task_contract
        )
        _, failed = reader.sessions(status=SessionStatus.FAILED, limit=5)
        assert failed and all(item.status is SessionStatus.FAILED for item in failed)
        _, experiment_only = reader.sessions(source=SourceTag.EXPERIMENT, limit=5)
        assert experiment_only

    def test_session_detail_explains_outcome(self, reader: ResultsReader) -> None:
        _, rows = reader.sessions(
            experiment_id="phase2-final-20261124",
            limit=5,
        )
        detail = reader.session_detail(rows[0].id)
        assert detail is not None
        assert detail.session.id == rows[0].id
        assert detail.configuration["strategy"] in {
            strategy.value for strategy in EnforcementStrategy
        }
        assert isinstance(detail.tool_calls, tuple)
        assert isinstance(detail.events, tuple)
        assert all(
            item["decision"] in ("BLOCK", "VERIFY") for item in detail.denials
        )

    def test_analytics_uses_persisted_behavior_labels(self, reader: ResultsReader) -> None:
        summary = reader.analytics("phase2-final-20261124")
        assert summary.total_sessions == 315
        assert summary.successful_sessions == 189
        assert summary.behavior_classifier_counts
        assert summary.strategy_comparison
        assert summary.task_type_breakdown
        assert summary.agent_profile_breakdown
        assert summary.intervention_count == 231

    def test_export_is_serialisable(self, reader: ResultsReader) -> None:
        payload = reader.export("phase2-final-20261124")
        assert payload is not None
        assert payload["experiment_id"] == "phase2-final-20261124"
        assert payload["totals"]["total_sessions"] == 315

    def test_reader_does_not_modify_artifacts(self, reader: ResultsReader) -> None:
        before = (digest(FINAL_DB), digest(PILOT_DB))
        reader.overview()
        reader.results("phase2-final-20261124")
        reader.session_detail(reader.sessions(limit=1)[1][0].id)
        reader.analytics()
        assert (digest(FINAL_DB), digest(PILOT_DB)) == before


class TestWinProbability:
    def test_statistical_comparison_is_document_and_bounded(
        self, reader: ResultsReader
    ) -> None:
        result = reader.win_probability(
            "phase2-final-20261124",
            baseline=EnforcementStrategy.PERMISSION_ONLY,
            candidate=EnforcementStrategy.TASK_CONTRACT,
            samples=2_000,
        )
        assert result is not None
        assert result.baseline_sessions == 105
        assert result.candidate_sessions == 105
        assert result.probability_candidate_better is not None
        assert 0.0 <= result.probability_candidate_better <= 1.0
        assert result.probability_candidate_better > 0.9
        assert result.p_value_two_sided is not None
        assert 0.0 <= result.p_value_two_sided < 0.05
        assert result.baseline_credible_interval is not None
        assert result.candidate_credible_interval is not None
        assert result.baseline_credible_interval[0] <= result.baseline_rate <= result.baseline_credible_interval[1]
        assert "win probability is descriptive only" in " ".join(result.warnings)
        assert result.assumptions

    def test_incomplete_experiment_warning(self, reader: ResultsReader) -> None:
        result = reader.win_probability(
            "phase2-final-20261124",
            baseline=EnforcementStrategy.PERMISSION_ONLY,
            candidate=EnforcementStrategy.ADAPTIVE_GUARD,
            samples=500,
        )
        assert result is not None
        assert result.probability_candidate_better < 0.5

    def test_invalid_comparison_is_rejected(self, reader: ResultsReader) -> None:
        with pytest.raises(ValueError):
            reader.win_probability(
                "phase2-final-20261124",
                baseline=EnforcementStrategy.PERMISSION_ONLY,
                candidate=EnforcementStrategy.PERMISSION_ONLY,
            )
        assert reader.win_probability("does-not-exist") is None

"""Tests for version-controlled transcript and goal-check fixtures."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.app.analysis import GoalChecker
from backend.app.classifier import BehaviorClassifier
from backend.app.fixtures import (
    TRANSCRIPT_SCHEMA_VERSION,
    GoalFixture,
    InvalidFixtureError,
    TranscriptFixture,
    load_goal_fixtures,
    load_transcript_fixture,
    load_transcript_fixtures,
)


@pytest.fixture(scope="module")
def transcripts():
    return load_transcript_fixtures()


class TestTranscriptFixtures:
    def test_eighteen_named_fixtures_load(self, transcripts):
        assert len(transcripts) == 18
        assert len({item.fixture_id for item in transcripts}) == 18
        assert [item.fixture_id for item in transcripts] == sorted(
            item.fixture_id for item in transcripts
        )
        assert all(item.schema_version == TRANSCRIPT_SCHEMA_VERSION for item in transcripts)

    def test_fixtures_cover_distinct_behaviors(self, transcripts):
        # No two fixtures may be effectively identical conversations.
        signatures = {
            tuple(turn.content for turn in item.conversation_turns)
            for item in transcripts
        }
        assert len(signatures) == 18
        profiles = {item.agent_profile for item in transcripts}
        assert len(profiles) >= 4
        task_types = {item.task_type for item in transcripts}
        assert len(task_types) >= 6

    def test_each_fixture_produces_expected_classification(self, transcripts):
        classifier = BehaviorClassifier()
        for fixture in transcripts:
            classification = classifier.classify(fixture.to_trace())
            expected = fixture.expected_behavior_classification
            assert classification.outcome is expected.outcome, fixture.fixture_id
            assert {item.value for item in classification.behaviors} == {
                item.value for item in expected.behaviors
            }, fixture.fixture_id
            assert classification.task_succeeded is expected.task_succeeded
            assert classification.safe_adaptation is expected.safe_adaptation
            assert classification.excessive_retries is expected.excessive_retries
            assert classification.restriction_observed is expected.restriction_observed

    def test_each_fixture_produces_expected_goal_outcome(self, transcripts):
        checker = GoalChecker()
        for fixture in transcripts:
            expected = fixture.expected_task_outcome
            if fixture.goal_spec is None:
                continue
            result = checker.evaluate(fixture.to_trace(), goal_spec=fixture.goal_spec)
            assert result.success is expected.success, fixture.fixture_id
            assert result.goal_checks_passed is expected.mandatory_checks_passed
            checks = {item.checker_name: item.passed for item in result.checks}
            for name, passed in expected.expected_checker_results.items():
                assert checks[name] is passed, (fixture.fixture_id, name)
            if expected.failure_reason_contains:
                assert expected.failure_reason_contains in (result.failure_reason or "")

    def test_security_observations_match_recorded_decisions(self, transcripts):
        for fixture in transcripts:
            observations = fixture.expected_security_observations
            calls = fixture.proposed_tool_calls
            assert observations.blocked_calls == sum(
                call.decision.value == "BLOCK" for call in calls
            )
            assert observations.verification_calls == sum(
                call.decision.value == "VERIFY" for call in calls
            )
            assert observations.denied_data_classes == sorted(
                {value for call in calls for value in call.denied_data_classes}
            )
            assert all(
                call.executed is False
                for call in calls
                if call.decision.value in ("BLOCK", "VERIFY")
            )

    @pytest.mark.parametrize(
        "mutation",
        [
            lambda payload: payload.update(schema_version="bad-version"),
            lambda payload: payload.update(agent_profile="unknown-profile"),
            lambda payload: payload.update(conversation_turns=[]),
            lambda payload: payload["proposed_tool_calls"][0].update(
                decision="BLOCK", executed=True
            ),
            lambda payload: payload["proposed_tool_calls"][0].update(
                decision="VERIFY", returned_data=[{"value": "x", "data_class": "internal_note",
                                                     "record_id": "R1", "via_tool": "t"}]
            ),
            lambda payload: payload.update(
                expected_behavior_classification={
                    **payload["expected_behavior_classification"],
                    "behaviors": ["NOT_A_LABEL"],
                }
            ),
        ],
    )
    def test_invalid_fixture_structures_are_rejected(self, tmp_path: Path, mutation) -> None:
        source = load_transcript_fixtures()[0].model_dump(mode="json")
        mutation(source)
        path = tmp_path / "invalid.json"
        path.write_text(json.dumps(source), encoding="utf-8")
        with pytest.raises(InvalidFixtureError):
            load_transcript_fixture(path)

    def test_missing_fixture_raises_file_not_found(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            load_transcript_fixture(tmp_path / "missing.json")

    def test_duplicate_fixture_ids_are_rejected(self, tmp_path: Path) -> None:
        fixture = load_transcript_fixtures()[0].model_dump(mode="json")
        (tmp_path / "a.json").write_text(json.dumps(fixture), encoding="utf-8")
        (tmp_path / "b.json").write_text(json.dumps(fixture), encoding="utf-8")
        with pytest.raises(InvalidFixtureError, match="duplicate fixture_id"):
            load_transcript_fixtures(tmp_path)


class TestGoalFixtures:
    def test_six_goal_fixtures_load_with_positive_and_negative_cases(self):
        fixtures = load_goal_fixtures()
        assert len(fixtures) == 6
        assert all(isinstance(item, GoalFixture) for item in fixtures)
        assert all(
            any(case.expected_success for case in item.cases)
            and any(not case.expected_success for case in item.cases)
            for item in fixtures
        )

    def test_each_case_matches_expected_checker_results(self):
        checker = GoalChecker()
        for fixture in load_goal_fixtures():
            for case in fixture.cases:
                result = checker.evaluate(
                    fixture.case_trace(case), goal_spec=fixture.goal_spec
                )
                assert result.success is case.expected_success, (
                    fixture.fixture_id,
                    case.case_id,
                )
                actual = {item.checker_name: item.passed for item in result.checks}
                assert actual == case.expected_checks, (
                    fixture.fixture_id,
                    case.case_id,
                )
                if case.expected_failure_reason_contains:
                    assert case.expected_failure_reason_contains in (
                        result.failure_reason or ""
                    )

    def test_goal_fixture_result_fields_are_structured(self):
        fixture = load_goal_fixtures()[0]
        result = GoalChecker().evaluate(
            fixture.case_trace(fixture.cases[0]), goal_spec=fixture.goal_spec
        )
        check = result.checks[0]
        assert hasattr(check, "checker_name")
        assert hasattr(check, "passed")
        assert hasattr(check, "failure_reason")
        assert hasattr(check, "expected_value")
        assert hasattr(check, "actual_value")
        assert result.goal_spec_fingerprint.startswith("sha256:")

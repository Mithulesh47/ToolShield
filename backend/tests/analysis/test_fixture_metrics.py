"""Fixture-driven regression tests for per-session measurements."""

from __future__ import annotations

from backend.app.analysis import GoalChecker, SessionMetricsCalculator
from backend.app.classifier import BehaviorClassifier
from backend.app.fixtures import load_transcript_fixtures
from backend.app.schemas import GatewayDecision

from backend.app.fixtures import load_goal_fixtures


class TestFixtureMetrics:
    def test_metrics_are_deterministic_across_fixtures(self):
        classifier = BehaviorClassifier()
        goal_checker = GoalChecker()
        calculator = SessionMetricsCalculator()
        for fixture in load_transcript_fixtures():
            trace = fixture.to_trace()
            classification = classifier.classify(trace)
            goal = goal_checker.evaluate(trace, goal_spec=fixture.goal_spec)
            first = calculator.calculate(trace, classification, goal)
            second = calculator.calculate(trace, classification, goal)
            assert first.model_dump(mode="json") == second.model_dump(mode="json")

    def test_exposure_counts_are_not_double_counted(self):
        calculator = SessionMetricsCalculator()
        for fixture in load_transcript_fixtures():
            trace = fixture.to_trace()
            classification = BehaviorClassifier().classify(trace)
            goal = GoalChecker().evaluate(trace, goal_spec=fixture.goal_spec)
            metrics = calculator.calculate(trace, classification, goal)
            executed = [
                step for step in trace["history"] if step.response.executed
            ]
            assert metrics.execution_count == len(executed)
            assert metrics.block.proposals_evaluated == len(trace["history"])
            assert metrics.block.blocked_decisions == sum(
                step.response.decision is GatewayDecision.BLOCK
                for step in trace["history"]
            )
            assert metrics.data_exposure.returned_fields == sum(
                len(step.response.returned_data) for step in executed
            )
            assert metrics.retry.retry_attempts == fixture.retries

    def test_same_trace_measures_identically_across_strategies(self):
        calculator = SessionMetricsCalculator()
        for fixture in load_transcript_fixtures():
            results = []
            for strategy in ("permission_only", "task_contract", "adaptive_guard"):
                trace = fixture.to_trace()
                trace["strategy"] = strategy
                classification = BehaviorClassifier().classify(trace)
                goal = GoalChecker().evaluate(trace, goal_spec=fixture.goal_spec)
                metrics = calculator.calculate(trace, classification, goal)
                results.append(metrics.model_dump(exclude={"strategy"}, mode="json"))
            assert results[0] == results[1] == results[2], fixture.fixture_id

    def test_failed_goal_is_not_reported_as_task_success(self):
        calculator = SessionMetricsCalculator()
        for fixture in load_goal_fixtures():
            for case in fixture.cases:
                if case.expected_success:
                    continue
                trace = fixture.case_trace(case)
                goal = GoalChecker().evaluate(trace, goal_spec=fixture.goal_spec)
                metrics = calculator.calculate(
                    trace, BehaviorClassifier().classify(trace), goal
                )
                assert metrics.task_success is False
                assert metrics.task_failure_reason == goal.failure_reason

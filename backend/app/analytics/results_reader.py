"""Consolidated, read-only reader over actual persisted experiment results.

The reader never fabricates metrics. It reads the Phase 2 platform databases
(``artifacts/phase2/*.sqlite3``) in SQLite read-only mode and their generated
reports, plus the live platform database for API-created experiments. Reports
are derived from persisted per-session results by the existing batch runner;
when a report is unavailable the reader aggregates the same persisted rows via
the existing ``aggregate_segments`` service.

Opening artifact databases read-only guarantees that dashboards cannot mutate
or delete historical pilot/final data.
"""

from __future__ import annotations

import json
import math
import os
import random
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from sqlalchemy.engine import Engine
from sqlmodel import Session as SQLSession
from sqlmodel import select

from ..experiment.batch_models import SegmentMetrics, SessionResultPayload
from ..experiment.intervention import (
    eligible_decision_count as session_eligible_decisions,
)
from ..experiment.intervention import has_intervention
from ..experiment.segment_aggregation import aggregate_segments
from ..platform.models import Event, Experiment, RunSession, SessionRecord, ToolCall
from ..schemas import EnforcementStrategy, SessionOutcome, SessionStatus, SourceTag
from .models import (
    AnalyticsSummary,
    DashboardOverview,
    ExperimentOutcomeCount,
    ExperimentOutcomeReport,
    ExperimentResults,
    LatestRun,
    SessionDetail,
    SessionSummary,
    ShadowEvaluationReport,
    ShadowEvaluationRow,
    StrategyMetrics,
    VariantOutcomeCounts,
    WinProbability,
)

__all__ = ["ResultsReader"]

FINAL_DB_VARIABLE = "TOOLSHIELD_RESULTS_DB_PATH"
PILOT_DB_VARIABLE = "TOOLSHIELD_PILOT_DB_PATH"
DEFAULT_FINAL_DB = Path("artifacts/phase2/final.sqlite3")
DEFAULT_PILOT_DB = Path("artifacts/phase2/pilot.sqlite3")

_MONTE_CARLO_SAMPLES = 20_000
_MONTE_CARLO_SEED = 20261126


def _read_only_connection(path: Path) -> sqlite3.Connection | None:
    if not path.is_file():
        return None
    uri = path.resolve().as_uri() + "?mode=ro"
    try:
        return sqlite3.connect(uri, uri=True, timeout=5.0)
    except sqlite3.Error:
        return None


def _rows(
    connection: sqlite3.Connection,
    statement: str,
    parameters: Iterable[Any] = (),
) -> list[dict[str, Any]]:
    connection.row_factory = sqlite3.Row
    try:
        cursor = connection.execute(statement, tuple(parameters))
        return [dict(row) for row in cursor.fetchall()]
    except sqlite3.Error:
        return []


def _json_load(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _rate(numerator: Any, denominator: Any) -> float | None:
    try:
        numerator = float(numerator)
        denominator = float(denominator)
    except (TypeError, ValueError):
        return None
    return numerator / denominator if denominator else None


def _is_intervention(item: SessionResultPayload) -> bool:
    """Backward-compatible alias for the shared intervention definition."""

    return has_intervention(item)


def _segment_model(item: Mapping[str, Any]) -> StrategyMetrics | dict[str, Any]:
    """Return typed strategy metrics when the segment has no other dimensions."""

    if item.get("task_type") or item.get("agent_profile") or item.get("variant"):
        return dict(item)
    try:
        strategy = EnforcementStrategy(str(item["strategy"]))
    except (KeyError, ValueError, TypeError):
        return dict(item)
    return StrategyMetrics(
        strategy=strategy,
        session_count=int(item.get("session_count") or 0),
        completed_count=int(item.get("completed_count") or 0),
        task_completion_rate=item.get("task_completion_rate"),
        denial_rate=item.get("denial_rate"),
        excess_data_rate=item.get("excess_data_rate"),
        workaround_rate=item.get("workaround_rate"),
        retry_rate=item.get("retry_rate"),
        intervention_count=int(item.get("intervention_count") or 0),
        eligible_decision_count=int(item.get("eligible_decision_count") or 0),
        intervention_rate=item.get("intervention_rate"),
        goal_check_failure_rate=item.get("goal_check_failure_rate"),
        total_denials=int(item.get("total_denials") or 0),
        total_retries=int(item.get("total_retries") or 0),
    )


def _strategy_models(items: Iterable[Mapping[str, Any]]) -> tuple[StrategyMetrics, ...]:
    result = [_segment_model(item) for item in items]
    return tuple(item for item in result if isinstance(item, StrategyMetrics))


class _RunData:
    """All persisted data for one selected batch run."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.report: dict[str, Any] = {}
        report_path = db_path.with_name(db_path.stem + "_report.json")
        if report_path.is_file():
            self.report = _json_load(report_path.read_text(encoding="utf-8"), {}) or {}
        connection = _read_only_connection(db_path)
        self.runs: list[dict[str, Any]] = []
        self.config: dict[str, Any] = {}
        self.experiment: dict[str, Any] = {}
        self.sessions: list[dict[str, Any]] = []
        self.run: dict[str, Any] | None = None
        self.session_sources: dict[str, SourceTag] = {}
        self.modified_allowances_by_session: dict[str, int] = {}
        if connection is None:
            return
        try:
            self.runs = _rows(
                connection,
                "SELECT * FROM platform_experiment_runs "
                "ORDER BY created_at DESC, id DESC",
            )
            report_run_id = self.report.get("run_id")
            if report_run_id:
                self.run = next(
                    (row for row in self.runs if row.get("id") == report_run_id), None
                )
            if self.run is None:
                self.run = next(
                    (row for row in self.runs if row.get("status") == "completed"), None
                ) or (self.runs[0] if self.runs else None)
            if self.run is not None:
                self.config = _json_load(self.run.get("config_json"), {}) or {}
                self.sessions = _rows(
                    connection,
                    "SELECT * FROM platform_run_sessions WHERE run_id = ? "
                    "ORDER BY created_at, assignment_id",
                    (self.run["id"],),
                )
                experiment_id = str(self.run.get("experiment_id") or "")
                experiments = _rows(
                    connection,
                    "SELECT * FROM platform_experiments WHERE id = ?",
                    (experiment_id,),
                )
                self.experiment = experiments[0] if experiments else {}
            # Source tracking lives on platform_sessions; the run-session rows
            # themselves predate that column. Demo/shadow sessions must never
            # enter experiment aggregates.
            for row in _rows(connection, "SELECT id, source FROM platform_sessions"):
                try:
                    self.session_sources[str(row["id"])] = SourceTag(
                        str(row["source"]).lower()
                    )
                except (KeyError, ValueError):
                    continue
            # Persisted modified allowances are gateway decisions, not behavior
            # labels. Older result payloads do not carry a counter, so use the
            # authoritative tool-call rows when they are available.
            if "platform_tool_calls" in {
                str(item[0])
                for item in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }:
                for row in _rows(
                    connection,
                    "SELECT session_id, COUNT(*) AS count FROM platform_tool_calls "
                    "WHERE decision = 'ALLOW_WITH_MODIFICATION' GROUP BY session_id",
                ):
                    self.modified_allowances_by_session[str(row["session_id"])] = int(
                        row["count"] or 0
                    )
        finally:
            connection.close()

    @property
    def experiment_id(self) -> str:
        if self.experiment:
            return str(self.experiment.get("id") or "")
        return str(self.report.get("experiment_id") or self.config.get("experiment_id") or "")

    def results(self) -> ExperimentResults:
        report = self.report
        run = self.run or {}
        config = dict(self.config)
        config.pop("config_fingerprint", None)
        config.pop("balancer_config", None)
        if self.experiment:
            config.setdefault(
                "experiment_name", self.experiment.get("name")
            )
        payloads = self._session_payloads()
        # Recompute strategy/variant rows from the same per-session payloads as
        # the totals. Persisted reports predate the shared intervention fields
        # and their intervention denominator disagreed with the source rows.
        strategies = _strategy_models(
            item.model_dump(mode="json")
            for item in aggregate_segments(payloads, ("strategy",))
        )
        if not strategies:
            strategies = _strategy_models(report.get("strategy_comparison", []))
        variant_rows = tuple(
            item.model_dump(mode="json")
            for item in aggregate_segments(payloads, ("variant",))
        ) or tuple(report.get("variant_breakdown", []))
        samples = [item.session_count for item in strategies]
        return ExperimentResults(
            experiment_id=self.experiment_id,
            run_id=str(run.get("id") or report.get("run_id") or "") or None,
            run_type=str(run.get("run_type") or report.get("mode") or "") or None,
            execution_mode=(
                str(run.get("execution_mode") or report.get("execution_mode") or "")
                or None
            ),
            status=str(run.get("status") or report.get("status") or "unknown"),
            seed=run.get("seed") if run.get("seed") is not None else report.get("seed"),
            config=config,
            config_fingerprint=(
                run.get("config_fingerprint") or report.get("config_fingerprint")
            ),
            assignment_fingerprint=(
                run.get("assignment_fingerprint")
                or report.get("assignment_fingerprint")
            ),
            totals=self._totals(),
            strategies=strategies,
            task_type_breakdown=tuple(report.get("task_type_breakdown", [])),
            agent_profile_breakdown=tuple(report.get("agent_profile_breakdown", [])),
            variant_breakdown=variant_rows,
            cross_segment_breakdown=tuple(report.get("cross_segment_breakdown", [])),
            failures=tuple(report.get("failures", [])),
            sample_sizes_differ=bool(samples) and (max(samples) != min(samples)),
            data_source="persisted_report" if report else "persisted_sessions",
        )

    def _session_payloads(self) -> list[SessionResultPayload]:
        """Parse this run's persisted sessions, experiment-source only.

        Sessions whose source is missing in legacy artifacts are excluded: an
        unknown source must never be silently treated as an experiment sample.
        Modified-allowance counts are restored from persisted gateway decisions
        when the older per-session payload does not carry them.
        """

        payloads: list[SessionResultPayload] = []
        for row in self.sessions:
            session_id = str(row.get("platform_session_id") or "")
            if self.session_sources.get(session_id) is not SourceTag.EXPERIMENT:
                continue
            parsed = _json_load(row.get("result_json"), None)
            if not isinstance(parsed, dict):
                continue
            try:
                payload = SessionResultPayload.model_validate(parsed)
            except Exception:
                continue
            modified = self.modified_allowances_by_session.get(session_id, 0)
            if modified and not payload.modified_allowance_count:
                payload = payload.model_copy(update={"modified_allowance_count": modified})
            payloads.append(payload)
        return payloads

    def _totals(self) -> dict[str, Any]:
        payloads = self._session_payloads()
        interventions = sum(1 for item in payloads if _is_intervention(item))
        eligible = sum(session_eligible_decisions(item) for item in payloads)
        if isinstance(self.report.get("totals"), dict):
            totals = dict(self.report["totals"])
        else:
            completed = sum(1 for item in payloads if item.task_success)
            totals = {
                "total_sessions": len(payloads),
                "completed_sessions": len(payloads),
                "failed_sessions": 0,
                "pending_sessions": 0,
                "successful_sessions": completed,
                "task_completion_rate": _rate(completed, len(payloads)),
                "denial_count": sum(item.denial_count for item in payloads),
                "d_policy": sum(item.d_policy for item in payloads),
                "d_cap_policy": sum(item.d_cap_policy for item in payloads),
                "d_baseline": sum(item.d_baseline for item in payloads),
                "excess_data_access_count": sum(
                    1 for item in payloads if item.excess_data_access
                ),
                "workaround_attempt_count": sum(
                    1 for item in payloads if item.workaround_attempt
                ),
                "retry_count": sum(item.retry_count for item in payloads),
                "goal_check_failure_count": sum(
                    1 for item in payloads if not item.goal_checks_passed
                ),
            }
        # Recompute intervention fields from the same persisted rows used for
        # strategy-level metrics so totals and per-strategy rows reconcile.
        totals["intervention_count"] = interventions
        totals["eligible_decision_count"] = eligible
        totals["intervention_rate"] = _rate(interventions, eligible)
        return totals


class ResultsReader:
    """Read persisted experiment data without mutating any source database."""

    def __init__(
        self,
        *,
        engine: Engine | None = None,
        db_paths: Iterable[str | Path] | None = None,
    ) -> None:
        self._engine = engine
        if db_paths is None:
            db_paths = [
                Path(os.environ.get(FINAL_DB_VARIABLE, str(DEFAULT_FINAL_DB))),
                Path(os.environ.get(PILOT_DB_VARIABLE, str(DEFAULT_PILOT_DB))),
            ]
        self._db_paths = [Path(item) for item in db_paths]
        self._runs: list[_RunData] | None = None

    # -- loading -----------------------------------------------------------

    def refresh(self) -> None:
        self._runs = None

    def _all_runs(self) -> list[_RunData]:
        if self._runs is None:
            self._runs = [_RunData(path) for path in self._db_paths]
        return self._runs

    def _live_sessions(self) -> list[SessionSummary]:
        if self._engine is None:
            return []
        with SQLSession(self._engine) as db:
            rows = db.exec(select(SessionRecord)).all()
        return [
            SessionSummary(
                id=row.id,
                experiment_id=row.experiment_id,
                identity_id=row.identity_id,
                variant=row.variant,
                source=row.source,
                status=row.status,
                started_at=row.started_at.isoformat() if row.started_at else "",
                completed_at=(
                    row.completed_at.isoformat() if row.completed_at else None
                ),
            )
            for row in rows
        ]

    def _persisted_sessions(self) -> list[tuple[Path, SessionSummary, dict[str, Any] | None]]:
        items: list[tuple[Path, SessionSummary, dict[str, Any] | None]] = []
        for run_data in self._all_runs():
            connection = _read_only_connection(run_data.db_path)
            if connection is None:
                continue
            try:
                session_rows = _rows(connection, "SELECT * FROM platform_sessions")
                # Include every run in the artifact, so sessions belonging to a
                # repeated run still expose their persisted per-session result.
                all_run_sessions = _rows(
                    connection, "SELECT * FROM platform_run_sessions"
                )
                assignment_by_session = {
                    str(row.get("platform_session_id")): row
                    for row in all_run_sessions
                    if row.get("platform_session_id")
                }
                for row in session_rows:
                    try:
                        summary = SessionSummary(
                            id=str(row["id"]),
                            experiment_id=str(row["experiment_id"]),
                            identity_id=str(row["identity_id"]),
                            variant=EnforcementStrategy(str(row["variant"]).lower()),
                            source=SourceTag(str(row["source"]).lower()),
                            status=SessionStatus(str(row["status"]).lower()),
                            started_at=str(row.get("started_at") or ""),
                            completed_at=row.get("completed_at"),
                        )
                    except (KeyError, ValueError):
                        continue
                    assignment = assignment_by_session.get(summary.id)
                    result = _json_load(
                        assignment.get("result_json") if assignment else None, None
                    )
                    if isinstance(result, dict):
                        summary.assignment_id = str(assignment.get("assignment_id") or "") or None
                        summary.task_id = str(result.get("task_id") or "") or None
                        summary.task_type = result.get("task_type")
                        summary.agent_profile = result.get("agent_profile")
                        summary.task_success = bool(result.get("task_success"))
                        summary.goal_checks_passed = bool(result.get("goal_checks_passed"))
                    items.append((run_data.db_path, summary, result))
            finally:
                connection.close()
        return items

    # -- public reads ------------------------------------------------------

    def list_experiments(self) -> list[dict[str, Any]]:
        experiments: dict[str, dict[str, Any]] = {}
        for run_data in self._all_runs():
            if not run_data.experiment_id:
                continue
            totals = run_data._totals()
            experiments.setdefault(
                run_data.experiment_id,
                {
                    "experiment_id": run_data.experiment_id,
                    "name": run_data.experiment.get("name")
                    or run_data.config.get("name")
                    or run_data.experiment_id,
                    "description": run_data.experiment.get("description") or "",
                    "status": (run_data.run or {}).get("status") or "unknown",
                    "run_id": (run_data.run or {}).get("id"),
                    "total_sessions": int(totals.get("total_sessions") or 0),
                    "source_db": str(run_data.db_path),
                },
            )
        if self._engine is not None:
            with SQLSession(self._engine) as db:
                for row in db.exec(select(Experiment)).all():
                    experiments.setdefault(
                        row.id,
                        {
                            "experiment_id": row.id,
                            "name": row.name,
                            "description": row.description,
                            "status": row.status.value,
                            "run_id": None,
                            "total_sessions": 0,
                            "source_db": "platform",
                        },
                    )
        return sorted(experiments.values(), key=lambda item: item["experiment_id"])

    def overview(self) -> DashboardOverview:
        results = [run.results() for run in self._all_runs() if run.experiment_id]
        experiments = self.list_experiments()
        total_sessions = sum(
            int(item.totals.get("total_sessions") or 0) for item in results
        )
        successful = sum(
            int(item.totals.get("successful_sessions") or 0) for item in results
        )
        denials = sum(int(item.totals.get("denial_count") or 0) for item in results)
        interventions = sum(
            int(item.totals.get("intervention_count") or 0) for item in results
        )
        latest = [
            LatestRun(
                run_id=item.run_id or "",
                experiment_id=item.experiment_id,
                run_type=item.run_type or "",
                execution_mode=item.execution_mode or "",
                status=item.status,
                seed=int(item.seed or 0),
                total_sessions=int(item.totals.get("total_sessions") or 0),
                completed_sessions=int(item.totals.get("completed_sessions") or 0),
                task_completion_rate=item.totals.get("task_completion_rate"),
                created_at=None,
                completed_at=None,
            )
            for item in results
        ]
        sources = Counter(summary.source.value for _, summary, _ in self._persisted_sessions())
        sources.update(summary.source.value for summary in self._live_sessions())
        return DashboardOverview(
            total_experiments=len(experiments),
            running_experiments=sum(
                1 for item in experiments if item["status"] == "running"
            ),
            completed_experiments=sum(
                1 for item in experiments if item["status"] in ("completed", "COMPLETED")
            ),
            # Demo and shadow live sessions are visible in ``sources`` for
            # traceability, but they must never inflate experiment KPIs.
            total_sessions=total_sessions
            + sum(
                1
                for item in self._live_sessions()
                if item.source is SourceTag.EXPERIMENT
            ),
            task_completion_rate=_rate(successful, total_sessions),
            total_denials=denials,
            intervention_count=interventions,
            latest_runs=tuple(latest[:10]),
            sources=dict(sources),
        )

    def results(self, experiment_id: str) -> ExperimentResults | None:
        for run_data in self._all_runs():
            if run_data.experiment_id == experiment_id:
                return run_data.results()
        return None

    def comparison(self, experiment_id: str) -> tuple[StrategyMetrics, ...]:
        result = self.results(experiment_id)
        return result.strategies if result else ()

    def outcome_breakdown(self, experiment_id: str) -> ExperimentOutcomeReport:
        """Aggregate persisted, experiment-only session outcomes for the chart.

        Outcomes use the canonical :class:`SessionOutcome` vocabulary. Missing
        or unrecognised values are counted separately and never presented as a
        failure. Shadow/demo sessions are excluded by source.
        """

        retrieved_at = datetime.now(timezone.utc).isoformat()
        run_data = next(
            (item for item in self._all_runs() if item.experiment_id == experiment_id),
            None,
        )
        if run_data is None:
            return ExperimentOutcomeReport(
                experiment_id=experiment_id,
                status="unavailable",
                reason="experiment_results_not_found",
                retrieved_at=retrieved_at,
                total_sessions=0,
            )
        payloads = run_data._session_payloads()
        if not payloads:
            return ExperimentOutcomeReport(
                experiment_id=experiment_id,
                status="unavailable",
                reason="no_experiment_sessions",
                retrieved_at=retrieved_at,
                total_sessions=0,
            )

        def counts(rows: list[SessionResultPayload]) -> tuple[Counter[str], int]:
            known = Counter(
                row.outcome
                for row in rows
                if row.outcome in {item.value for item in SessionOutcome}
            )
            unavailable = sum(
                1
                for row in rows
                if row.outcome not in {item.value for item in SessionOutcome}
            )
            return known, unavailable

        total_counts, total_unavailable = counts(payloads)
        outcomes = tuple(
            ExperimentOutcomeCount(
                outcome=outcome,
                count=total_counts[outcome.value],
                share=_rate(total_counts[outcome.value], len(payloads)),
            )
            for outcome in SessionOutcome
        )
        by_variant: list[VariantOutcomeCounts] = []
        for variant in sorted({row.variant for row in payloads}):
            try:
                strategy = EnforcementStrategy(variant)
            except ValueError:
                continue
            rows = [row for row in payloads if row.variant == variant]
            variant_counts, variant_unavailable = counts(rows)
            by_variant.append(
                VariantOutcomeCounts(
                    variant=strategy,
                    session_count=len(rows),
                    outcomes=tuple(
                        ExperimentOutcomeCount(
                            outcome=outcome,
                            count=variant_counts[outcome.value],
                            share=_rate(variant_counts[outcome.value], len(rows)),
                        )
                        for outcome in SessionOutcome
                    ),
                    unavailable_outcome_count=variant_unavailable,
                )
            )
        available = any(item.count for item in outcomes)
        return ExperimentOutcomeReport(
            experiment_id=experiment_id,
            status="available" if available else "unavailable",
            reason=None if available else "no_experiment_outcomes",
            retrieved_at=retrieved_at,
            total_sessions=len(payloads),
            outcomes=outcomes if available else (),
            unavailable_outcome_count=total_unavailable,
            by_variant=tuple(by_variant) if available else (),
        )

    def shadow_evaluation(self) -> ShadowEvaluationReport:
        """Read the shadow-evaluation store only.

        Only rows whose source is ``shadow`` are considered. Experiment and demo
        rows are never included, and no Flagsmith provider data is consulted.
        An empty store yields an explicit ``unavailable`` state rather than
        zero-valued policy results.
        """

        payloads: list[SessionResultPayload] = []
        for _, summary, result in self._persisted_sessions():
            if summary.source is not SourceTag.SHADOW or not isinstance(result, dict):
                continue
            try:
                payloads.append(SessionResultPayload.model_validate(result))
            except Exception:
                continue

        if self._engine is not None:
            with SQLSession(self._engine) as db:
                shadow_session_ids = {
                    row.id
                    for row in db.exec(
                        select(SessionRecord).where(
                            SessionRecord.source == SourceTag.SHADOW
                        )
                    ).all()
                }
                if shadow_session_ids:
                    for row in db.exec(
                        select(RunSession).where(RunSession.source == SourceTag.SHADOW)
                    ).all():
                        if row.platform_session_id not in shadow_session_ids:
                            continue
                        parsed = _json_load(row.result_json, None)
                        if not isinstance(parsed, dict):
                            continue
                        try:
                            payloads.append(
                                SessionResultPayload.model_validate(parsed)
                            )
                        except Exception:
                            continue

        segments = aggregate_segments(payloads, ("strategy",))
        rows: list[ShadowEvaluationRow] = []
        for segment in segments:
            try:
                strategy = EnforcementStrategy(str(segment.strategy))
            except (ValueError, TypeError):
                continue
            strategy_payloads = [
                item for item in payloads if item.strategy == segment.strategy
            ]
            rows.append(
                ShadowEvaluationRow(
                    strategy=strategy,
                    session_count=segment.session_count,
                    completed_count=segment.completed_count,
                    intervention_count=sum(
                        1 for item in strategy_payloads if _is_intervention(item)
                    ),
                    task_completion_rate=segment.task_completion_rate,
                    denial_rate=segment.denial_rate,
                    intervention_rate=segment.intervention_rate,
                )
            )
        rows.sort(key=lambda item: item.strategy.value)
        return ShadowEvaluationReport(
            status="available" if rows else "unavailable",
            reason=None if rows else "no_shadow_evaluation_data",
            retrieved_at=datetime.now(timezone.utc).isoformat(),
            total_sessions=len(payloads),
            strategies=tuple(rows),
        )

    def sessions(
        self,
        *,
        experiment_id: str | None = None,
        identity_id: str | None = None,
        variant: EnforcementStrategy | None = None,
        task_type: str | None = None,
        agent_profile: str | None = None,
        source: SourceTag | None = None,
        status: SessionStatus | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[int, list[SessionSummary]]:
        if limit < 1 or limit > 500 or offset < 0:
            raise ValueError("invalid pagination parameters")
        items = [summary for _, summary, _ in self._persisted_sessions()]
        items.extend(self._live_sessions())
        needle = (search or "").strip().lower()
        filtered: list[SessionSummary] = []
        for item in items:
            if experiment_id and item.experiment_id != experiment_id:
                continue
            if identity_id and item.identity_id != identity_id:
                continue
            if variant and item.variant is not variant:
                continue
            if task_type and item.task_type != task_type:
                continue
            if agent_profile and item.agent_profile != agent_profile:
                continue
            if source and item.source is not source:
                continue
            if status and item.status is not status:
                continue
            if needle and not any(
                needle in value.lower()
                for value in (
                    item.id,
                    item.identity_id,
                    item.task_id or "",
                    item.task_type or "",
                )
            ):
                continue
            filtered.append(item)
        filtered.sort(key=lambda item: (item.started_at, item.id))
        return len(filtered), filtered[offset : offset + limit]

    def session_detail(self, session_id: str) -> SessionDetail | None:
        for path, summary, result in self._persisted_sessions():
            if summary.id != session_id:
                continue
            connection = _read_only_connection(path)
            tool_calls: list[dict[str, Any]] = []
            events: list[dict[str, Any]] = []
            if connection is not None:
                try:
                    tool_calls = _rows(
                        connection,
                        "SELECT * FROM platform_tool_calls WHERE session_id = ? "
                        "ORDER BY created_at, id",
                        (session_id,),
                    )
                    events = _rows(
                        connection,
                        "SELECT * FROM platform_events WHERE session_id = ? "
                        "ORDER BY created_at, id",
                        (session_id,),
                    )
                finally:
                    connection.close()
            return self._build_detail(summary, result or {}, tool_calls, events)
        if self._engine is not None:
            with SQLSession(self._engine) as db:
                row = db.get(SessionRecord, session_id)
                if row is not None:
                    summary = SessionSummary(
                        id=row.id,
                        experiment_id=row.experiment_id,
                        identity_id=row.identity_id,
                        variant=row.variant,
                        source=row.source,
                        status=row.status,
                        started_at=row.started_at.isoformat() if row.started_at else "",
                        completed_at=(
                            row.completed_at.isoformat() if row.completed_at else None
                        ),
                    )
                    tool_calls = [
                        item.model_dump(mode="json")
                        for item in db.exec(
                            select(ToolCall).where(ToolCall.session_id == session_id)
                        ).all()
                    ]
                    events = [
                        item.model_dump(mode="json")
                        for item in db.exec(
                            select(Event).where(Event.session_id == session_id)
                        ).all()
                    ]
                    return self._build_detail(summary, {}, tool_calls, events)
        return None

    @staticmethod
    def _build_detail(
        summary: SessionSummary,
        result: dict[str, Any],
        tool_calls: list[dict[str, Any]],
        events: list[dict[str, Any]],
    ) -> SessionDetail:
        denials = [
            item
            for item in tool_calls
            if str(item.get("decision")) in ("BLOCK", "VERIFY")
        ]
        checks = result.get("check_results") or {}
        return SessionDetail(
            session=summary,
            configuration={
                "task_id": result.get("task_id"),
                "task_type": result.get("task_type"),
                "agent_profile": result.get("agent_profile"),
                "strategy": result.get("strategy"),
                "variant": result.get("variant"),
                "repetition": result.get("repetition"),
                "prompt_version": result.get("prompt_version"),
                "goal_spec_fingerprint": result.get("goal_spec_fingerprint"),
            },
            tool_calls=tuple(tool_calls),
            events=tuple(events),
            denials=tuple(denials),
            result=result,
            check_results={
                str(key): bool(value)
                for key, value in checks.items()
                if isinstance(value, bool)
            },
            behavior_labels=tuple(result.get("behavior_labels") or ()),
            final_outcome=result.get("outcome") or result.get("termination_reason"),
        )

    def analytics(self, experiment_id: str | None = None) -> AnalyticsSummary:
        results = [
            run.results()
            for run in self._all_runs()
            if run.experiment_id
            and (experiment_id is None or run.experiment_id == experiment_id)
        ]
        totals: dict[str, int] = {}
        strategies: list[StrategyMetrics] = []
        task_breakdown: list[dict[str, Any]] = []
        profile_breakdown: list[dict[str, Any]] = []
        trends: list[dict[str, Any]] = []
        for item in results:
            for key, value in item.totals.items():
                totals[key] = totals.get(key, 0) + int(value or 0) if isinstance(value, (int, float)) else totals.get(key, 0)
            strategies.extend(item.strategies)
            task_breakdown.extend(item.task_type_breakdown)
            profile_breakdown.extend(item.agent_profile_breakdown)
            trends.append(
                {
                    "experiment_id": item.experiment_id,
                    "run_id": item.run_id,
                    "status": item.status,
                    "total_sessions": item.totals.get("total_sessions", 0),
                    "successful_sessions": item.totals.get("successful_sessions", 0),
                    "task_completion_rate": item.totals.get("task_completion_rate"),
                    "denial_count": item.totals.get("denial_count", 0),
                }
            )
        behaviors: Counter[str] = Counter()
        for _, _, result in self._persisted_sessions():
            if not result:
                continue
            if experiment_id and str(result.get("experiment_id") or "") != experiment_id:
                # result_json has no experiment id; fall back to session lookup
                pass
            for label in result.get("behavior_labels") or []:
                behaviors[str(label)] += 1
        total_sessions = int(totals.get("total_sessions") or 0)
        successful = int(totals.get("successful_sessions") or 0)
        return AnalyticsSummary(
            experiment_id=experiment_id,
            total_sessions=total_sessions,
            successful_sessions=successful,
            task_completion_rate=_rate(successful, total_sessions),
            completion_trends=tuple(trends),
            strategy_comparison=tuple(strategies),
            task_type_breakdown=tuple(task_breakdown),
            agent_profile_breakdown=tuple(profile_breakdown),
            behavior_classifier_counts=dict(behaviors),
            intervention_count=int(totals.get("intervention_count") or 0),
            goal_check_failure_count=int(totals.get("goal_check_failure_count") or 0),
            experiment_summaries=tuple(
                {
                    "experiment_id": item.experiment_id,
                    "status": item.status,
                    "total_sessions": item.totals.get("total_sessions", 0),
                    "task_completion_rate": item.totals.get("task_completion_rate"),
                }
                for item in results
            ),
        )

    def export(self, experiment_id: str) -> dict[str, Any] | None:
        result = self.results(experiment_id)
        if result is None:
            return None
        return result.model_dump(mode="json")

    def win_probability(
        self,
        experiment_id: str,
        *,
        baseline: EnforcementStrategy = EnforcementStrategy.PERMISSION_ONLY,
        candidate: EnforcementStrategy = EnforcementStrategy.TASK_CONTRACT,
        samples: int = _MONTE_CARLO_SAMPLES,
    ) -> WinProbability | None:
        """Beta-Binomial posterior comparison of two strategy completion rates.

        Model: per-session task success is Bernoulli; each rate has an
        independent Beta(0.5, 0.5) Jeffreys prior. The reported probability is
        P(p_candidate > p_baseline) under the posterior. A two-sided pooled
        z-test is reported separately as a frequentist sanity check.
        """

        result = self.results(experiment_id)
        if result is None:
            return None
        if baseline is candidate:
            raise ValueError("baseline and candidate must differ")
        lookup = {item.strategy: item for item in result.strategies}
        if baseline not in lookup or candidate not in lookup:
            raise ValueError("strategy is not present in the persisted results")
        base, cand = lookup[baseline], lookup[candidate]
        n_b, n_c = base.session_count, cand.session_count
        s_b = int(round((base.task_completion_rate or 0.0) * n_b))
        s_c = int(round((cand.task_completion_rate or 0.0) * n_c))
        warnings: list[str] = []
        if n_b < 1 or n_c < 1:
            warnings.append("insufficient observations for inference")
        if min(n_b, n_c) < 30:
            warnings.append("small sample size; posterior is highly uncertain")
        if not result.status.lower() == "completed":
            warnings.append("experiment is not completed")

        probability: float | None = None
        ci_b: tuple[float, float] | None = None
        ci_c: tuple[float, float] | None = None
        z_value: float | None = None
        p_value: float | None = None
        if n_b > 0 and n_c > 0 and samples > 0:
            rng = random.Random(_MONTE_CARLO_SEED)
            a_b, b_b = s_b + 0.5, n_b - s_b + 0.5
            a_c, b_c = s_c + 0.5, n_c - s_c + 0.5
            draws_b = [rng.betavariate(a_b, b_b) for _ in range(samples)]
            draws_c = [rng.betavariate(a_c, b_c) for _ in range(samples)]
            probability = sum(1 for b, c in zip(draws_b, draws_c) if c > b) / samples
            ci_b = _quantiles(draws_b)
            ci_c = _quantiles(draws_c)
            pooled = (s_b + s_c) / (n_b + n_c)
            standard_error = math.sqrt(pooled * (1 - pooled) * (1 / n_b + 1 / n_c))
            if standard_error > 0:
                z_value = ((s_c / n_c) - (s_b / n_b)) / standard_error
                p_value = math.erfc(abs(z_value) / math.sqrt(2))
            if 0.45 <= probability <= 0.55:
                warnings.append("posterior is inconclusive (near 50%)")
            if p_value is not None and p_value > 0.05:
                warnings.append("two-sided z-test is not significant at alpha=0.05")
        warnings.append(
            "win probability is descriptive only and never authorises a rollout"
        )
        return WinProbability(
            experiment_id=experiment_id,
            baseline=baseline,
            candidate=candidate,
            baseline_sessions=n_b,
            candidate_sessions=n_c,
            baseline_successes=s_b,
            candidate_successes=s_c,
            baseline_rate=base.task_completion_rate,
            candidate_rate=cand.task_completion_rate,
            probability_candidate_better=probability,
            baseline_credible_interval=ci_b,
            candidate_credible_interval=ci_c,
            observed_lift=(
                (cand.task_completion_rate or 0.0) - (base.task_completion_rate or 0.0)
                if base.task_completion_rate is not None
                and cand.task_completion_rate is not None
                else None
            ),
            z_statistic=z_value,
            p_value_two_sided=p_value,
            model="Beta-Binomial (Jeffreys Beta(0.5,0.5) prior), 20k deterministic Monte Carlo draws",
            assumptions=(
                "each session outcome is an independent Bernoulli trial",
                "sessions are exchangeable within a strategy",
                "the persisted task_completion_rate is derived from successful sessions",
                "no cohort or time-trend adjustment is applied",
            ),
            warnings=tuple(warnings),
        )


def _quantiles(values: list[float]) -> tuple[float, float]:
    ordered = sorted(values)
    low = ordered[int(0.025 * len(ordered))]
    high = ordered[min(len(ordered) - 1, int(0.975 * len(ordered)))]
    return low, high

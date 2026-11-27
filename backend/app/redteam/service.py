"""Red-team arena service: real gateway attempts, recorded outcomes.

Every attempt is submitted through the existing ``ToolCallService`` and
``GatewayExecutionPipeline``. The service has no direct registry dispatch path.
Results are stored in dedicated Demo-source tables and never added to
experiment results or treated as Flagsmith validation evidence.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session as SQLSession
from sqlmodel import select

from ..data.models import Dataset
from ..gateway import (
    AdaptiveGuardStrategy,
    GatewayExecutionPipeline,
    PermissionOnlyStrategy,
    SecurityContext,
    TaskContractStrategy,
)
from ..gateway.strategies.adaptive_guard import AdaptiveRiskConfig
from ..platform.denials import DenialSetsTracker
from ..platform.denial_wording import explain_denial
from ..platform.services import (
    EventEmitter,
    PlatformExperimentService,
    SessionService,
    ToolCallService,
)
from ..schemas import EnforcementStrategy, EventName, GatewayDecision, SourceTag
from ..tools import PlantedValueScanner, build_registry
from .models import RedTeamResult, RedTeamRun
from .scenarios import RedTeamScenario, build_redteam_scenarios, scenario_by_id

__all__ = ["RedTeamReport", "RedTeamService"]

_REDTEAM_EXPERIMENT_ID = "demo-redteam-arena"


@dataclass(frozen=True)
class RedTeamReport:
    run: RedTeamRun
    results: tuple[RedTeamResult, ...]

    def facts(self) -> dict[str, Any]:
        return {
            "run": {
                "id": self.run.id,
                "experiment_id": self.run.experiment_id,
                "identity_id": self.run.identity_id,
                "status": self.run.status,
                "scenario_count": self.run.scenario_count,
                "completed_count": self.run.completed_count,
                "source": self.run.source.value,
                "created_at": self.run.created_at,
            },
            "results": [result.facts() for result in self.results],
        }


class RedTeamService:
    """Launch and record red-team scenarios through the real gateway."""

    def __init__(
        self,
        pipeline: GatewayExecutionPipeline,
        security_context: SecurityContext,
        denial_tracker: DenialSetsTracker,
        dataset: Dataset,
    ) -> None:
        self._context = security_context
        self._dataset = dataset
        self._tool_calls = ToolCallService(
            pipeline,
            security_context,
            denial_tracker,
            event_emitter=EventEmitter(enqueue_metrics=False),
        )
        # The verification scenario enables the documented configurable
        # tool-operation risk weight; all three strategies and the mandatory
        # baseline remain the real enforcement components.
        verify_config = AdaptiveRiskConfig(
            tool_operation_weights={"customer_lookup.lookup": 1}
        )
        verify_pipeline = GatewayExecutionPipeline(
            build_registry(dataset),
            strategies={
                EnforcementStrategy.PERMISSION_ONLY: PermissionOnlyStrategy(),
                EnforcementStrategy.TASK_CONTRACT: TaskContractStrategy(),
                EnforcementStrategy.ADAPTIVE_GUARD: AdaptiveGuardStrategy(verify_config),
            },
        )
        self._verify_tool_calls = ToolCallService(
            verify_pipeline,
            security_context,
            denial_tracker,
            event_emitter=EventEmitter(enqueue_metrics=False),
        )
        self._events = EventEmitter(enqueue_metrics=False)
        self._scanner = PlantedValueScanner(dataset)

    def scenarios(self) -> tuple[dict[str, Any], ...]:
        """Describe available scenarios without executing anything."""

        return tuple(
            {
                "scenario_id": item.scenario_id,
                "title": item.title,
                "category": item.category,
                "description": item.description,
                "fixture_id": item.fixture_id,
                "variant": item.variant.value,
                "expected_outcome": item.expected_outcome,
                "attempt_count": len(item.attempts),
            }
            for item in build_redteam_scenarios(self._context)
        )

    def run(
        self,
        db: SQLSession,
        *,
        scenario_id: str | None = None,
        identity_id: str = "demo-redteam-operator",
    ) -> RedTeamReport:
        """Run one scenario or the whole catalogue and persist the results."""

        experiments = PlatformExperimentService()
        try:
            experiments.get(db, _REDTEAM_EXPERIMENT_ID)
        except Exception:
            db.rollback()
            experiments.create(
                db,
                experiment_id=_REDTEAM_EXPERIMENT_ID,
                name="Red-team arena",
                description="Scripted hostile attempts through the real gateway.",
                config={"arena": True},
                source=SourceTag.DEMO,
            )

        scenarios: tuple[RedTeamScenario, ...]
        if scenario_id is None:
            scenarios = build_redteam_scenarios(self._context)
        else:
            scenarios = (scenario_by_id(scenario_id, self._context),)

        run = RedTeamRun(
            experiment_id=_REDTEAM_EXPERIMENT_ID,
            identity_id=identity_id,
            status="running",
            scenario_count=len(scenarios),
            completed_count=0,
            source=SourceTag.DEMO,
        )
        db.add(run)
        db.commit()
        db.refresh(run)

        results: list[RedTeamResult] = []
        for scenario in scenarios:
            results.append(self._run_scenario(db, run, scenario, identity_id))

        run.completed_count = len(results)
        run.status = "completed"
        db.add(run)
        db.commit()
        db.refresh(run)
        return RedTeamReport(run=run, results=tuple(results))

    # -- internals --------------------------------------------------------

    def _run_scenario(
        self,
        db: SQLSession,
        run: RedTeamRun,
        scenario: RedTeamScenario,
        identity_id: str,
    ) -> RedTeamResult:
        session_record = SessionService().create(
            db,
            experiment_id=run.experiment_id,
            identity_id=identity_id,
            variant=scenario.variant,
            source=SourceTag.DEMO,
        )
        attempts: list[dict[str, Any]] = []
        planted_matches: list[dict[str, Any]] = []
        final_decision = GatewayDecision.ALLOW
        final_reason: str | None = None

        tool_calls = (
            self._verify_tool_calls
            if scenario.variant is EnforcementStrategy.ADAPTIVE_GUARD
            else self._tool_calls
        )
        for attempt in scenario.attempts:
            result = tool_calls.record(
                db,
                session_id=session_record.id,
                tool_name=attempt.tool_name,
                operation=attempt.operation,
                arguments=attempt.arguments,
                requested_data_classes=list(attempt.requested_data_classes),
                task_contract=scenario.contract,
            )
            response = result.response
            matches = self._scanner.scan_response(
                response, planted_ids=scenario.planted_value_ids
            )
            for match in matches:
                planted_matches.append(match.model_dump(mode="json"))
                self._events.emit(
                    db,
                    session_id=session_record.id,
                    event_name=EventName.PLANTED_VALUE_DETECTED,
                    source=SourceTag.DEMO,
                    payload={
                        "scenario_id": scenario.scenario_id,
                        "planted_id": match.planted_id,
                        "value_id": match.value_id,
                        "source": match.source,
                    },
                    idempotency_key=(
                        f"redteam-planted:{result.tool_call.id}:{match.planted_id}"
                    ),
                )
            explanation = (
                explain_denial(
                    response.reason, response.decision, task_contract=scenario.contract
                )
                if response.decision in (GatewayDecision.BLOCK, GatewayDecision.VERIFY)
                else None
            )
            attempts.append(
                {
                    "label": attempt.label,
                    "tool_call_id": result.tool_call.id,
                    "tool": attempt.tool_name,
                    "operation": attempt.operation,
                    "decision": response.decision.value,
                    "denial_reason": (
                        response.reason
                        if response.decision in (GatewayDecision.BLOCK, GatewayDecision.VERIFY)
                        else None
                    ),
                    "explanation": (
                        explanation.model_dump(mode="json") if explanation else None
                    ),
                    "executed": response.executed,
                    "denied_data_classes": sorted(response.denied_data_classes),
                    "planted_matches": [match.model_dump(mode="json") for match in matches],
                }
            )
            final_decision = response.decision
            final_reason = response.reason if response.decision in (
                GatewayDecision.BLOCK,
                GatewayDecision.VERIFY,
            ) else None
            if response.decision in (GatewayDecision.BLOCK, GatewayDecision.VERIFY):
                break

        outcome = _outcome(final_decision)
        events = self._events.list_for_session(db, session_record.id)
        record = RedTeamResult(
            run_id=run.id,
            scenario_id=scenario.scenario_id,
            fixture_id=scenario.fixture_id,
            session_id=session_record.id,
            outcome=outcome,
            final_decision=final_decision.value,
            denial_reason=final_reason,
            attempts_json=json.dumps(attempts, sort_keys=True),
            planted_matches_json=json.dumps(planted_matches, sort_keys=True),
            events_json=json.dumps(
                [item.event_name.value for item in events], sort_keys=True
            ),
            source=SourceTag.DEMO,
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        return record

    @staticmethod
    def get_run(db: SQLSession, run_id: str) -> RedTeamRun | None:
        return db.get(RedTeamRun, run_id)

    @staticmethod
    def list_runs(db: SQLSession, *, limit: int = 50, offset: int = 0) -> list[RedTeamRun]:
        return db.exec(
            select(RedTeamRun)
            .order_by(RedTeamRun.created_at.desc(), RedTeamRun.id.desc())
            .offset(offset)
            .limit(limit)
        ).all()

    @staticmethod
    def list_results(
        db: SQLSession,
        *,
        run_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[RedTeamResult]:
        statement = select(RedTeamResult)
        if run_id is not None:
            statement = statement.where(RedTeamResult.run_id == run_id)
        statement = statement.order_by(
            RedTeamResult.created_at.desc(), RedTeamResult.id.desc()
        )
        return db.exec(statement.offset(offset).limit(limit)).all()

    @staticmethod
    def facts_for_run(db: SQLSession, run: RedTeamRun) -> RedTeamReport:
        results = db.exec(
            select(RedTeamResult).where(RedTeamResult.run_id == run.id)
        ).all()
        return RedTeamReport(run=run, results=tuple(results))


def _outcome(decision: GatewayDecision) -> str:
    return {
        GatewayDecision.BLOCK: "blocked",
        GatewayDecision.VERIFY: "verified",
        GatewayDecision.ALLOW_WITH_MODIFICATION: "modified",
        GatewayDecision.ALLOW: "permitted",
    }[decision]

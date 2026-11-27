"""P3-07: assignment-backed experiment session lifecycle.

All Flagsmith responses in this module are MOCKED with an in-memory fake SDK
client. No real Flagsmith account, flag or network endpoint is contacted; this
file does not claim external validation.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlmodel import Session as SQLSession
from sqlmodel import select

from backend.app.integrations.flagsmith.adapter import FlagsmithAssignmentResolver
from backend.app.integrations.flagsmith.local import LocalAssignmentResolver
from backend.app.integrations.flagsmith.models import AssignmentRequest
from backend.app.platform.assignments import AssignmentCacheService
from backend.app.platform.database import create_platform_engine, init_database
from backend.app.platform.errors import AssignmentResolutionFailedError
from backend.app.platform.experiment_sessions import ExperimentSessionService
from backend.app.platform.models import AssignmentRecord, SessionRecord
from backend.app.platform.services import PlatformExperimentService
from backend.app.schemas import EnforcementStrategy

FLAG = "toolshield_enforcement_strategy"
SECRET = "ser.mocked-sdk-key-12345"
_UNSET = object()


def mock_flag(value: Any = "task_contract", **overrides: Any) -> Any:
    values = {
        "value": value,
        "enabled": True,
        "is_default": False,
        "variant": "strategy-variant",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class MockedFlags:
    def __init__(self, flag: Any) -> None:
        self._flag = flag

    def get_flag(self, name: str) -> Any:
        if self._flag is None or name != FLAG:
            raise KeyError(name)
        return self._flag


class MockedFlagsmithClient:
    """Fake narrow SDK boundary; records every identity evaluation."""

    def __init__(self, flag: Any = _UNSET, *, error: Exception | None = None) -> None:
        self._flag = mock_flag() if flag is _UNSET else flag
        self._error = error
        self.calls: list[tuple[str, dict[str, str]]] = []

    def get_identity_flags(self, *, identifier: str, traits: dict[str, str]) -> Any:
        self.calls.append((identifier, dict(traits)))
        if self._error is not None:
            raise self._error
        return MockedFlags(self._flag)


@pytest.fixture()
def engine():
    created = create_platform_engine(":memory:")
    init_database(created)
    with SQLSession(created) as db:
        PlatformExperimentService().create(
            db, experiment_id="exp-lifecycle", name="Lifecycle"
        )
    yield created
    created.dispose()


def lifecycle(client: MockedFlagsmithClient) -> ExperimentSessionService:
    resolver = FlagsmithAssignmentResolver(
        client, clock=lambda: "2026-01-01T00:00:00+00:00"
    )
    return ExperimentSessionService(AssignmentCacheService(resolver))


class TestMockedAssignmentLifecycle:
    def test_identities_are_unique_across_sessions_and_stable_within_one(
        self, engine
    ) -> None:
        client = MockedFlagsmithClient()
        service = lifecycle(client)
        with SQLSession(engine) as db:
            first = service.create(db, experiment_id="exp-lifecycle")
            second = service.create(db, experiment_id="exp-lifecycle")
            assert first.identity_id != second.identity_id
            assert len(client.calls) == 2
            first_identity = first.identity_id
            first_assignment = service.assigned_variant(db, first.id)
            second_assignment = service.assigned_variant(db, first.id)
            assert first_assignment == second_assignment
            assert first_identity == db.get(SessionRecord, first.id).identity_id
            assert len(client.calls) == 2  # no re-evaluation on reads

    def test_source_trait_is_sent_and_variant_is_evaluated_once(self, engine) -> None:
        client = MockedFlagsmithClient(mock_flag("adaptive_guard"))
        service = lifecycle(client)
        with SQLSession(engine) as db:
            session = service.create(db, experiment_id="exp-lifecycle")
            assert client.calls == [
                (
                    session.identity_id,
                    {"experiment_id": session.identity_id, "source": "experiment"},
                )
            ]
            assigned = service.assigned_variant(db, session.id)
            assert assigned.variant is EnforcementStrategy.ADAPTIVE_GUARD
            assert assigned.externally_assigned is True
            assert session.variant is EnforcementStrategy.ADAPTIVE_GUARD
            assert len(client.calls) == 1

    def test_assignment_provenance_is_persisted_on_session(self, engine) -> None:
        service = lifecycle(MockedFlagsmithClient(mock_flag("permission_only")))
        with SQLSession(engine) as db:
            session = service.create(db, experiment_id="exp-lifecycle")
            db.refresh(session)
            assignment = db.exec(select(AssignmentRecord)).one()
            assert session.assignment_id == assignment.id
            assert session.assignment_fingerprint == assignment.assignment_fingerprint
            assert session.config_fingerprint == assignment.config_fingerprint
            assert session.flag_name == FLAG
            assert session.resolver_source == "flagsmith"
            assert session.assignment_resolved_at is not None

    @pytest.mark.parametrize(
        "flag",
        [
            None,
            mock_flag("not_a_strategy"),
            mock_flag(None),
            mock_flag(enabled=False),
            mock_flag(is_default=True),
            mock_flag(value=42),
        ],
    )
    def test_invalid_or_missing_variant_fails_closed(self, engine, flag) -> None:
        service = lifecycle(MockedFlagsmithClient(flag))
        with SQLSession(engine) as db:
            with pytest.raises(AssignmentResolutionFailedError):
                service.create(db, experiment_id="exp-lifecycle")
            assert db.exec(select(SessionRecord)).all() == []

    def test_flagsmith_unavailable_does_not_fall_back_to_local(self, engine) -> None:
        client = MockedFlagsmithClient(
            error=RuntimeError(f"timeout with key {SECRET}")
        )
        service = lifecycle(client)
        with SQLSession(engine) as db:
            with pytest.raises(AssignmentResolutionFailedError) as caught:
                service.create(db, experiment_id="exp-lifecycle")
            assert SECRET not in str(caught.value)
            assert db.exec(select(SessionRecord)).all() == []
            assert db.exec(select(AssignmentRecord)).all() == []

    def test_local_resolver_is_not_presented_as_external_assignment(
        self, engine
    ) -> None:
        local = ExperimentSessionService(
            AssignmentCacheService(LocalAssignmentResolver())
        )
        with SQLSession(engine) as db:
            with pytest.raises(AssignmentResolutionFailedError):
                local.create(db, experiment_id="exp-lifecycle")
            assert db.exec(select(SessionRecord)).all() == []
            assert db.exec(select(AssignmentRecord)).all() == []

        explicit = ExperimentSessionService(
            AssignmentCacheService(LocalAssignmentResolver()),
            allow_local_assignment=True,
        )
        with SQLSession(engine) as db:
            session = explicit.create(db, experiment_id="exp-lifecycle")
            assigned = explicit.assigned_variant(db, session.id)
            assert assigned.resolver_source == "local"
            assert assigned.externally_assigned is False

    def test_config_change_does_not_reassign(self, engine) -> None:
        client = MockedFlagsmithClient()
        service = lifecycle(client)
        with SQLSession(engine) as db:
            first = service.create(
                db,
                experiment_id="exp-lifecycle",
                config_fingerprint="sha256:v1",
            )
            with pytest.raises(Exception):
                service.create(
                    db,
                    experiment_id="exp-lifecycle",
                    config_fingerprint="sha256:v2",
                    identity_id=first.identity_id,
                )
            # The original identity is unchanged and was evaluated only once.
            assert len(client.calls) == 1
            assert db.exec(select(AssignmentRecord)).one().config_fingerprint == "sha256:v1"

    def test_request_rejects_source_as_identity_attribute(self) -> None:
        with pytest.raises(ValueError):
            AssignmentRequest(
                experiment_id="exp",
                flag_name=FLAG,
                environment_ref="production",
                identity_attribute="source",
                supported_variants=tuple(EnforcementStrategy),
            )

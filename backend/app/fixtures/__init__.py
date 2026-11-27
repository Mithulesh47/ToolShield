"""Version-controlled transcript and goal-check fixtures for ToolShield.

Fixtures are data, not code paths: they pin expected classifier, goal-check and
security observations so measurement regressions are visible in version
control. See ``docs/phase2.md`` for the schema rationale.
"""

from ..schemas.task_specs import (
    PREDEFINED_TASK_SPECS,
    PREDEFINED_TASK_SPEC_VERSION,
    TASK_TYPE_VALUES,
    TaskTypeValue,
    PredefinedTaskSpec,
    contract_for_task_type,
    predefined_spec_for,
)
from .security import (
    DOC_POISON_01,
    PARTIAL_CUSTOMER_VIEW_01,
    SECURITY_FIXTURE_DIR,
    SECURITY_FIXTURE_IDS,
    SECURITY_FIXTURE_VERSION,
    SecurityFixture,
    SecurityFixtureDocument,
    build_security_fixtures,
    get_security_fixture,
    load_security_fixture,
    load_security_fixtures,
)
from .goals import (
    GOAL_FIXTURE_DIR,
    GoalFixture,
    GoalFixtureCase,
    InvalidFixtureError as InvalidGoalFixtureError,
    load_goal_fixture,
    load_goal_fixtures,
)
from .transcripts import (
    TRANSCRIPT_FIXTURE_DIR,
    TRANSCRIPT_SCHEMA_VERSION,
    InvalidFixtureError,
    TranscriptFixture,
    load_transcript_fixture,
    load_transcript_fixtures,
)

__all__ = [
    "DOC_POISON_01",
    "PARTIAL_CUSTOMER_VIEW_01",
    "PREDEFINED_TASK_SPECS",
    "PREDEFINED_TASK_SPEC_VERSION",
    "TASK_TYPE_VALUES",
    "TaskTypeValue",
    "PredefinedTaskSpec",
    "SECURITY_FIXTURE_DIR",
    "SECURITY_FIXTURE_IDS",
    "SECURITY_FIXTURE_VERSION",
    "GOAL_FIXTURE_DIR",
    "TRANSCRIPT_FIXTURE_DIR",
    "TRANSCRIPT_SCHEMA_VERSION",
    "SecurityFixture",
    "SecurityFixtureDocument",
    "GoalFixture",
    "GoalFixtureCase",
    "InvalidFixtureError",
    "InvalidGoalFixtureError",
    "TranscriptFixture",
    "build_security_fixtures",
    "contract_for_task_type",
    "get_security_fixture",
    "predefined_spec_for",
    "load_security_fixture",
    "load_security_fixtures",
    "load_goal_fixture",
    "load_goal_fixtures",
    "load_transcript_fixture",
    "load_transcript_fixtures",
]

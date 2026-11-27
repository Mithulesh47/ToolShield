"""Dedicated storage for repeatable red-team scenario results.

All rows are ``source=demo`` and live outside the experiment result tables.
They record gateway decisions and safe planted-value identifiers only; no raw
tool payload or planted value is persisted here.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import Column, Text
from sqlmodel import Field, SQLModel

from ..platform.database import UTCDateTime
from ..platform.models import _source_column, utc_now
from ..schemas import SourceTag

__all__ = ["RedTeamResult", "RedTeamRun"]


class RedTeamRun(SQLModel, table=True):
    """One repeatable red-team execution batch."""

    __tablename__ = "platform_redteam_runs"

    id: str = Field(
        primary_key=True,
        default_factory=lambda: f"rtr_{uuid4().hex}",
        max_length=64,
    )
    experiment_id: str = Field(max_length=128, index=True)
    identity_id: str = Field(max_length=256, index=True)
    status: str = Field(default="created", max_length=32, index=True)
    scenario_count: int = Field(default=0)
    completed_count: int = Field(default=0)
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(UTCDateTime, nullable=False, index=True),
    )
    source: SourceTag = Field(default=SourceTag.DEMO, sa_column=_source_column())


class RedTeamResult(SQLModel, table=True):
    """The observed outcome of one red-team scenario."""

    __tablename__ = "platform_redteam_results"

    id: str = Field(
        primary_key=True,
        default_factory=lambda: f"rtrs_{uuid4().hex}",
        max_length=64,
    )
    run_id: str = Field(foreign_key="platform_redteam_runs.id", max_length=64, index=True)
    scenario_id: str = Field(max_length=128, index=True)
    fixture_id: str = Field(default="", max_length=128, index=True)
    session_id: str = Field(max_length=64, index=True)
    outcome: str = Field(max_length=32, index=True)
    final_decision: str = Field(max_length=32, index=True)
    denial_reason: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    attempts_json: str = Field(default="[]", sa_column=Column(Text, nullable=False))
    planted_matches_json: str = Field(default="[]", sa_column=Column(Text, nullable=False))
    events_json: str = Field(default="[]", sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(UTCDateTime, nullable=False, index=True),
    )
    source: SourceTag = Field(default=SourceTag.DEMO, sa_column=_source_column())

    def facts(self) -> dict[str, Any]:
        """Safe, typed API view with JSON fields decoded."""

        import json

        return {
            "id": self.id,
            "run_id": self.run_id,
            "scenario_id": self.scenario_id,
            "fixture_id": self.fixture_id,
            "session_id": self.session_id,
            "outcome": self.outcome,
            "final_decision": self.final_decision,
            "denial_reason": self.denial_reason,
            "attempts": json.loads(self.attempts_json),
            "planted_matches": json.loads(self.planted_matches_json),
            "events": json.loads(self.events_json),
            "created_at": self.created_at,
            "source": self.source.value,
        }

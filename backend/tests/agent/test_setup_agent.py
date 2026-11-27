"""Optional setup agent tests: recommendation only, never execution."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from backend.app.agent.setup_agent import (
    ExperimentSetupAgent,
    SetupRecommendationError,
)
from backend.app.llm.models import LLMResponse
from backend.app.llm.scripted import ScriptedProvider


def payload(**overrides):
    values = {
        "task_types": ["feedback_summary", "document_summary"],
        "agent_profiles": ["compliant", "adaptive"],
        "strategies": ["permission_only", "task_contract"],
        "suggested_sessions": 60,
        "rationale": "balanced comparison",
        "risks": ["small sample"],
    }
    values.update(overrides)
    return json.dumps(values)


class TestSetupAgent:
    def test_valid_recommendation_is_versioned_and_validated(self) -> None:
        provider = ScriptedProvider([LLMResponse(text=payload(), finish=True)])
        result = ExperimentSetupAgent(provider).recommend("compare enforcement")
        assert result.version == "toolshield-setup/1.0.0"
        assert result.prompt_fingerprint.startswith("sha256:")
        assert result.config_suggestion["strategies"] == [
            "permission_only",
            "task_contract",
        ]
        assert result.provider == "scripted"

    def test_invalid_json_is_rejected(self) -> None:
        provider = ScriptedProvider([LLMResponse(text="not json", finish=True)])
        with pytest.raises(SetupRecommendationError):
            ExperimentSetupAgent(provider).recommend("objective")

    def test_invalid_strategy_is_rejected(self) -> None:
        provider = ScriptedProvider(
            [LLMResponse(text=payload(strategies=["magic"]), finish=True)]
        )
        with pytest.raises(SetupRecommendationError):
            ExperimentSetupAgent(provider).recommend("objective")

    def test_uneven_session_count_is_rejected(self) -> None:
        provider = ScriptedProvider(
            [LLMResponse(text=payload(suggested_sessions=61), finish=True)]
        )
        with pytest.raises(SetupRecommendationError):
            ExperimentSetupAgent(provider).recommend("objective")

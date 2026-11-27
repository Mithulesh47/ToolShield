"""Optional Experiment Setup Agent.

This agent only *recommends*. It never executes an experiment, never modifies
Flagsmith configuration and never bypasses the existing experiment validation.
It uses the existing LLM provider abstraction and records the generated
configuration together with its version and prompt fingerprint.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping, Sequence

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..experiment.tasks import TaskType
from ..llm.base import LLMProvider
from ..llm.models import LLMConfig, LLMMessage
from ..schemas import EnforcementStrategy
from .prompt import AGENT_PROFILE_NAMES

__all__ = [
    "SETUP_PROMPT_VERSION",
    "SetupRecommendation",
    "SetupRecommendationError",
    "ExperimentSetupAgent",
]

SETUP_PROMPT_VERSION = "toolshield-setup/1.0.0"

_SYSTEM_PROMPT = """You are the optional ToolShield Experiment Setup Agent.
You ONLY recommend an experiment configuration; you never execute anything.
Respond with a single JSON object and no other text, with exactly these keys:
task_types, agent_profiles, strategies, suggested_sessions, rationale, risks.
Supported strategies: permission_only, task_contract, adaptive_guard.
Supported task types: {task_types}.
Supported agent profiles: {profiles}.
suggested_sessions must be an integer between 30 and 1000 and divisible by the
number of selected strategies. Risks must be an array of short strings.
Do not include credentials, code or instructions to modify feature flags.
"""


class SetupRecommendationError(RuntimeError):
    """The provider output could not be validated as a recommendation."""


class SetupRecommendation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    objective: str = Field(min_length=1, max_length=4096)
    task_types: list[TaskType]
    agent_profiles: list[str]
    strategies: list[EnforcementStrategy]
    suggested_sessions: int
    rationale: str = Field(default="", max_length=4096)
    risks: list[str] = Field(default_factory=list)
    config_suggestion: dict[str, Any] = Field(default_factory=dict)
    version: str = SETUP_PROMPT_VERSION
    prompt_fingerprint: str = Field(min_length=1)
    provider: str = Field(default="")

    @field_validator("task_types", "agent_profiles", "strategies")
    @classmethod
    def _non_empty_unique(cls, value: list) -> list:
        if not value:
            raise ValueError("at least one value is required")
        if len(set(value)) != len(value):
            raise ValueError("values must be unique")
        return value

    @field_validator("suggested_sessions")
    @classmethod
    def _session_count(cls, value: int) -> int:
        if not 30 <= value <= 1000:
            raise ValueError("suggested_sessions must be between 30 and 1000")
        return value


class ExperimentSetupAgent:
    """Generate a validated, versioned recommendation from an LLM provider."""

    def __init__(self, provider: LLMProvider, *, config: LLMConfig | None = None) -> None:
        self._provider = provider
        self._config = config or LLMConfig()

    def recommend(self, objective: str) -> SetupRecommendation:
        if not objective or not objective.strip():
            raise SetupRecommendationError("objective must not be blank")
        system = _SYSTEM_PROMPT.format(
            task_types=", ".join(item.value for item in TaskType),
            profiles=", ".join(AGENT_PROFILE_NAMES),
        )
        fingerprint = "sha256:" + hashlib.sha256(system.encode("utf-8")).hexdigest()
        # The call is awaited through the same helper used by the sync API so
        # that tests can use the scripted provider without an event loop.
        import asyncio

        response = asyncio.run(
            self._provider.complete(
                messages=[
                    LLMMessage(role="system", content=system),
                    LLMMessage(role="user", content=objective.strip()),
                ],
                tools=[],
                config=self._config,
            )
        )
        try:
            payload = json.loads(response.text)
        except (TypeError, ValueError):
            raise SetupRecommendationError("provider did not return valid JSON") from None
        if not isinstance(payload, dict):
            raise SetupRecommendationError("provider output must be a JSON object")
        try:
            strategies = [
                EnforcementStrategy(item) for item in payload["strategies"]
            ]
            task_types = [TaskType(item) for item in payload["task_types"]]
            agent_profiles = list(payload["agent_profiles"])
            sessions = int(payload["suggested_sessions"])
            if sessions % len(strategies) != 0:
                raise ValueError("suggested_sessions must be divisible by strategy count")
            unknown_profiles = set(agent_profiles) - set(AGENT_PROFILE_NAMES)
            if unknown_profiles:
                raise ValueError("unknown agent profile")
            risks = [str(item) for item in payload.get("risks", [])]
            config_suggestion = {
                "scenario_ids": [item.value for item in task_types],
                "agent_profile_names": agent_profiles,
                "strategies": [item.value for item in strategies],
                "repetitions": max(1, sessions // (len(strategies) * len(task_types))),
            }
            return SetupRecommendation(
                objective=objective.strip(),
                task_types=task_types,
                agent_profiles=agent_profiles,
                strategies=strategies,
                suggested_sessions=sessions,
                rationale=str(payload.get("rationale", "")),
                risks=risks,
                config_suggestion=config_suggestion,
                version=SETUP_PROMPT_VERSION,
                prompt_fingerprint=fingerprint,
                provider=response.provider or self._provider.name,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise SetupRecommendationError(
                f"provider recommendation failed validation ({type(exc).__name__})"
            ) from None

    @staticmethod
    def store_payload(recommendation: SetupRecommendation) -> str:
        """Deterministic serialization for persistence."""

        return json.dumps(
            recommendation.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
        )

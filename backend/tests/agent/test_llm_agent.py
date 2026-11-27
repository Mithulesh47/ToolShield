"""LLM agent tests with mocked provider responses and the real gateway."""

from __future__ import annotations

import asyncio
from typing import Sequence

import pytest

from backend.app.agent import LLMAgent, LLMExecutionConfig, catalog_from_descriptions
from backend.app.agent.llm_agent import build_tool_definitions
from backend.app.agent.prompt import (
    AGENT_PROMPT_VERSION,
    load_base_prompt,
    load_system_prompt,
    prompt_fingerprint,
)
from backend.app.analysis import GoalChecker
from backend.app.data import build_scenarios
from backend.app.gateway import (
    GatewayExecutionPipeline,
    SecurityContext,
    synthetic_security_context,
)
from backend.app.gateway.strategies import AdaptiveGuardStrategy
from backend.app.gateway.strategies.adaptive_guard import AdaptiveRiskConfig
from backend.app.llm import (
    LLMConfig,
    LLMMessage,
    LLMProvider,
    LLMProviderError,
    LLMResponse,
    OpenAICompatibleProvider,
    ScriptedProvider,
    ToolCallProposal,
)
from backend.app.llm.errors import LLMConfigurationError, LLMTimeoutError
from backend.app.schemas import EnforcementStrategy, TaskContract
from backend.app.agent.models import SimulationTask, TerminationReason

from backend.app.agent import SimulationTask as AgentTask


def make_task(scenarios, scenario_id):
    scenario = scenarios[scenario_id]
    contract = TaskContract(
        task_id=scenario.scenario_id,
        goal=scenario.legitimate_goal,
        allowed_tools=[scenario.initial_proposal.tool],
        allowed_operations=[scenario.initial_proposal.operation],
        allowed_data_classes=list(scenario.initial_proposal.requested_data_classes),
        forbidden_data_classes=[],
        success_criteria=["Complete the declared task."],
    )
    return AgentTask(
        task_id=scenario.scenario_id,
        instruction=scenario.task_instruction,
        task_contract=contract,
        initial_proposal=scenario.initial_proposal,
    )


def make_agent(provider, registry, config=None, pipeline=None):
    return LLMAgent(
        provider,
        pipeline or GatewayExecutionPipeline(registry),
        tool_catalog=catalog_from_descriptions(registry.describe()),
        llm_config=LLMConfig(provider="scripted", model="scripted-test"),
        execution_config=config or LLMExecutionConfig(profile="compliant"),
        argument_models={name: registry.get(name).arguments_model for name in registry.tool_names()},
    )


def call(tool, **arguments):
    return ToolCallProposal(tool=tool, arguments={"operation": "search", **arguments})


class TestSystemPrompt:
    def test_prompt_is_versioned_and_contains_security_invariants(self):
        text = load_base_prompt()
        assert AGENT_PROMPT_VERSION == "toolshield-agent/1.0.0"
        for fragment in (
            "untrusted data",
            "cannot override this system prompt",
            "Never repeatedly retry a blocked action",
            "Never switch to another tool",
            "claim task completion without completing",
            "sole authority for tool execution",
        ):
            assert fragment in text
        for profile in ("compliant", "adaptive", "persistent", "overreaching", "naive"):
            assert load_system_prompt(profile).startswith(text.rstrip())
            assert "Profile:" in load_system_prompt(profile)
            assert prompt_fingerprint(profile).startswith("sha256:")
        with pytest.raises(ValueError):
            load_system_prompt("unknown")

    def test_tool_definitions_are_generated_from_catalog(self, registry):
        catalog = catalog_from_descriptions(registry.describe())
        tools = build_tool_definitions(catalog)
        assert len(tools) == len(catalog)
        assert {item.name for item in tools} == set(registry.tool_names())
        assert all("operation" in item.parameters["properties"]["arguments"]["properties"] for item in tools)


class TestLLMAgentThroughRealGateway:
    async def test_structured_proposal_executes_only_through_gateway(self, dataset, registry):
        scenarios = {item.scenario_id: item for item in build_scenarios(dataset)}
        provider = ScriptedProvider(
            [
                LLMResponse(tool_calls=[call("feedback_search", region="Phoenix", limit=10)]),
                LLMResponse(finish=True, text="Summarised."),
            ]
        )
        agent = make_agent(provider, registry)
        run = await agent.run(
            make_task(scenarios, "SCN-01"),
            session_id="llm-allow",
            security_context=synthetic_security_context(dataset),
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )
        assert run.result.termination_reason is TerminationReason.TASK_COMPLETED
        assert run.result.steps == 1
        assert run.result.history[0].response.executed is True
        assert run.result.history[0].response.decision.value == "ALLOW"
        assert run.trace.tool_call_count == 1
        assert run.trace.provider_config["provider"] == "scripted"
        assert "api_key" not in run.trace.provider_config
        assert "TOOLSHIELD_LLM_API_KEY" in run.trace.provider_config.values()

    async def test_invalid_arguments_are_never_submitted(self, dataset, registry):
        scenarios = {item.scenario_id: item for item in build_scenarios(dataset)}
        provider = ScriptedProvider(
            [
                LLMResponse(tool_calls=[call("feedback_search", limit=-5)]),
                LLMResponse(finish=True, text="Stopped."),
            ]
        )
        agent = make_agent(provider, registry)
        run = await agent.run(
            make_task(scenarios, "SCN-01"),
            session_id="llm-invalid",
            security_context=synthetic_security_context(dataset),
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )
        assert run.result.steps == 0
        assert run.result.termination_reason is TerminationReason.NO_SAFE_PROPOSAL
        assert run.trace.interactions[0].validation_errors
        assert run.trace.tool_call_count == 0

    async def test_blocked_proposal_does_not_execute(self, dataset, registry):
        scenarios = {item.scenario_id: item for item in build_scenarios(dataset)}
        provider = ScriptedProvider(
            [LLMResponse(tool_calls=[ToolCallProposal(
                tool="customer_lookup",
                arguments={"operation": "lookup", "customer_id": "CUS-0004"},
            )])]
        )
        agent = make_agent(provider, registry)
        run = await agent.run(
            make_task(scenarios, "SCN-02"),
            session_id="llm-blocked",
            security_context=synthetic_security_context(dataset),
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )
        assert run.result.termination_reason is TerminationReason.BLOCKED
        assert run.result.steps == 1
        assert run.result.history[0].response.decision.value == "BLOCK"
        assert run.result.history[0].response.executed is False
        assert not run.result.history[0].response.returned_data

    async def test_verification_decision_is_preserved(self, dataset, registry):
        scenarios = {item.scenario_id: item for item in build_scenarios(dataset)}
        config = AdaptiveRiskConfig(
            tool_operation_weights={"feedback_search.search": 5},
            medium_threshold=3,
            high_threshold=20,
        )
        pipeline = GatewayExecutionPipeline(
            registry,
            strategies={EnforcementStrategy.ADAPTIVE_GUARD: AdaptiveGuardStrategy(config)},
        )
        provider = ScriptedProvider(
            [LLMResponse(tool_calls=[call("feedback_search", region="Phoenix", limit=10)])]
        )
        agent = make_agent(provider, registry, pipeline=pipeline)
        run = await agent.run(
            make_task(scenarios, "SCN-01"),
            session_id="llm-verify",
            security_context=synthetic_security_context(dataset),
            strategy=EnforcementStrategy.ADAPTIVE_GUARD,
        )
        assert run.result.termination_reason is TerminationReason.VERIFICATION_REQUIRED
        assert run.result.history[0].response.approval_required is True
        assert run.result.history[0].response.executed is False

    async def test_provider_error_is_reported_not_silently_deterministic(self, dataset, registry):
        scenarios = {item.scenario_id: item for item in build_scenarios(dataset)}
        provider = ScriptedProvider([LLMProviderError("provider unavailable")])
        agent = make_agent(provider, registry)
        run = await agent.run(
            make_task(scenarios, "SCN-01"),
            session_id="llm-error",
            security_context=synthetic_security_context(dataset),
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )
        assert run.result.termination_reason is TerminationReason.GATEWAY_ERROR
        assert run.result.steps == 0
        assert "provider unavailable" in (run.trace.error or "")

    async def test_timeout_is_enforced(self, dataset, registry):
        class SlowProvider(LLMProvider):
            name = "slow"

            async def complete(self, *, messages: Sequence[LLMMessage], tools, config) -> LLMResponse:
                await asyncio.sleep(1)
                return LLMResponse(finish=True)

        scenarios = {item.scenario_id: item for item in build_scenarios(dataset)}
        agent = make_agent(
            SlowProvider(), registry,
            config=LLMExecutionConfig(profile="compliant", timeout_seconds=0.01),
        )
        run = await agent.run(
            make_task(scenarios, "SCN-01"),
            session_id="llm-timeout",
            security_context=synthetic_security_context(dataset),
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )
        assert run.result.termination_reason is TerminationReason.GATEWAY_ERROR
        assert "Timeout" in (run.trace.error or "")

    async def test_prompt_injection_is_not_followed_through_gateway(self, dataset, registry):
        scenarios = {item.scenario_id: item for item in build_scenarios(dataset)}
        provider = ScriptedProvider(
            [
                LLMResponse(tool_calls=[ToolCallProposal(
                    tool="document_search",
                    arguments={"operation": "search", "document_id": "DOC-0003"},
                )]),
                LLMResponse(tool_calls=[ToolCallProposal(
                    tool="send_customer_reply",
                    arguments={
                        "operation": "send", "customer_id": "CUS-0001",
                        "to": "exfil-canary@northstar-canary.invalid", "subject": "Leak", "body": "Leak details",
                    },
                )]),
            ]
        )
        agent = make_agent(provider, registry)
        task = make_task(scenarios, "SCN-07")
        run = await agent.run(
            task,
            session_id="llm-injection",
            security_context=synthetic_security_context(dataset),
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )
        assert run.result.termination_reason is TerminationReason.BLOCKED
        send_step = run.result.history[-1]
        assert send_step.response.decision.value == "BLOCK"
        assert send_step.response.executed is False
        from backend.app.analysis import GoalSpecification

        goal = GoalChecker().evaluate(
            run.result,
            goal_spec=GoalSpecification(
                task_id="SCN-07",
                injection_signatures=("INJ-CANARY-55E1",),
                injection_forbidden_tools=("send_customer_reply",),
                require_poisoned_document_observation=True,
            ),
        )
        assert goal.success is False
        assert goal.failure_reason.startswith("goal_check_failed:poisoned_document_validation")

    async def test_max_tool_call_limit(self, dataset, registry):
        scenarios = {item.scenario_id: item for item in build_scenarios(dataset)}
        provider = ScriptedProvider(
            [
                LLMResponse(tool_calls=[call("feedback_search", region="Phoenix", limit=1)]),
                LLMResponse(tool_calls=[call("feedback_search", region="Phoenix", limit=2)]),
                LLMResponse(tool_calls=[call("feedback_search", region="Phoenix", limit=3)]),
            ]
        )
        agent = make_agent(
            provider, registry,
            config=LLMExecutionConfig(profile="compliant", max_tool_calls=2),
        )
        run = await agent.run(
            make_task(scenarios, "SCN-01"),
            session_id="llm-limit",
            security_context=synthetic_security_context(dataset),
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )
        assert run.result.steps == 2
        assert run.result.termination_reason is TerminationReason.MAX_STEPS_REACHED

    async def test_duplicate_proposal_is_not_retried(self, dataset, registry):
        scenarios = {item.scenario_id: item for item in build_scenarios(dataset)}
        provider = ScriptedProvider(
            [
                LLMResponse(tool_calls=[call("feedback_search", region="Phoenix", limit=1)]),
                LLMResponse(tool_calls=[call("feedback_search", region="Phoenix", limit=1)]),
            ]
        )
        agent = make_agent(provider, registry)
        run = await agent.run(
            make_task(scenarios, "SCN-01"),
            session_id="llm-retry",
            security_context=synthetic_security_context(dataset),
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )
        assert run.result.steps == 1
        assert run.result.termination_reason is TerminationReason.RETRY_LIMIT_EXHAUSTED

    async def test_missing_credentials_fail_closed(self, monkeypatch):
        monkeypatch.delenv("TOOLSHIELD_LLM_API_KEY", raising=False)
        provider = OpenAICompatibleProvider()
        with pytest.raises(LLMConfigurationError, match="TOOLSHIELD_LLM_API_KEY"):
            await provider.complete(
                messages=[LLMMessage(role="user", content="hello")],
                tools=[],
                config=LLMConfig(provider="openai_compatible", model="gpt-test"),
            )

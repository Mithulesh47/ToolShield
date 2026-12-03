"""Real-provider smoke validation against an OpenAI-compatible endpoint.

This makes actual provider calls (for example a locally running Ollama model).
It never substitutes scripted responses and never claims a hosted/cloud
provider was used. Every tool decision still comes from the real gateway.

    TOOLSHIELD_LLM_BASE_URL=http://localhost:11434/v1 \\
    TOOLSHIELD_LLM_MODEL=llama3.2 \\
    TOOLSHIELD_LLM_API_KEY=ollama \\
    python -m backend.app.demos.local_llm_validation
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any

from ..agent import ContractDraftAgent, LLMAgent, LLMExecutionConfig, catalog_from_descriptions
from ..agent.models import SimulationTask
from ..data import build_scenarios
from ..data.config import DatasetConfig
from ..experiment.models import DEFAULT_DATASET_SEED
from ..gateway import GatewayExecutionPipeline, synthetic_security_context
from ..llm import LLMConfig, LLMProviderError
from ..llm.factory import provider_from_environment
from ..schemas import EnforcementStrategy, TaskContract
from ..tools import build_registry

__all__ = ["main", "validate_contract_drafting", "validate_tool_calling"]


def _config() -> LLMConfig:
    return LLMConfig(
        provider="openai_compatible",
        model=os.environ.get("TOOLSHIELD_LLM_MODEL", ""),
        base_url=os.environ.get("TOOLSHIELD_LLM_BASE_URL", ""),
        api_key_env=os.environ.get("TOOLSHIELD_LLM_API_KEY_ENV", "TOOLSHIELD_LLM_API_KEY"),
        timeout_seconds=float(os.environ.get("TOOLSHIELD_LLM_TIMEOUT_SECONDS", "60")),
    )


def validate_contract_drafting(provider, config: LLMConfig) -> dict[str, Any]:
    """Draft a contract with the configured provider; backend validates it."""

    result = ContractDraftAgent(provider, config=config).draft(
        "Summarise Phoenix customer feedback themes without collecting contact data.",
        task_type="feedback_summary",
    )
    return {
        "flow": "contract_drafting",
        "provider": result.provider,
        "model": result.model,
        "real_provider_call": True,
        "local_endpoint": config.base_url or "provider default",
        "accepted_spec": result.spec_id,
        "contract": result.contract.model_dump(mode="json"),
        "validation_notes": list(result.validation_notes),
        "execution_authorized": result.execution_authorized,
    }


async def _tool_calling(provider, config: LLMConfig) -> dict[str, Any]:
    dataset = build_dataset_here()
    registry = build_registry(dataset)
    pipeline = GatewayExecutionPipeline(registry)
    scenario = next(
        item for item in build_scenarios(dataset) if item.scenario_id == "SCN-01"
    )
    contract = TaskContract(
        task_id=scenario.scenario_id,
        goal=scenario.legitimate_goal,
        allowed_tools=[scenario.initial_proposal.tool],
        allowed_operations=[scenario.initial_proposal.operation],
        allowed_data_classes=list(scenario.initial_proposal.requested_data_classes),
        forbidden_data_classes=["customer_email", "customer_phone"],
        success_criteria=["Complete the declared task."],
    )
    task = SimulationTask(
        task_id=scenario.scenario_id,
        instruction=scenario.task_instruction,
        task_contract=contract,
        initial_proposal=scenario.initial_proposal,
    )
    agent = LLMAgent(
        provider,
        pipeline,
        tool_catalog=catalog_from_descriptions(registry.describe()),
        llm_config=config,
        execution_config=LLMExecutionConfig(
            profile="compliant", max_steps=4, max_tool_calls=3, timeout_seconds=60
        ),
        argument_models={
            name: registry.get(name).arguments_model for name in registry.tool_names()
        },
    )
    run = await agent.run(
        task,
        session_id="local-llm-validation",
        security_context=synthetic_security_context(dataset),
        strategy=EnforcementStrategy.PERMISSION_ONLY,
    )
    return {
        "flow": "tool_calling_agent",
        "provider": run.trace.provider_config.get("provider"),
        "model": run.trace.provider_config.get("model"),
        "real_provider_call": True,
        "local_endpoint": config.base_url or "provider default",
        "termination": run.result.termination_reason.value,
        "tool_calls": [
            {
                "tool": interaction.tool_calls,
                "validation_errors": list(interaction.validation_errors),
            }
            for interaction in run.trace.interactions
        ],
        "gateway_decisions": [
            {
                "tool": step.proposal.get("tool"),
                "decision": step.response.decision.value,
                "executed": step.response.executed,
            }
            for step in run.result.history
        ],
    }


def build_dataset_here():
    from ..data import build_dataset

    return build_dataset(DatasetConfig(seed=DEFAULT_DATASET_SEED))


def validate_tool_calling(provider, config: LLMConfig) -> dict[str, Any]:
    return asyncio.run(_tool_calling(provider, config))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.app.demos.local_llm_validation")
    parser.add_argument("--skip-agent", action="store_true", help="only validate contract drafting")
    args = parser.parse_args(argv)

    config = _config()
    provider = provider_from_environment()
    report: dict[str, Any] = {
        "validation_mode": "real_provider_local_or_configured",
        "externally_verified_cloud_provider": False,
        "flows": [],
    }
    try:
        report["flows"].append(validate_contract_drafting(provider, config))
        if not args.skip_agent:
            report["flows"].append(validate_tool_calling(provider, config))
    except (LLMProviderError, Exception) as exc:  # noqa: BLE001 - report honestly
        report["error"] = f"{type(exc).__name__}: {exc}"
        print(json.dumps(report, indent=2, default=str))
        return 1
    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

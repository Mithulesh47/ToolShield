"""Composition helpers for batch executors and runner instances."""

from __future__ import annotations

from typing import Any, Sequence

from ..agent import ToolMetadata, catalog_from_descriptions
from ..data import DatasetConfig, build_dataset, build_scenarios
from ..gateway import GatewayExecutionPipeline, SecurityContext, synthetic_security_context
from ..llm import LLMProvider, build_provider
from ..platform.denials import DenialSetsTracker
from .batch import AsyncBatchRunner, SessionExecutor
from .batch_models import BatchConfig, ExecutionMode
from .executors import DeterministicSessionExecutor, LLMSessionExecutor
from .tasks import TaskSpec, build_task_specs

__all__ = ["build_batch_executor", "build_batch_runner", "build_batch_components"]


def build_batch_components(
    *, seed: int = 20261124
) -> tuple[Any, Any, GatewayExecutionPipeline, SecurityContext, tuple[TaskSpec, ...]]:
    """Build the real dataset, registry, gateway and task catalogue."""

    from ..tools import build_registry

    dataset = build_dataset(DatasetConfig(seed=seed))
    registry = build_registry(dataset)
    pipeline = GatewayExecutionPipeline(registry)
    context = synthetic_security_context(dataset)
    tasks = build_task_specs(build_scenarios(dataset))
    return dataset, registry, pipeline, context, tasks


def build_batch_executor(
    *,
    engine: Any,
    config: BatchConfig,
    tracker: DenialSetsTracker,
    registry: Any | None = None,
    pipeline: GatewayExecutionPipeline | None = None,
    security_context: SecurityContext | None = None,
    catalog: Sequence[ToolMetadata] | None = None,
    tasks: Sequence[TaskSpec] | None = None,
    provider: LLMProvider | None = None,
) -> SessionExecutor:
    """Construct an executor whose gateway is always the real pipeline."""

    if any(item is None for item in (registry, pipeline, security_context, tasks)):
        _, default_registry, default_pipeline, default_context, default_tasks = (
            build_batch_components()
        )
        registry = registry or default_registry
        pipeline = pipeline or default_pipeline
        security_context = security_context or default_context
        if tasks is None:
            tasks = default_tasks
    assert registry is not None and pipeline is not None and security_context is not None
    resolved_catalog = tuple(
        catalog if catalog is not None else catalog_from_descriptions(registry.describe())
    )
    common = dict(
        engine=engine,
        pipeline=pipeline,
        security_context=security_context,
        denial_tracker=tracker,
        catalog=resolved_catalog,
        tasks_by_id={item.task_id: item for item in tasks},
        registry=registry,
    )
    if config.execution_mode is ExecutionMode.DETERMINISTIC:
        return DeterministicSessionExecutor(**common)
    llm_config = config.llm_config
    if llm_config is None:
        raise ValueError("LLM execution requires an llm_config")
    return LLMSessionExecutor(
        **common,
        provider=provider if provider is not None else build_provider(llm_config),
        llm_config=llm_config,
    )


def build_batch_runner(
    *,
    engine: Any,
    tracker: DenialSetsTracker | None = None,
    provider: LLMProvider | None = None,
    tasks: Sequence[TaskSpec] | None = None,
    registry: Any | None = None,
    pipeline: GatewayExecutionPipeline | None = None,
    security_context: SecurityContext | None = None,
) -> AsyncBatchRunner:
    """Build a runner whose executor is resolved from each persisted run."""

    denial_tracker = tracker or DenialSetsTracker()

    def factory(config: BatchConfig) -> SessionExecutor:
        return build_batch_executor(
            engine=engine,
            config=config,
            tracker=denial_tracker,
            registry=registry,
            pipeline=pipeline,
            security_context=security_context,
            tasks=tasks,
            provider=provider,
        )

    return AsyncBatchRunner(
        engine=engine,
        tracker=denial_tracker,
        executor_factory=factory,
        tasks=tasks,
    )

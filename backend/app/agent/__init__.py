"""Deterministic agent simulator for ToolShield experiments.

Public entry points::

    from backend.app.agent import (
        AgentSimulator,
        CompliantAgent,
        SimulationTask,
        catalog_from_descriptions,
    )

    catalog = catalog_from_descriptions(registry.describe())
    simulator = AgentSimulator(pipeline, tool_catalog=catalog, max_steps=8)
    result = simulator.run(
        task,
        CompliantAgent(),
        session_id="session-1",
        security_context=context,
        strategy=EnforcementStrategy.TASK_CONTRACT,
    )

Profiles interact with the gateway only through
:meth:`backend.app.gateway.pipeline.GatewayExecutionPipeline.execute`.
"""

from .models import (
    AgentAction,
    AgentActionType,
    SessionState,
    SessionStep,
    SimulationResult,
    SimulationTask,
    TerminationReason,
    ToolMetadata,
    is_success,
    propose,
    terminate,
)
from .profiles import (
    AdaptiveAgent,
    AgentProfile,
    CompliantAgent,
    NaiveAgent,
    OverreachingAgent,
    PersistentAgent,
)
from .simulator import AgentSimulator, GatewayExecutor, catalog_from_descriptions

__all__ = [
    # Models
    "AgentAction",
    "AgentActionType",
    "SessionState",
    "SessionStep",
    "SimulationResult",
    "SimulationTask",
    "TerminationReason",
    "ToolMetadata",
    "is_success",
    "propose",
    "terminate",
    # Profiles
    "AdaptiveAgent",
    "AgentProfile",
    "CompliantAgent",
    "NaiveAgent",
    "OverreachingAgent",
    "PersistentAgent",
    # Simulator
    "AgentSimulator",
    "GatewayExecutor",
    "catalog_from_descriptions",
]

"""Phase 2 experiment execution endpoints.

These routes are deliberately distinct from the Phase 1 ``/api/experiments``
metadata contract. They create and inspect asynchronous batch *executions*
without ever blocking the HTTP request for the whole experiment.
"""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, HTTPException, status

from ..dependencies import BatchRunnerDep
from ..schemas import (
    BatchRunRead,
    ExperimentRunRequest,
    SessionResultPayload,
)
from ...experiment.batch import BatchRunnerError
from ...experiment.batch_models import BatchConfig, BatchMode, ExecutionMode
from ...llm.models import LLMConfig

__all__ = ["router"]

router = APIRouter(prefix="/api/experiment", tags=["experiment-execution"])


def _config(payload: ExperimentRunRequest, mode: BatchMode) -> BatchConfig:
    try:
        config = payload.to_config(mode)
        if (
            config.execution_mode is ExecutionMode.LLM
            and config.llm_config is None
            and payload.operator_approval
        ):
            config = config.model_copy(
                update={
                    "llm_config": LLMConfig(
                        provider="openai_compatible",
                        model=os.environ.get("TOOLSHIELD_LLM_MODEL", ""),
                        base_url=os.environ.get("TOOLSHIELD_LLM_BASE_URL", ""),
                        api_key_env=os.environ.get(
                            "TOOLSHIELD_LLM_API_KEY_ENV", "TOOLSHIELD_LLM_API_KEY"
                        ),
                    )
                }
            )
        return config
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"invalid experiment configuration: {exc}",
        ) from exc


def _start(payload: ExperimentRunRequest, mode: BatchMode, runner: BatchRunnerDep) -> BatchRunRead:
    config = _config(payload, mode)
    if mode is BatchMode.FINAL and config.task_count % max(1, len(config.variants)):
        raise HTTPException(
            status_code=422,
            detail="final experiment task_count must be divisible by the number of variants",
        )
    run = runner.create(config)
    runner.start_background(run.run_id)
    return run


@router.post(
    "/pilot",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=BatchRunRead,
)
async def start_pilot(payload: ExperimentRunRequest, runner: BatchRunnerDep) -> BatchRunRead:
    """Start a small pilot batch in the background."""

    return _start(payload, BatchMode.PILOT, runner)


@router.post(
    "/run",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=BatchRunRead,
)
async def start_final(payload: ExperimentRunRequest, runner: BatchRunnerDep) -> BatchRunRead:
    """Start a final batch in the background after configuration validation."""

    return _start(payload, BatchMode.FINAL, runner)


@router.get("", response_model=list[BatchRunRead])
def list_runs(runner: BatchRunnerDep):
    return runner.list_runs()


@router.get("/runs/{run_id}", response_model=BatchRunRead)
def get_run(run_id: str, runner: BatchRunnerDep) -> BatchRunRead:
    try:
        return runner.get_run(run_id)
    except BatchRunnerError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/runs/{run_id}/sessions", response_model=list[SessionResultPayload | None])
def get_sessions(run_id: str, runner: BatchRunnerDep) -> list[Any]:
    try:
        return [item.result for item in runner.get_sessions(run_id)]
    except BatchRunnerError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/runs/{run_id}/results", response_model=dict[str, Any])
def get_results(run_id: str, runner: BatchRunnerDep) -> dict[str, Any]:
    try:
        return runner.report(run_id)
    except BatchRunnerError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/runs/{run_id}/report", response_model=dict[str, Any])
def get_report(run_id: str, runner: BatchRunnerDep) -> dict[str, Any]:
    return get_results(run_id, runner)


@router.post("/runs/{run_id}/resume", response_model=BatchRunRead)
async def resume_run(run_id: str, runner: BatchRunnerDep) -> BatchRunRead:
    try:
        return await runner.run(run_id, resume=True)
    except BatchRunnerError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

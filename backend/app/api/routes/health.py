"""Liveness and schema information."""

from __future__ import annotations

from fastapi import APIRouter

from ...platform.database import SCHEMA_VERSION
from ..schemas import HealthResponse

__all__ = ["router"]

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok", schema_version=SCHEMA_VERSION)

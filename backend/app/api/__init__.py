"""HTTP API layer for the ToolShield platform foundation.

The FastAPI application entry point is :mod:`backend.app.api.main`.
"""

from .main import app, create_app

__all__ = ["app", "create_app"]

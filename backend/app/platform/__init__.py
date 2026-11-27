"""Platform foundation: SQLModel persistence, canonicalization and tracking.

This package is intentionally separate from :mod:`backend.app.persistence`,
which owns the existing experiment/condition/aggregate SQLite schema. The
platform database stores API-facing records (experiments, sessions, tool calls
and events) without changing the experiment persistence contract.
"""

from .canonical import (
    canonicalize_route,
    canonicalize_tool_route,
    hash_arguments,
    normalize_arguments,
    serialize_arguments,
)
from .hashing import compute_value_id, is_value_id

__all__ = [
    "canonicalize_route",
    "canonicalize_tool_route",
    "compute_value_id",
    "hash_arguments",
    "is_value_id",
    "normalize_arguments",
    "serialize_arguments",
]

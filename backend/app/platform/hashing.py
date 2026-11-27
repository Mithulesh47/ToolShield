"""Deterministic SHA-256 identifiers for tool result values.

A ``value_id`` is a stable digest of one returned value. It lets the platform
correlate exposure and planted-value checks without logging raw sensitive
values. The digest is not a secret and must not be treated as encryption.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, time
from enum import Enum
from typing import Any

from .canonical import HASH_PREFIX

__all__ = ["VALUE_ID_PATTERN", "compute_value_id", "is_value_id"]

VALUE_ID_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        if isinstance(value, float):
            # Reject NaN/Infinity; json.dumps would otherwise emit non-JSON.
            if value != value or value in (float("inf"), float("-inf")):
                raise ValueError("value must be finite")
        return value
    if isinstance(value, Enum):
        return _json_value(value.value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    if isinstance(value, dict):
        return {
            str(key): _json_value(item)
            for key, item in sorted(value.items(), key=lambda item: str(item[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        normalized = [_json_value(item) for item in value]
        return sorted(
            normalized,
            key=lambda item: json.dumps(
                item, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            ),
        )
    if hasattr(value, "model_dump"):
        return _json_value(value.model_dump(mode="json"))
    raise TypeError(f"unsupported value type for value_id: {type(value).__name__}")


def compute_value_id(value: Any) -> str:
    """Return ``sha256:<hex>`` over a deterministic representation of value."""

    payload = json.dumps(
        _json_value(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return HASH_PREFIX + hashlib.sha256(payload).hexdigest()


def is_value_id(value: Any) -> bool:
    """Return True when ``value`` is a well-formed value_id."""

    return isinstance(value, str) and VALUE_ID_PATTERN.fullmatch(value) is not None

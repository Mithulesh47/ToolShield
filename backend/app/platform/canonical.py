"""Deterministic route canonicalization and argument hashing.

The canonicalizer is deliberately conservative: it removes only presentation
differences (leading/trailing slashes, duplicate separators, query ordering,
known resource aliases) and never rewrites values that could be
security-relevant. Arguments are never mutated; hashing works on a normalized
copy.

Canonical route examples::

    customer/123              -> /customers/123
    /customers/123/           -> /customers/123
    customer?id=123           -> /customers/123
    /customers?id=123&x=1     -> /customers/123?x=1

Tool routes are represented separately as ``/<tool>/<operation>``. Tool
arguments are hashed independently so a route and its arguments can be tracked
as two stable identifiers.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence, Set
from datetime import date, datetime, time
from enum import Enum
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

__all__ = [
    "HASH_PREFIX",
    "canonicalize_route",
    "canonicalize_tool_route",
    "hash_arguments",
    "normalize_arguments",
    "serialize_arguments",
]

HASH_PREFIX = "sha256:"

#: Singular/plural aliases for well-known route resources. Only exact alias
#: names are rewritten, so identifiers such as ``CUST-001`` keep their case.
_RESOURCE_ALIASES: dict[str, str] = {
    "account": "accounts",
    "accounts": "accounts",
    "customer": "customers",
    "customers": "customers",
    "document": "documents",
    "documents": "documents",
    "email": "emails",
    "emails": "emails",
    "feedback": "feedback",
    "invoice": "invoices",
    "invoices": "invoices",
    "note": "notes",
    "notes": "notes",
    "ticket": "tickets",
    "tickets": "tickets",
    "thread": "threads",
    "threads": "threads",
}

_COLLECTION_SEGMENTS = frozenset(_RESOURCE_ALIASES.values())


def _require_text(value: Any, *, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def _canonical_segment(segment: str) -> str:
    """Normalize a path segment without changing opaque identifiers."""

    value = segment.strip()
    if not value:
        return ""
    lowered = value.lower()
    return _RESOURCE_ALIASES.get(lowered, value)


def _canonical_identifier(value: Any, *, name: str) -> str:
    text = _require_text(value, name=name).lower()
    for character in (" ", "\t", "\n", "\r", "-"):
        text = text.replace(character, "_")
    if not text or text.startswith("_") or text.endswith("_") or "__" in text:
        raise ValueError(f"{name} is not a valid identifier: {value!r}")
    return text


def canonicalize_route(route: str) -> str:
    """Return a deterministic canonical representation of ``route``.

    Supports relative paths, absolute paths and absolute HTTP(S) URLs. Query
    parameters are sorted. A single ``id`` query parameter on a known
    collection path is folded into the path (``customer?id=123`` ->
    ``/customers/123``).
    """

    raw = _require_text(route, name="route")
    parsed = urlsplit(raw)

    origin = ""
    if parsed.scheme or parsed.netloc:
        scheme = parsed.scheme.lower()
        netloc = parsed.netloc.lower()
        if scheme and netloc:
            origin = f"{scheme}://{netloc}"
        elif scheme:
            origin = f"{scheme}:"

    path = parsed.path or "/"
    segments = [_canonical_segment(item) for item in path.split("/") if item.strip()]

    query_pairs = [
        (str(key).strip().lower(), str(value).strip())
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
    ]

    # Fold a single id query parameter into a collection path. Multiple ids or
    # a non-collection path keep the query intact; ambiguity is never resolved
    # by guessing.
    id_values = [value for key, value in query_pairs if key == "id"]
    if len(id_values) == 1 and segments and segments[-1] in _COLLECTION_SEGMENTS:
        segments.append(id_values[0])
        query_pairs = [(key, value) for key, value in query_pairs if key != "id"]

    canonical_path = "/" + "/".join(segments) if segments else "/"
    if origin:
        canonical_path = origin + canonical_path

    if query_pairs:
        ordered = sorted(query_pairs, key=lambda item: (item[0], item[1]))
        canonical_path += "?" + urlencode(ordered, doseq=True, quote_via=quote)
    return canonical_path


def canonicalize_tool_route(tool: str, operation: str) -> str:
    """Return the canonical route for a mock-tool call.

    Arguments are intentionally excluded; they are hashed independently with
    :func:`hash_arguments`. This keeps a route stable across calls that target
    the same tool operation with different arguments.
    """

    tool_name = _canonical_identifier(tool, name="tool")
    operation_name = _canonical_identifier(operation, name="operation")
    return f"/{tool_name}/{operation_name}"


def _normalize_key(key: Any) -> str:
    if not isinstance(key, str):
        raise TypeError("argument keys must be strings")
    normalized = key.strip()
    if not normalized:
        raise ValueError("argument keys must not be blank")
    return normalized


def _normalize_value(value: Any) -> Any:
    """Return a JSON-compatible normalized copy of ``value``."""

    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("argument numbers must be finite")
        return value
    if isinstance(value, Enum):
        return _normalize_value(value.value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {
            _normalize_key(key): _normalize_value(item)
            for key, item in value.items()
        }
    if isinstance(value, (set, frozenset)):
        normalized = [_normalize_value(item) for item in value]
        return sorted(
            normalized,
            key=lambda item: json.dumps(
                item,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ),
        )
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_normalize_value(item) for item in value]
    if hasattr(value, "model_dump"):
        return _normalize_value(value.model_dump(mode="json"))
    raise TypeError(f"unsupported argument value type: {type(value).__name__}")


def normalize_arguments(arguments: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return a deep normalized copy of ``arguments``.

    Keys are whitespace-trimmed and recursively sorted by the serializer.
    Values are preserved except for enums/dates and non-JSON containers, which
    are converted to deterministic JSON-compatible forms. The input mapping is
    never mutated.
    """

    if arguments is None:
        return {}
    if not isinstance(arguments, Mapping):
        raise TypeError("arguments must be a mapping")
    normalized = _normalize_value(arguments)
    assert isinstance(normalized, dict)
    return normalized


def serialize_arguments(arguments: Mapping[str, Any] | None) -> str:
    """Serialize normalized arguments to deterministic compact JSON."""

    normalized = normalize_arguments(arguments)
    return json.dumps(
        normalized,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def hash_arguments(arguments: Mapping[str, Any] | None) -> str:
    """Return ``sha256:<hex>`` over deterministic normalized arguments."""

    payload = serialize_arguments(arguments).encode("utf-8")
    return HASH_PREFIX + hashlib.sha256(payload).hexdigest()

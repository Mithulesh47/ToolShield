"""Unit tests for route canonicalization and argument hashing."""

from __future__ import annotations

import copy

import pytest

from backend.app.platform.canonical import (
    canonicalize_route,
    canonicalize_tool_route,
    hash_arguments,
    normalize_arguments,
    serialize_arguments,
)


class TestCanonicalizeRoute:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("customer/123", "/customers/123"),
            ("/customers/123", "/customers/123"),
            ("customer?id=123", "/customers/123"),
            ("/customers?id=123", "/customers/123"),
            ("/customers?id=123&include=email", "/customers/123?include=email"),
            ("/customers/123/", "/customers/123"),
            ("/customers//123", "/customers/123"),
            ("/Customer/123", "/customers/123"),
            ("/CUST-001", "/CUST-001"),
            ("/customers/123?b=2&a=1", "/customers/123?a=1&b=2"),
            (
                "https://API.Example.com/customer/123?b=2&a=1",
                "https://api.example.com/customers/123?a=1&b=2",
            ),
            ("/", "/"),
        ],
    )
    def test_equivalent_routes_are_canonical(self, raw: str, expected: str) -> None:
        assert canonicalize_route(raw) == expected

    def test_duplicate_id_query_is_not_guessed(self) -> None:
        assert canonicalize_route("/customers?id=1&id=2") == "/customers?id=1&id=2"

    def test_id_on_existing_record_is_preserved_as_query(self) -> None:
        assert canonicalize_route("/customers/123?id=456") == "/customers/123?id=456"

    @pytest.mark.parametrize("raw", ["", "   ", None, 123])
    def test_invalid_route_is_rejected(self, raw: object) -> None:
        with pytest.raises(ValueError):
            canonicalize_route(raw)  # type: ignore[arg-type]


class TestCanonicalizeToolRoute:
    @pytest.mark.parametrize(
        ("tool", "operation", "expected"),
        [
            ("customer_lookup", "lookup", "/customer_lookup/lookup"),
            (" Customer_Lookup ", " Lookup ", "/customer_lookup/lookup"),
            ("feedback-search", "search", "/feedback_search/search"),
            ("document_search", "search", "/document_search/search"),
        ],
    )
    def test_tool_route(self, tool: str, operation: str, expected: str) -> None:
        assert canonicalize_tool_route(tool, operation) == expected

    @pytest.mark.parametrize(
        ("tool", "operation"),
        [("", "search"), ("tool", ""), ("tool", "  "), ("tool", None)],
    )
    def test_invalid_tool_route_is_rejected(
        self, tool: object, operation: object
    ) -> None:
        with pytest.raises(ValueError):
            canonicalize_tool_route(tool, operation)  # type: ignore[arg-type]


class TestNormalizeArguments:
    def test_nested_key_order_is_normalized(self) -> None:
        first = {"b": 2, "a": {"z": 1, "y": [1, 2]}}
        second = {"a": {"y": [1, 2], "z": 1}, "b": 2}
        assert serialize_arguments(first) == serialize_arguments(second)
        assert hash_arguments(first) == hash_arguments(second)

    def test_key_whitespace_is_normalized(self) -> None:
        assert hash_arguments({" a ": 1}) == hash_arguments({"a": 1})

    def test_list_order_is_security_relevant(self) -> None:
        assert hash_arguments({"ids": [1, 2]}) != hash_arguments({"ids": [2, 1]})

    @pytest.mark.parametrize(
        "first,second",
        [
            ({"x": 1}, {"x": True}),
            ({"x": 1}, {"x": "1"}),
            ({"x": None}, {"x": False}),
            ({"x": 1.0}, {"x": 1}),
            ({"x": "A"}, {"x": "a"}),
        ],
    )
    def test_materially_different_values_hash_differently(
        self, first: dict, second: dict
    ) -> None:
        assert hash_arguments(first) != hash_arguments(second)

    def test_original_arguments_are_not_mutated(self) -> None:
        arguments = {"b": {"z": [1, 2]}, "a": 1}
        before = copy.deepcopy(arguments)
        normalized = normalize_arguments(arguments)
        hash_arguments(arguments)
        assert arguments == before
        normalized["a"] = 999
        assert arguments["a"] == 1

    def test_set_is_deterministic(self) -> None:
        assert hash_arguments({"ids": {"b", "a"}}) == hash_arguments(
            {"ids": {"a", "b"}}
        )

    def test_non_string_key_is_rejected(self) -> None:
        with pytest.raises(TypeError):
            normalize_arguments({1: "value"})  # type: ignore[dict-item]

    def test_blank_key_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            normalize_arguments({"   ": "value"})

    def test_non_finite_number_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            hash_arguments({"x": float("nan")})
        with pytest.raises(ValueError):
            hash_arguments({"x": float("inf")})

    def test_unsupported_value_is_rejected(self) -> None:
        with pytest.raises(TypeError):
            hash_arguments({"x": object()})

    def test_none_arguments_are_empty(self) -> None:
        assert normalize_arguments(None) == {}
        assert hash_arguments(None) == hash_arguments({})

    def test_hash_is_prefixed_sha256(self) -> None:
        digest = hash_arguments({"a": 1})
        assert digest.startswith("sha256:")
        assert len(digest) == len("sha256:") + 64

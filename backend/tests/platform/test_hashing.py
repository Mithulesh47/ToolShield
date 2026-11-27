"""Unit tests for deterministic value_id hashing."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from pydantic import BaseModel

from backend.app.platform.hashing import compute_value_id, is_value_id
from backend.app.schemas import DataItem
from backend.app.tools.types import FieldValue
from backend.app.data.classes import DataClass, RecordType


class ExampleModel(BaseModel):
    b: int
    a: str


class TestComputeValueId:
    def test_repeatable(self) -> None:
        assert compute_value_id("hello") == compute_value_id("hello")

    def test_different_values_differ(self) -> None:
        assert compute_value_id("hello") != compute_value_id("world")
        assert compute_value_id(1) != compute_value_id(True)
        assert compute_value_id(1) != compute_value_id("1")

    def test_dict_key_order_is_irrelevant(self) -> None:
        assert compute_value_id({"b": 2, "a": 1}) == compute_value_id(
            {"a": 1, "b": 2}
        )

    def test_list_order_is_relevant(self) -> None:
        assert compute_value_id([1, 2]) != compute_value_id([2, 1])

    def test_none_and_false_are_distinct(self) -> None:
        assert compute_value_id(None) != compute_value_id(False)

    def test_pydantic_model(self) -> None:
        assert compute_value_id(ExampleModel(b=2, a="x")) == compute_value_id(
            {"a": "x", "b": 2}
        )

    def test_datetime_is_deterministic(self) -> None:
        moment = datetime(2026, 1, 1, tzinfo=timezone.utc)
        assert compute_value_id(moment) == compute_value_id(moment.isoformat())

    def test_bytes_are_supported(self) -> None:
        assert compute_value_id(b"\x00\x01") == compute_value_id("0001")

    def test_non_finite_float_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            compute_value_id(float("nan"))

    def test_unsupported_type_is_rejected(self) -> None:
        with pytest.raises(TypeError):
            compute_value_id(object())

    def test_value_id_format(self) -> None:
        value_id = compute_value_id("x")
        assert is_value_id(value_id)
        assert not is_value_id("sha256:xyz")
        assert not is_value_id(None)


class TestToolIntegration:
    def test_field_value_payload_populates_value_id(self) -> None:
        from backend.app.tools.types import ToolResultPayload

        payload = ToolResultPayload(
            tool="feedback_search",
            operation="search",
            fields=[
                FieldValue(
                    record_type=RecordType.FEEDBACK,
                    record_id="feedback_001",
                    field="text",
                    data_class=DataClass.FEEDBACK_TEXT,
                    value="Delivery was delayed",
                )
            ],
        )

        result = payload.as_tool_result()
        item = result.items[0]
        assert isinstance(item, DataItem)
        assert item.value_id == compute_value_id("Delivery was delayed")
        assert is_value_id(item.value_id)

    def test_data_item_accepts_value_id(self) -> None:
        value_id = compute_value_id("x")
        item = DataItem(
            value="x",
            data_class="feedback_text",
            record_id="r",
            via_tool="t",
            value_id=value_id,
        )
        assert item.value_id == value_id

    def test_data_item_rejects_malformed_value_id(self) -> None:
        with pytest.raises(Exception):
            DataItem(
                value="x",
                data_class="feedback_text",
                record_id="r",
                via_tool="t",
                value_id="not-a-digest",
            )

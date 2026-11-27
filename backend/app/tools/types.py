"""Tool result types with field-level provenance."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..data.classes import DataClass, RecordType
from ..platform.hashing import compute_value_id
from ..schemas import DataItem, ToolResult

__all__ = ["FieldValue", "ToolError", "ToolResultPayload"]


class ToolError(Exception):
    """Deterministic, typed failure raised by a mock tool."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class FieldValue(BaseModel):
    """One returned field value and its explicit data class."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    record_type: RecordType
    record_id: str = Field(min_length=1)
    field: str = Field(min_length=1)
    data_class: DataClass
    value: Any


class ToolResultPayload(BaseModel):
    """Rich, field-level tool response used by the mock enterprise tools."""

    model_config = ConfigDict(extra="forbid")

    tool: str = Field(min_length=1)
    operation: str = Field(min_length=1)
    fields: list[FieldValue] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def exposure_classes(self) -> list[DataClass]:
        return sorted({field.data_class for field in self.fields}, key=lambda item: item.value)

    def record_ids(self) -> list[str]:
        seen: list[str] = []
        for field in self.fields:
            if field.record_id not in seen:
                seen.append(field.record_id)
        return seen

    def as_tool_result(self) -> ToolResult:
        """Flatten to the shared gateway-facing ``ToolResult`` schema."""

        items = [
            DataItem(
                value=field.value,
                data_class=field.data_class.value,
                record_id=field.record_id,
                via_tool=self.tool,
                value_id=compute_value_id(field.value),
            )
            for field in self.fields
        ]
        metadata = {
            **self.metadata,
            "fields": [
                {
                    "record_type": field.record_type.value,
                    "record_id": field.record_id,
                    "field": field.field,
                    "data_class": field.data_class.value,
                }
                for field in self.fields
            ],
        }
        return ToolResult(items=items, metadata=metadata)

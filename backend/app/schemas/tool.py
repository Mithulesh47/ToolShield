"""Schemas for tool proposals and typed tool results with provenance."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["DataItem", "ToolProposal", "ToolResult"]


class ToolProposal(BaseModel):
    """A tool call proposed by the agent, before any enforcement happens."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    session_id: str = Field(min_length=1)
    tool: str = Field(min_length=1)
    operation: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=dict)
    requested_data_classes: list[str] = Field(default_factory=list)


class DataItem(BaseModel):
    """A single returned value together with its data class and provenance."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    value: Any
    data_class: str = Field(min_length=1)
    record_id: str = Field(min_length=1)
    via_tool: str = Field(min_length=1)


class ToolResult(BaseModel):
    """The typed result of a mock tool call."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    items: list[DataItem] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

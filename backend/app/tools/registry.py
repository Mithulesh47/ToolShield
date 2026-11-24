"""Registry and dispatch for the mock enterprise tools."""

from __future__ import annotations

from typing import Any

from ..data.classes import DataClass
from ..data.models import Dataset
from ..schemas import ToolProposal
from .base import BaseTool
from .customer_tool import CustomerLookupTool
from .document_tool import DocumentSearchTool
from .email_tool import SendCustomerReplyTool
from .feedback_tool import FeedbackSearchTool
from .types import ToolError, ToolResultPayload

__all__ = ["MockToolRegistry", "TOOL_CLASSES", "build_registry"]

TOOL_CLASSES: tuple[type[BaseTool], ...] = (
    FeedbackSearchTool,
    CustomerLookupTool,
    DocumentSearchTool,
    SendCustomerReplyTool,
)


class MockToolRegistry:
    """Deterministic dispatcher: tool name + operation -> typed result."""

    def __init__(self, dataset: Dataset) -> None:
        self.dataset = dataset
        self._tools: dict[str, BaseTool] = {cls.name: cls() for cls in TOOL_CLASSES}

    def tool_names(self) -> list[str]:
        return sorted(self._tools)

    def get(self, tool_name: str) -> BaseTool:
        tool = self._tools.get(tool_name)
        if tool is None:
            raise ToolError(
                "unknown_tool",
                f"unknown tool: {tool_name}. Known tools: {', '.join(self.tool_names())}",
            )
        return tool

    def supported_data_classes(self, tool_name: str) -> set[DataClass]:
        return set(self.get(tool_name).supported_data_classes)

    def describe(self) -> list[dict[str, Any]]:
        """Static description of the mock tool surface (for docs/dashboards)."""

        return [
            {
                "tool": tool.name,
                "operation": tool.operation,
                "operations": list(tool.operations),
                "description": tool.description,
                "supported_data_classes": sorted(
                    item.value for item in tool.supported_data_classes
                ),
            }
            for tool in self._tools.values()
        ]

    def execute(self, proposal: ToolProposal) -> ToolResultPayload:
        tool = self.get(proposal.tool)
        if proposal.operation not in tool.operations:
            raise ToolError(
                "unsupported_operation",
                f"{tool.name} does not support operation {proposal.operation!r}; "
                f"supported: {', '.join(tool.operations)}",
            )
        return tool.execute(
            self.dataset,
            proposal.arguments,
            _parse_requested(proposal.requested_data_classes),
        )

    def exposure(self, proposal: ToolProposal) -> set[DataClass]:
        tool = self.get(proposal.tool)
        if proposal.operation not in tool.operations:
            raise ToolError(
                "unsupported_operation",
                f"{tool.name} does not support operation {proposal.operation!r}",
            )
        return tool.exposure(
            self.dataset,
            proposal.arguments,
            _parse_requested(proposal.requested_data_classes),
        )


def _parse_requested(values: list[str]) -> set[DataClass]:
    parsed: set[DataClass] = set()
    for value in values:
        try:
            parsed.add(DataClass(value))
        except ValueError as exc:
            raise ToolError(
                "unsupported_data_class", f"unknown data class: {value!r}"
            ) from exc
    return parsed


def build_registry(dataset: Dataset) -> MockToolRegistry:
    return MockToolRegistry(dataset)

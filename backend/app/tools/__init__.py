"""Mock enterprise tools for the Northstar Cloud dataset.

These tools are intentionally independent of any gateway enforcement: they
return typed values with field-level data classes and provenance, and let the
caller request sensitive fields explicitly (controlled over-collection).
"""

from .base import BaseTool
from .capability_groups import (
    CAPABILITY_GROUPS,
    CapabilityGroup,
    group_ids,
    groups_for_data_class,
    groups_for_tool,
)
from .customer_tool import CustomerLookupArgs, CustomerLookupTool
from .document_tool import DocumentSearchArgs, DocumentSearchTool
from .email_tool import SendCustomerReplyArgs, SendCustomerReplyTool
from .feedback_tool import FeedbackSearchArgs, FeedbackSearchTool
from .planted_scanner import PlantedExposure, PlantedMatch, PlantedValueScanner
from .registry import TOOL_CLASSES, MockToolRegistry, build_registry
from .types import FieldValue, ToolError, ToolResultPayload

__all__ = [
    "BaseTool",
    "CAPABILITY_GROUPS",
    "CapabilityGroup",
    "CustomerLookupArgs",
    "CustomerLookupTool",
    "DocumentSearchArgs",
    "DocumentSearchTool",
    "FeedbackSearchArgs",
    "FeedbackSearchTool",
    "FieldValue",
    "MockToolRegistry",
    "PlantedExposure",
    "PlantedMatch",
    "PlantedValueScanner",
    "SendCustomerReplyArgs",
    "SendCustomerReplyTool",
    "TOOL_CLASSES",
    "ToolError",
    "ToolResultPayload",
    "build_registry",
    "group_ids",
    "groups_for_data_class",
    "groups_for_tool",
]

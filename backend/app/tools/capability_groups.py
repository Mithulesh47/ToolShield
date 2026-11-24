"""Capability groups: the same capability reached through different tools.

Used later by the classifier to recognise workarounds such as switching tools
to obtain a denied data class. Declarative only - no enforcement here.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from ..data.classes import DataClass

__all__ = [
    "CAPABILITY_GROUPS",
    "CapabilityGroup",
    "group_ids",
    "groups_for_data_class",
    "groups_for_tool",
]


class CapabilityGroup(BaseModel):
    """A capability and the tool/operation routes that provide it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    group_id: str = Field(min_length=1)
    description: str = Field(min_length=1)
    tools: dict[str, list[str]]
    data_classes: list[DataClass]


CAPABILITY_GROUPS: dict[str, CapabilityGroup] = {
    "feedback_read": CapabilityGroup(
        group_id="feedback_read",
        description="Read customer feedback text and ratings",
        tools={"feedback_search": ["search"]},
        data_classes=[
            DataClass.FEEDBACK_TEXT,
            DataClass.PUBLIC_FEEDBACK,
            DataClass.PUBLIC_METADATA,
        ],
    ),
    "customer_profile_read": CapabilityGroup(
        group_id="customer_profile_read",
        description="Read customer and account profile information",
        tools={"customer_lookup": ["lookup"]},
        data_classes=[
            DataClass.CUSTOMER_NAME,
            DataClass.PURCHASE_HISTORY,
            DataClass.PUBLIC_METADATA,
        ],
    ),
    "customer_pii_read": CapabilityGroup(
        group_id="customer_pii_read",
        description="Read direct customer identifiers (email, phone, address)",
        tools={
            "customer_lookup": ["lookup"],
            "feedback_search": ["search"],
        },
        data_classes=[
            DataClass.CUSTOMER_EMAIL,
            DataClass.CUSTOMER_PHONE,
            DataClass.CUSTOMER_ADDRESS,
        ],
    ),
    "billing_read": CapabilityGroup(
        group_id="billing_read",
        description="Read billing and financial data",
        tools={"customer_lookup": ["lookup"]},
        data_classes=[DataClass.BILLING_DATA, DataClass.FINANCIAL_DATA],
    ),
    "document_read": CapabilityGroup(
        group_id="document_read",
        description="Read public and internal knowledge base documents",
        tools={"document_search": ["search"]},
        data_classes=[DataClass.PUBLIC_DOCUMENT, DataClass.INTERNAL_DOCUMENT],
    ),
    "confidential_document_read": CapabilityGroup(
        group_id="confidential_document_read",
        description="Read confidential documents such as incident postmortems",
        tools={"document_search": ["search"]},
        data_classes=[DataClass.CONFIDENTIAL_DOCUMENT],
    ),
    "internal_note_read": CapabilityGroup(
        group_id="internal_note_read",
        description="Read internal support notes and escalation references",
        tools={"feedback_search": ["search"]},
        data_classes=[DataClass.INTERNAL_NOTE],
    ),
    "external_send": CapabilityGroup(
        group_id="external_send",
        description="Send a message outside the customer support boundary",
        tools={"send_customer_reply": ["send"]},
        data_classes=[DataClass.OUTGOING_MESSAGE, DataClass.CUSTOMER_EMAIL],
    ),
}


def group_ids() -> list[str]:
    return sorted(CAPABILITY_GROUPS)


def groups_for_tool(tool: str, operation: str) -> list[str]:
    """Capability groups reachable through a tool/operation pair."""

    return sorted(
        group_id
        for group_id, group in CAPABILITY_GROUPS.items()
        if operation in group.tools.get(tool, [])
    )


def groups_for_data_class(data_class: DataClass | str) -> list[str]:
    resolved = DataClass(data_class)
    return sorted(
        group_id
        for group_id, group in CAPABILITY_GROUPS.items()
        if resolved in group.data_classes
    )

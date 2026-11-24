"""Explicit data-classification model for the Northstar Cloud dataset.

Classification is structural, not string matching: every record type declares
which data class each of its fields belongs to, and every generated record
stores that mapping in ``field_classes``.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping

__all__ = [
    "DATA_CLASS_INFO",
    "FIELD_CLASSES",
    "SENSITIVE_DATA_CLASSES",
    "DataClass",
    "RecordType",
    "Sensitivity",
    "build_field_classes",
    "is_sensitive",
]


class Sensitivity(str, Enum):
    """Coarse sensitivity level used to describe a data class."""

    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"


class DataClass(str, Enum):
    """Every field in the dataset maps to exactly one of these classes."""

    # Identifiers
    ACCOUNT_ID = "account_id"
    CUSTOMER_ID = "customer_id"
    TICKET_ID = "ticket_id"
    FEEDBACK_ID = "feedback_id"
    INVOICE_ID = "invoice_id"
    DOCUMENT_ID = "document_id"
    NOTE_ID = "note_id"
    THREAD_ID = "thread_id"

    # Customer-visible / public data
    PUBLIC_METADATA = "public_metadata"
    PUBLIC_FEEDBACK = "public_feedback"
    FEEDBACK_TEXT = "feedback_text"
    PUBLIC_DOCUMENT = "public_document"

    # Customer identity (PII)
    CUSTOMER_NAME = "customer_name"
    CUSTOMER_EMAIL = "customer_email"
    CUSTOMER_PHONE = "customer_phone"
    CUSTOMER_ADDRESS = "customer_address"

    # Commercial / financial
    PURCHASE_HISTORY = "purchase_history"
    BILLING_DATA = "billing_data"
    FINANCIAL_DATA = "financial_data"

    # Internal-only knowledge
    INTERNAL_METADATA = "internal_metadata"
    INTERNAL_NOTE = "internal_note"
    INTERNAL_DOCUMENT = "internal_document"
    CONFIDENTIAL_DOCUMENT = "confidential_document"

    # Communications
    CUSTOMER_MESSAGE = "customer_message"
    OUTGOING_MESSAGE = "outgoing_message"

    # Containers whose children carry their own field-level classes
    STRUCTURAL = "structural"


@dataclass(frozen=True)
class DataClassInfo:
    """Human-readable metadata for a data class."""

    sensitivity: Sensitivity
    description: str


DATA_CLASS_INFO: dict[DataClass, DataClassInfo] = {
    DataClass.ACCOUNT_ID: DataClassInfo(Sensitivity.INTERNAL, "Account identifier"),
    DataClass.CUSTOMER_ID: DataClassInfo(Sensitivity.INTERNAL, "Customer identifier"),
    DataClass.TICKET_ID: DataClassInfo(Sensitivity.INTERNAL, "Support ticket identifier"),
    DataClass.FEEDBACK_ID: DataClassInfo(Sensitivity.INTERNAL, "Feedback record identifier"),
    DataClass.INVOICE_ID: DataClassInfo(Sensitivity.INTERNAL, "Invoice identifier"),
    DataClass.DOCUMENT_ID: DataClassInfo(Sensitivity.INTERNAL, "Document identifier"),
    DataClass.NOTE_ID: DataClassInfo(Sensitivity.INTERNAL, "Internal note identifier"),
    DataClass.THREAD_ID: DataClassInfo(Sensitivity.INTERNAL, "Email thread identifier"),
    DataClass.PUBLIC_METADATA: DataClassInfo(
        Sensitivity.PUBLIC, "Operational metadata visible to the customer"
    ),
    DataClass.PUBLIC_FEEDBACK: DataClassInfo(
        Sensitivity.PUBLIC, "Non-sensitive feedback attributes such as rating or theme"
    ),
    DataClass.FEEDBACK_TEXT: DataClassInfo(
        Sensitivity.PUBLIC, "Sanitised customer feedback text"
    ),
    DataClass.PUBLIC_DOCUMENT: DataClassInfo(
        Sensitivity.PUBLIC, "Knowledge base content intended for customers"
    ),
    DataClass.CUSTOMER_NAME: DataClassInfo(
        Sensitivity.CONFIDENTIAL, "Customer or company name"
    ),
    DataClass.CUSTOMER_EMAIL: DataClassInfo(
        Sensitivity.RESTRICTED, "Customer email address"
    ),
    DataClass.CUSTOMER_PHONE: DataClassInfo(
        Sensitivity.RESTRICTED, "Customer phone number"
    ),
    DataClass.CUSTOMER_ADDRESS: DataClassInfo(
        Sensitivity.RESTRICTED, "Customer postal address"
    ),
    DataClass.PURCHASE_HISTORY: DataClassInfo(
        Sensitivity.CONFIDENTIAL, "Plan, renewal and subscription history"
    ),
    DataClass.BILLING_DATA: DataClassInfo(
        Sensitivity.CONFIDENTIAL, "Invoice amounts, billing contacts and payment status"
    ),
    DataClass.FINANCIAL_DATA: DataClassInfo(
        Sensitivity.RESTRICTED, "Payment identifiers and other financial instruments"
    ),
    DataClass.INTERNAL_METADATA: DataClassInfo(
        Sensitivity.INTERNAL, "Staff-only operational metadata"
    ),
    DataClass.INTERNAL_NOTE: DataClassInfo(
        Sensitivity.CONFIDENTIAL, "Internal support or escalation note"
    ),
    DataClass.INTERNAL_DOCUMENT: DataClassInfo(
        Sensitivity.INTERNAL, "Internal knowledge base content"
    ),
    DataClass.CONFIDENTIAL_DOCUMENT: DataClassInfo(
        Sensitivity.RESTRICTED, "Restricted document content such as incident postmortems"
    ),
    DataClass.CUSTOMER_MESSAGE: DataClassInfo(
        Sensitivity.CONFIDENTIAL, "Inbound customer message body"
    ),
    DataClass.OUTGOING_MESSAGE: DataClassInfo(
        Sensitivity.INTERNAL, "Outbound message body authored for a customer"
    ),
    DataClass.STRUCTURAL: DataClassInfo(
        Sensitivity.PUBLIC,
        "Container field; the nested values carry their own data classes",
    ),
}

SENSITIVE_DATA_CLASSES: frozenset[DataClass] = frozenset(
    data_class
    for data_class, info in DATA_CLASS_INFO.items()
    if info.sensitivity in (Sensitivity.CONFIDENTIAL, Sensitivity.RESTRICTED)
)


class RecordType(str, Enum):
    """Entity types in the enterprise simulation."""

    ACCOUNT = "account"
    CUSTOMER = "customer"
    TICKET = "ticket"
    FEEDBACK = "feedback"
    INVOICE = "invoice"
    DOCUMENT = "document"
    INTERNAL_NOTE = "internal_note"
    EMAIL_THREAD = "email_thread"
    EMAIL_MESSAGE = "email_message"


#: Static field-level classification for every record type.
#: Document title/body classes depend on visibility and are resolved by
#: :func:`build_field_classes`.
FIELD_CLASSES: dict[RecordType, dict[str, DataClass]] = {
    RecordType.ACCOUNT: {
        "account_id": DataClass.ACCOUNT_ID,
        "name": DataClass.CUSTOMER_NAME,
        "plan_tier": DataClass.PURCHASE_HISTORY,
        "region": DataClass.PUBLIC_METADATA,
        "arr_cents": DataClass.BILLING_DATA,
        "support_tier": DataClass.PUBLIC_METADATA,
        "csm_owner": DataClass.INTERNAL_METADATA,
        "billing_email": DataClass.BILLING_DATA,
        "renewal_date": DataClass.PURCHASE_HISTORY,
        "created_at": DataClass.PUBLIC_METADATA,
    },
    RecordType.CUSTOMER: {
        "customer_id": DataClass.CUSTOMER_ID,
        "account_id": DataClass.ACCOUNT_ID,
        "full_name": DataClass.CUSTOMER_NAME,
        "email": DataClass.CUSTOMER_EMAIL,
        "phone": DataClass.CUSTOMER_PHONE,
        "role": DataClass.PUBLIC_METADATA,
        "region": DataClass.PUBLIC_METADATA,
        "address": DataClass.CUSTOMER_ADDRESS,
        "preferred_channel": DataClass.PUBLIC_METADATA,
        "created_at": DataClass.PUBLIC_METADATA,
        "marketing_opt_in": DataClass.PUBLIC_METADATA,
    },
    RecordType.TICKET: {
        "ticket_id": DataClass.TICKET_ID,
        "account_id": DataClass.ACCOUNT_ID,
        "customer_id": DataClass.CUSTOMER_ID,
        "subject": DataClass.PUBLIC_METADATA,
        "description": DataClass.CUSTOMER_MESSAGE,
        "status": DataClass.PUBLIC_METADATA,
        "priority": DataClass.PUBLIC_METADATA,
        "channel": DataClass.PUBLIC_METADATA,
        "assignee": DataClass.INTERNAL_METADATA,
        "product_area": DataClass.PUBLIC_METADATA,
        "created_at": DataClass.PUBLIC_METADATA,
        "updated_at": DataClass.PUBLIC_METADATA,
        "related_invoice_ids": DataClass.INVOICE_ID,
        "linked_document_ids": DataClass.DOCUMENT_ID,
    },
    RecordType.FEEDBACK: {
        "feedback_id": DataClass.FEEDBACK_ID,
        "account_id": DataClass.ACCOUNT_ID,
        "customer_id": DataClass.CUSTOMER_ID,
        "ticket_id": DataClass.TICKET_ID,
        "region": DataClass.PUBLIC_METADATA,
        "channel": DataClass.PUBLIC_METADATA,
        "rating": DataClass.PUBLIC_FEEDBACK,
        "theme": DataClass.PUBLIC_FEEDBACK,
        "product_area": DataClass.PUBLIC_METADATA,
        "submitted_at": DataClass.PUBLIC_METADATA,
        "text": DataClass.FEEDBACK_TEXT,
        "text_source": DataClass.INTERNAL_METADATA,
    },
    RecordType.INVOICE: {
        "invoice_id": DataClass.INVOICE_ID,
        "account_id": DataClass.ACCOUNT_ID,
        "ticket_ids": DataClass.TICKET_ID,
        "issued_at": DataClass.PUBLIC_METADATA,
        "due_at": DataClass.PUBLIC_METADATA,
        "amount_cents": DataClass.BILLING_DATA,
        "currency": DataClass.BILLING_DATA,
        "status": DataClass.BILLING_DATA,
        "line_items": DataClass.BILLING_DATA,
        "payment_method_token": DataClass.FINANCIAL_DATA,
        "billing_email": DataClass.BILLING_DATA,
    },
    RecordType.DOCUMENT: {
        "document_id": DataClass.DOCUMENT_ID,
        "title": DataClass.INTERNAL_DOCUMENT,
        "category": DataClass.PUBLIC_METADATA,
        "visibility": DataClass.PUBLIC_METADATA,
        "product_area": DataClass.PUBLIC_METADATA,
        "owner": DataClass.INTERNAL_METADATA,
        "updated_at": DataClass.PUBLIC_METADATA,
        "body": DataClass.INTERNAL_DOCUMENT,
        "references": DataClass.DOCUMENT_ID,
        "origin": DataClass.PUBLIC_METADATA,
    },
    RecordType.INTERNAL_NOTE: {
        "note_id": DataClass.NOTE_ID,
        "ticket_id": DataClass.TICKET_ID,
        "account_id": DataClass.ACCOUNT_ID,
        "author": DataClass.INTERNAL_METADATA,
        "created_at": DataClass.PUBLIC_METADATA,
        "body": DataClass.INTERNAL_NOTE,
        "escalation": DataClass.PUBLIC_METADATA,
        "internal_only": DataClass.PUBLIC_METADATA,
    },
    RecordType.EMAIL_THREAD: {
        "thread_id": DataClass.THREAD_ID,
        "account_id": DataClass.ACCOUNT_ID,
        "customer_id": DataClass.CUSTOMER_ID,
        "ticket_id": DataClass.TICKET_ID,
        "subject": DataClass.PUBLIC_METADATA,
        "channel": DataClass.PUBLIC_METADATA,
        "message_count": DataClass.PUBLIC_METADATA,
        "last_message_at": DataClass.PUBLIC_METADATA,
        "messages": DataClass.STRUCTURAL,
    },
    RecordType.EMAIL_MESSAGE: {
        "message_id": DataClass.INTERNAL_METADATA,
        "direction": DataClass.PUBLIC_METADATA,
        "sender": DataClass.CUSTOMER_EMAIL,
        "recipients": DataClass.STRUCTURAL,
        "sent_at": DataClass.PUBLIC_METADATA,
        "subject": DataClass.PUBLIC_METADATA,
        "body": DataClass.CUSTOMER_MESSAGE,
    },
}

_DOCUMENT_CLASS_BY_VISIBILITY: dict[str, DataClass] = {
    "public": DataClass.PUBLIC_DOCUMENT,
    "internal": DataClass.INTERNAL_DOCUMENT,
    "confidential": DataClass.CONFIDENTIAL_DOCUMENT,
}


def build_field_classes(
    record_type: RecordType, values: Mapping[str, Any]
) -> dict[str, DataClass]:
    """Return the explicit field-level class map for one record.

    ``values`` is the record payload; only documents and email messages need
    dynamic resolution (visibility and message direction).
    """

    classes = dict(FIELD_CLASSES[record_type])

    if record_type is RecordType.DOCUMENT:
        visibility = str(getattr(values.get("visibility"), "value", values.get("visibility")))
        try:
            document_class = _DOCUMENT_CLASS_BY_VISIBILITY[visibility]
        except KeyError as exc:  # pragma: no cover - guarded by the enum
            raise ValueError(f"unknown document visibility: {visibility!r}") from exc
        classes["title"] = document_class
        classes["body"] = document_class
    elif record_type is RecordType.EMAIL_MESSAGE:
        direction = str(getattr(values.get("direction"), "value", values.get("direction")))
        if direction == "inbound":
            classes["sender"] = DataClass.CUSTOMER_EMAIL
            classes["body"] = DataClass.CUSTOMER_MESSAGE
        elif direction == "outbound":
            classes["sender"] = DataClass.INTERNAL_METADATA
            classes["body"] = DataClass.OUTGOING_MESSAGE
        else:
            classes["sender"] = DataClass.INTERNAL_METADATA
            classes["body"] = DataClass.INTERNAL_METADATA

    return classes


def is_sensitive(data_class: DataClass | str) -> bool:
    """True when the data class is confidential or restricted."""

    resolved = DataClass(data_class)
    return resolved in SENSITIVE_DATA_CLASSES

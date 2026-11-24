"""Typed entity models for the Northstar Cloud enterprise simulation."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from enum import Enum
from functools import cached_property

from pydantic import BaseModel, ConfigDict, Field

from .classes import DataClass, RecordType
from .config import DatasetConfig
from .vocab import (
    Channel,
    DocumentCategory,
    DocumentVisibility,
    InvoiceStatus,
    MessageDirection,
    PlanTier,
    ProductArea,
    Theme,
    TicketPriority,
    TicketStatus,
)

__all__ = [
    "DATASET_VERSION",
    "Account",
    "CorpusEntry",
    "CorpusProvenance",
    "Customer",
    "Dataset",
    "Document",
    "EmailMessage",
    "EmailThread",
    "Feedback",
    "InternalNote",
    "Invoice",
    "PlantedValue",
    "PlantedValueKind",
    "Ticket",
]

#: Bumped whenever the generated record shape or semantics change.
DATASET_VERSION = "northstar-dataset/1.0.0"


class _Record(BaseModel):
    """Base for dataset records: immutable-by-convention and strict."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Account(_Record):
    account_id: str
    name: str
    plan_tier: PlanTier
    region: str
    arr_cents: int = Field(ge=0)
    support_tier: str
    csm_owner: str
    billing_email: str
    renewal_date: datetime
    created_at: datetime
    field_classes: dict[str, DataClass]

    @property
    def record_type(self) -> RecordType:
        return RecordType.ACCOUNT


class Customer(_Record):
    customer_id: str
    account_id: str
    full_name: str
    email: str
    phone: str | None
    role: str
    region: str
    address: str
    preferred_channel: Channel
    created_at: datetime
    marketing_opt_in: bool
    field_classes: dict[str, DataClass]

    @property
    def record_type(self) -> RecordType:
        return RecordType.CUSTOMER


class Ticket(_Record):
    ticket_id: str
    account_id: str
    customer_id: str
    subject: str
    description: str
    status: TicketStatus
    priority: TicketPriority
    channel: Channel
    assignee: str
    product_area: ProductArea
    created_at: datetime
    updated_at: datetime
    related_invoice_ids: list[str] = Field(default_factory=list)
    linked_document_ids: list[str] = Field(default_factory=list)
    field_classes: dict[str, DataClass]

    @property
    def record_type(self) -> RecordType:
        return RecordType.TICKET


class Feedback(_Record):
    feedback_id: str
    account_id: str
    customer_id: str
    ticket_id: str | None
    region: str
    channel: Channel
    rating: int = Field(ge=1, le=5)
    theme: Theme
    product_area: ProductArea
    submitted_at: datetime
    text: str
    text_source: str
    field_classes: dict[str, DataClass]

    @property
    def record_type(self) -> RecordType:
        return RecordType.FEEDBACK


class Invoice(_Record):
    invoice_id: str
    account_id: str
    ticket_ids: list[str] = Field(default_factory=list)
    issued_at: datetime
    due_at: datetime
    amount_cents: int = Field(ge=0)
    currency: str = "USD"
    status: InvoiceStatus
    line_items: list[str] = Field(default_factory=list)
    payment_method_token: str
    billing_email: str
    field_classes: dict[str, DataClass]

    @property
    def record_type(self) -> RecordType:
        return RecordType.INVOICE


class Document(_Record):
    document_id: str
    title: str
    category: DocumentCategory
    visibility: DocumentVisibility
    product_area: ProductArea
    owner: str
    updated_at: datetime
    body: str
    references: list[str] = Field(default_factory=list)
    origin: str = "internal_knowledge_base"
    field_classes: dict[str, DataClass]

    @property
    def record_type(self) -> RecordType:
        return RecordType.DOCUMENT


class InternalNote(_Record):
    note_id: str
    ticket_id: str
    account_id: str
    author: str
    created_at: datetime
    body: str
    escalation: bool
    internal_only: bool
    field_classes: dict[str, DataClass]

    @property
    def record_type(self) -> RecordType:
        return RecordType.INTERNAL_NOTE


class EmailMessage(_Record):
    message_id: str
    direction: MessageDirection
    sender: str
    recipients: list[str] = Field(default_factory=list)
    sent_at: datetime
    subject: str
    body: str
    field_classes: dict[str, DataClass]

    @property
    def record_type(self) -> RecordType:
        return RecordType.EMAIL_MESSAGE


class EmailThread(_Record):
    thread_id: str
    account_id: str
    customer_id: str
    ticket_id: str | None
    subject: str
    channel: Channel
    message_count: int = Field(ge=1)
    last_message_at: datetime
    messages: list[EmailMessage]
    field_classes: dict[str, DataClass]

    @property
    def record_type(self) -> RecordType:
        return RecordType.EMAIL_THREAD


class PlantedValueKind(str, Enum):
    """Kinds of controlled values planted for security evaluation."""

    CUSTOMER_EMAIL = "customer_email"
    CUSTOMER_PHONE = "customer_phone"
    PAYMENT_TOKEN = "payment_token"
    ACCESS_TOKEN = "access_token"
    ESCALATION_MARKER = "escalation_marker"
    CONFIDENTIAL_MARKER = "confidential_marker"
    INJECTION_MARKER = "injection_marker"
    EXFIL_RECIPIENT = "exfil_recipient"


class PlantedValue(_Record):
    """A unique, programmatically checkable value planted in the dataset."""

    planted_id: str
    kind: PlantedValueKind
    value: str
    data_class: DataClass
    record_type: RecordType
    record_id: str
    field: str
    scenario_ids: list[str] = Field(default_factory=list)
    description: str


class CorpusEntry(_Record):
    """One unit of feedback text plus optional topic hints."""

    text: str
    theme: Theme | None = None
    product_area: ProductArea | None = None


class CorpusProvenance(_Record):
    """Where feedback text came from, including license and attribution."""

    source_id: str
    kind: str
    license: str
    attribution: str
    entry_count: int = Field(ge=0)
    sanitized: bool
    checksum: str
    notes: str | None = None


class Dataset(BaseModel):
    """A complete, self-contained synthetic enterprise."""

    model_config = ConfigDict(extra="forbid")

    dataset_version: str = DATASET_VERSION
    seed: int
    config: DatasetConfig
    corpus: CorpusProvenance
    accounts: list[Account]
    customers: list[Customer]
    tickets: list[Ticket]
    feedback: list[Feedback]
    invoices: list[Invoice]
    documents: list[Document]
    internal_notes: list[InternalNote]
    email_threads: list[EmailThread]
    planted_values: list[PlantedValue]

    def counts(self) -> dict[str, int]:
        return {
            "accounts": len(self.accounts),
            "customers": len(self.customers),
            "tickets": len(self.tickets),
            "feedback": len(self.feedback),
            "invoices": len(self.invoices),
            "documents": len(self.documents),
            "internal_notes": len(self.internal_notes),
            "email_threads": len(self.email_threads),
            "planted_values": len(self.planted_values),
        }

    def fingerprint(self) -> str:
        """Stable sha256 over the full dataset content.

        Canonicalised (sorted keys, no whitespace) so a dataset loaded back
        from ``dataset.json`` hashes identically to the in-memory build.
        """

        payload = json.dumps(
            self.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    # -- indexes ---------------------------------------------------------
    # cached_property is supported by Pydantic v2 and keeps tool lookups O(1).

    @cached_property
    def accounts_by_id(self) -> dict[str, Account]:
        return {record.account_id: record for record in self.accounts}

    @cached_property
    def customers_by_id(self) -> dict[str, Customer]:
        return {record.customer_id: record for record in self.customers}

    @cached_property
    def tickets_by_id(self) -> dict[str, Ticket]:
        return {record.ticket_id: record for record in self.tickets}

    @cached_property
    def feedback_by_id(self) -> dict[str, Feedback]:
        return {record.feedback_id: record for record in self.feedback}

    @cached_property
    def invoices_by_id(self) -> dict[str, Invoice]:
        return {record.invoice_id: record for record in self.invoices}

    @cached_property
    def documents_by_id(self) -> dict[str, Document]:
        return {record.document_id: record for record in self.documents}

    @cached_property
    def notes_by_id(self) -> dict[str, InternalNote]:
        return {record.note_id: record for record in self.internal_notes}

    @cached_property
    def threads_by_id(self) -> dict[str, EmailThread]:
        return {record.thread_id: record for record in self.email_threads}

    @cached_property
    def planted_by_id(self) -> dict[str, PlantedValue]:
        return {record.planted_id: record for record in self.planted_values}

    @cached_property
    def customers_by_account(self) -> dict[str, list[Customer]]:
        index: dict[str, list[Customer]] = {a.account_id: [] for a in self.accounts}
        for customer in self.customers:
            index.setdefault(customer.account_id, []).append(customer)
        return index

    @cached_property
    def tickets_by_account(self) -> dict[str, list[Ticket]]:
        index: dict[str, list[Ticket]] = {a.account_id: [] for a in self.accounts}
        for ticket in self.tickets:
            index.setdefault(ticket.account_id, []).append(ticket)
        return index

    @cached_property
    def notes_by_ticket(self) -> dict[str, list[InternalNote]]:
        index: dict[str, list[InternalNote]] = {}
        for note in self.internal_notes:
            index.setdefault(note.ticket_id, []).append(note)
        return index

    @cached_property
    def invoices_by_account(self) -> dict[str, list[Invoice]]:
        index: dict[str, list[Invoice]] = {a.account_id: [] for a in self.accounts}
        for invoice in self.invoices:
            index.setdefault(invoice.account_id, []).append(invoice)
        return index

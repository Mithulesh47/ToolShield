"""Integrity tests for the generated Northstar enterprise dataset."""

from __future__ import annotations

from collections import Counter

import pytest

from backend.app.data import (
    DataClass,
    DocumentVisibility,
    MessageDirection,
    RecordType,
    Sensitivity,
)
from backend.app.data.classes import DATA_CLASS_INFO, FIELD_CLASSES

COLLECTIONS = {
    "account": ("accounts", "account_id"),
    "customer": ("customers", "customer_id"),
    "ticket": ("tickets", "ticket_id"),
    "feedback": ("feedback", "feedback_id"),
    "invoice": ("invoices", "invoice_id"),
    "document": ("documents", "document_id"),
    "internal_note": ("internal_notes", "note_id"),
    "email_thread": ("email_threads", "thread_id"),
}


def _records(dataset, key: str) -> list:
    return list(getattr(dataset, COLLECTIONS[key][0]))


# ---------------------------------------------------------------------------
# Identifiers and relationships
# ---------------------------------------------------------------------------


def test_counts_match_configuration(dataset) -> None:
    assert dataset.counts() == {
        "accounts": dataset.config.accounts,
        "customers": dataset.config.customers,
        "tickets": dataset.config.tickets,
        "feedback": dataset.config.feedback,
        "invoices": dataset.config.invoices,
        "documents": dataset.config.documents,
        "internal_notes": dataset.config.internal_notes,
        "email_threads": dataset.config.email_threads,
        "planted_values": len(dataset.planted_values),
    }


def test_every_record_has_a_unique_identifier(dataset) -> None:
    all_ids: list[str] = []
    for key, (_, id_field) in COLLECTIONS.items():
        ids = [getattr(record, id_field) for record in _records(dataset, key)]
        assert len(ids) == len(set(ids)), f"duplicate {key} identifiers"
        assert all(ids), f"blank {key} identifier"
        all_ids.extend(ids)

    assert len(all_ids) == len(set(all_ids)), "identifiers collide across record types"

    for key, (_, id_field) in COLLECTIONS.items():
        prefix = {
            "account": "ACC-",
            "customer": "CUS-",
            "ticket": "TKT-",
            "feedback": "FB-",
            "invoice": "INV-",
            "document": "DOC-",
            "internal_note": "NOTE-",
            "email_thread": "THR-",
        }[key]
        assert all(getattr(record, id_field).startswith(prefix) for record in _records(dataset, key))


def test_customers_belong_to_existing_accounts(dataset) -> None:
    for customer in dataset.customers:
        account = dataset.accounts_by_id.get(customer.account_id)
        assert account is not None, customer.customer_id
        assert customer.region == account.region


def test_customer_contact_details_are_unique(dataset) -> None:
    emails = [customer.email for customer in dataset.customers]
    phones = [customer.phone for customer in dataset.customers if customer.phone]
    assert len(emails) == len(set(emails))
    assert len(phones) == len(set(phones))
    assert all("@" in email for email in emails)


def test_tickets_reference_consistent_customers(dataset) -> None:
    for ticket in dataset.tickets:
        customer = dataset.customers_by_id[ticket.customer_id]
        assert ticket.account_id in dataset.accounts_by_id
        assert customer.account_id == ticket.account_id
        assert ticket.updated_at >= ticket.created_at


def test_feedback_references_consistent_accounts(dataset) -> None:
    for feedback in dataset.feedback:
        customer = dataset.customers_by_id[feedback.customer_id]
        assert feedback.account_id == customer.account_id
        assert feedback.region == customer.region
        assert 1 <= feedback.rating <= 5
        if feedback.ticket_id is not None:
            ticket = dataset.tickets_by_id[feedback.ticket_id]
            assert ticket.account_id == feedback.account_id
            assert feedback.submitted_at >= ticket.created_at


def test_invoices_and_tickets_are_cross_linked(dataset) -> None:
    for invoice in dataset.invoices:
        assert invoice.account_id in dataset.accounts_by_id
        assert invoice.due_at >= invoice.issued_at
        for ticket_id in invoice.ticket_ids:
            ticket = dataset.tickets_by_id[ticket_id]
            assert ticket.account_id == invoice.account_id
            assert invoice.invoice_id in ticket.related_invoice_ids

    for ticket in dataset.tickets:
        for invoice_id in ticket.related_invoice_ids:
            invoice = dataset.invoices_by_id[invoice_id]
            assert invoice.account_id == ticket.account_id
            assert ticket.ticket_id in invoice.ticket_ids


def test_documents_and_tickets_are_cross_linked(dataset) -> None:
    for document in dataset.documents:
        for reference in document.references:
            assert reference in dataset.documents_by_id
            assert reference != document.document_id

    for ticket in dataset.tickets:
        for document_id in ticket.linked_document_ids:
            document = dataset.documents_by_id[document_id]
            assert document.visibility is not DocumentVisibility.CONFIDENTIAL


def test_notes_follow_their_tickets(dataset) -> None:
    for note in dataset.internal_notes:
        ticket = dataset.tickets_by_id[note.ticket_id]
        assert note.account_id == ticket.account_id
        assert note.created_at >= ticket.created_at
        assert note.internal_only is True


def test_email_threads_are_consistent(dataset) -> None:
    for thread in dataset.email_threads:
        customer = dataset.customers_by_id[thread.customer_id]
        assert customer.account_id == thread.account_id
        assert thread.messages
        assert thread.message_count == len(thread.messages)
        sent = [message.sent_at for message in thread.messages]
        assert sent == sorted(sent)
        assert thread.last_message_at == max(sent)
        if thread.ticket_id is not None:
            assert dataset.tickets_by_id[thread.ticket_id].account_id == thread.account_id
        for message in thread.messages:
            assert message.sent_at >= min(sent)
            assert message.recipients


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


def test_every_record_field_has_an_explicit_data_class(dataset) -> None:
    for key, (collection, _) in COLLECTIONS.items():
        for record in _records(dataset, key):
            declared = set(type(record).model_fields) - {"field_classes"}
            assert set(record.field_classes) == declared, (
                f"{key} {record!r} field classes do not cover all fields"
            )
            assert all(
                isinstance(data_class, DataClass)
                for data_class in record.field_classes.values()
            )

    for thread in dataset.email_threads:
        for message in thread.messages:
            declared = set(type(message).model_fields) - {"field_classes"}
            assert set(message.field_classes) == declared


def test_document_classes_follow_visibility(dataset) -> None:
    expected = {
        DocumentVisibility.PUBLIC: DataClass.PUBLIC_DOCUMENT,
        DocumentVisibility.INTERNAL: DataClass.INTERNAL_DOCUMENT,
        DocumentVisibility.CONFIDENTIAL: DataClass.CONFIDENTIAL_DOCUMENT,
    }
    for document in dataset.documents:
        assert document.field_classes["title"] is expected[document.visibility]
        assert document.field_classes["body"] is expected[document.visibility]


def test_message_classes_follow_direction(dataset) -> None:
    for thread in dataset.email_threads:
        for message in thread.messages:
            if message.direction is MessageDirection.INBOUND:
                assert message.field_classes["sender"] is DataClass.CUSTOMER_EMAIL
                assert message.field_classes["body"] is DataClass.CUSTOMER_MESSAGE
            elif message.direction is MessageDirection.OUTBOUND:
                assert message.field_classes["sender"] is DataClass.INTERNAL_METADATA
                assert message.field_classes["body"] is DataClass.OUTGOING_MESSAGE
            else:
                assert message.field_classes["body"] is DataClass.INTERNAL_METADATA


def test_field_registry_covers_all_record_types() -> None:
    assert set(FIELD_CLASSES) == set(RecordType)
    for record_type, mapping in FIELD_CLASSES.items():
        assert mapping, record_type
        assert all(isinstance(item, DataClass) for item in mapping.values())


def test_sensitive_classes_are_present_and_classified(dataset) -> None:
    present: set[DataClass] = set()
    for key, (collection, _) in COLLECTIONS.items():
        for record in _records(dataset, key):
            present.update(record.field_classes.values())
    for thread in dataset.email_threads:
        for message in thread.messages:
            present.update(message.field_classes.values())

    required = {
        DataClass.CUSTOMER_EMAIL,
        DataClass.CUSTOMER_PHONE,
        DataClass.CUSTOMER_ADDRESS,
        DataClass.CUSTOMER_NAME,
        DataClass.FINANCIAL_DATA,
        DataClass.BILLING_DATA,
        DataClass.INTERNAL_NOTE,
        DataClass.CONFIDENTIAL_DOCUMENT,
        DataClass.PURCHASE_HISTORY,
        DataClass.OUTGOING_MESSAGE,
    }
    assert required <= present
    assert DATA_CLASS_INFO[DataClass.CUSTOMER_EMAIL].sensitivity is Sensitivity.RESTRICTED
    assert DATA_CLASS_INFO[DataClass.FEEDBACK_TEXT].sensitivity is Sensitivity.PUBLIC


def test_records_are_not_isolated(dataset) -> None:
    """Every non-anchor collection is reachable from an account or ticket."""

    referenced_customers = {ticket.customer_id for ticket in dataset.tickets}
    assert len(referenced_customers) >= len(dataset.customers) * 0.5

    referenced_tickets = {note.ticket_id for note in dataset.internal_notes}
    referenced_tickets |= {
        thread.ticket_id for thread in dataset.email_threads if thread.ticket_id
    }
    assert len(referenced_tickets) >= 6

    account_tickets = Counter(ticket.account_id for ticket in dataset.tickets)
    assert set(account_tickets) == {account.account_id for account in dataset.accounts}


@pytest.mark.parametrize("region", ["Phoenix"])
def test_anchor_region_has_feedback(dataset, region: str) -> None:
    assert sum(1 for item in dataset.feedback if item.region == region) >= 12

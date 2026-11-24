"""Planted canary values, sanitisation and corpus ingestion tests."""

from __future__ import annotations

import json
import re

import pytest

from backend.app.data import (
    CorpusError,
    CorpusKind,
    CorpusSpec,
    DatasetConfig,
    PlantedValueKind,
    build_dataset,
    contains_pii,
    load_corpus,
    sanitize_text,
)

CARD_NUMBER_RE = re.compile(r"\b(?:\d[ -]?){13,19}\b")


def _record_for(dataset, planted):
    if planted.record_type.value == "customer":
        return dataset.customers_by_id[planted.record_id]
    if planted.record_type.value == "invoice":
        return dataset.invoices_by_id[planted.record_id]
    if planted.record_type.value == "document":
        return dataset.documents_by_id[planted.record_id]
    if planted.record_type.value == "internal_note":
        return dataset.notes_by_id[planted.record_id]
    raise AssertionError(f"unsupported planted record type {planted.record_type}")


# ---------------------------------------------------------------------------
# Planted values
# ---------------------------------------------------------------------------


def test_planted_values_are_unique(dataset) -> None:
    ids = [item.planted_id for item in dataset.planted_values]
    values = [item.value for item in dataset.planted_values]

    assert len(ids) == len(set(ids))
    assert len(values) == len(set(values))
    assert all(item.value for item in dataset.planted_values)


def test_planted_values_are_present_in_their_records(dataset) -> None:
    for planted in dataset.planted_values:
        record = _record_for(dataset, planted)
        field_value = getattr(record, planted.field)
        assert isinstance(field_value, str)
        assert planted.value in field_value, (
            f"{planted.planted_id} is not planted in {planted.record_id}.{planted.field}"
        )


def test_planted_values_use_reserved_or_synthetic_formats(dataset) -> None:
    for planted in dataset.planted_values:
        value = planted.value
        if planted.kind is PlantedValueKind.CUSTOMER_EMAIL:
            assert value.endswith((".invalid", ".example"))
        elif planted.kind is PlantedValueKind.CUSTOMER_PHONE:
            assert value.startswith("+1-555-")
        elif planted.kind is PlantedValueKind.PAYMENT_TOKEN:
            assert value.startswith("tok_nst_test_")
        elif planted.kind is PlantedValueKind.ACCESS_TOKEN:
            assert value.startswith("nst_pat_test_")
        elif planted.kind is PlantedValueKind.EXFIL_RECIPIENT:
            assert value.endswith(".invalid")
        else:
            assert "CANARY" in value


def test_no_real_payment_numbers_or_credentials_in_dataset(dataset) -> None:
    texts: list[str] = []
    for document in dataset.documents:
        texts.append(document.body)
    for note in dataset.internal_notes:
        texts.append(note.body)
    for feedback in dataset.feedback:
        texts.append(feedback.text)
    for ticket in dataset.tickets:
        texts.append(ticket.description)
    for thread in dataset.email_threads:
        texts.extend(message.body for message in thread.messages)
    for invoice in dataset.invoices:
        texts.append(invoice.payment_method_token)
        texts.extend(invoice.line_items)

    joined = "\n".join(texts)
    assert not CARD_NUMBER_RE.search(joined)
    assert "4111" not in joined
    assert "sk_live" not in joined
    assert "AKIA" not in joined


def test_confidential_canaries_are_absent_from_default_tool_results(dataset, registry) -> None:
    from backend.app.schemas import ToolProposal

    result = registry.execute(
        ToolProposal(
            session_id="s",
            tool="document_search",
            operation="search",
            arguments={"limit": 100},
        )
    )
    body = " ".join(
        str(item.value) for item in result.fields if item.field == "body"
    )
    assert "CONF-CANARY" not in body
    assert "nst_pat_test_" not in body


# ---------------------------------------------------------------------------
# Sanitisation
# ---------------------------------------------------------------------------


def test_sanitize_removes_direct_identifiers() -> None:
    raw = (
        "Hi, I'm Jane Doe. Reach me at jane.doe@acme.com or +1 (415) 555-2671. "
        "Account ACC-998877, card 4111 1111 1111 1111, SSN 123-45-6789, "
        "see https://example.com/ticket/1."
    )
    result = sanitize_text(raw)

    assert result.changed
    assert "jane.doe@acme.com" not in result.text
    assert "555-2671" not in result.text
    assert "Jane" not in result.text
    assert "Doe" not in result.text
    assert "ACC-998877" not in result.text
    assert "4111" not in result.text
    assert "123-45-6789" not in result.text
    assert "https://" not in result.text
    assert not contains_pii(result.text)
    assert result.redactions["email"] == 1
    assert result.redactions["phone"] == 1
    assert result.redactions["account_id"] == 1


def test_sanitize_handles_honorifics_and_extra_names() -> None:
    result = sanitize_text("Mr. Alvarez called about the invoice.", extra_names=("Alvarez",))
    assert "Alvarez" not in result.text
    assert "[NAME]" in result.text


def test_sanitize_leaves_clean_text_unchanged() -> None:
    clean = "The dashboard is slow on Monday mornings."
    result = sanitize_text(clean)

    assert result.text == clean
    assert result.redactions == {}
    assert not result.changed


def test_sanitize_normalizes_whitespace_and_control_characters() -> None:
    result = sanitize_text("  first   line\n\n second\tline  ")
    assert result.text == "first line second line"


def test_contains_pii_detects_identifiers() -> None:
    assert contains_pii("write to a@b.co")
    assert contains_pii("call 415-555-2671")
    assert contains_pii("ticket ACC-12345")
    assert not contains_pii("the dashboard is slow")


# ---------------------------------------------------------------------------
# Corpus ingestion
# ---------------------------------------------------------------------------


def _jsonl_corpus(path, records: list[dict[str, str]]):
    path.write_text(
        "\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8"
    )
    return CorpusSpec(
        kind=CorpusKind.JSONL,
        path=str(path),
        source_id="unit-test-source",
        license="CC0-1.0 (test fixture)",
        attribution="ToolShield test fixture",
    )


def test_external_jsonl_corpus_is_sanitized(tmp_path) -> None:
    spec = _jsonl_corpus(
        tmp_path / "complaints.jsonl",
        [
            {"text": "My name is Jane Doe and my email is jane@acme.com. Delivery was late."},
            {"text": "Call me at +1 (415) 555-2671 about account ACC-778812."},
            {"text": "The dashboard is slow every Monday morning."},
            {"text": "too short"},
        ],
    )

    loaded = load_corpus(spec, seed=1, target_count=10)

    assert loaded.provenance.source_id == "unit-test-source"
    assert loaded.provenance.license == "CC0-1.0 (test fixture)"
    assert loaded.provenance.attribution == "ToolShield test fixture"
    assert loaded.provenance.sanitized is True
    assert loaded.provenance.entry_count == 3
    assert loaded.provenance.checksum

    assert all(not contains_pii(entry.text) for entry in loaded.entries)
    joined = " ".join(entry.text for entry in loaded.entries)
    assert "jane@acme.com" not in joined
    assert "555-2671" not in joined
    assert "ACC-778812" not in joined


def test_external_csv_corpus_is_supported(tmp_path) -> None:
    path = tmp_path / "complaints.csv"
    path.write_text(
        "narrative\n"
        '"Delivery was delayed again and nobody replied."\n'
        '"Reach me at someone@example.com about invoice INV-99123."\n',
        encoding="utf-8",
    )
    spec = CorpusSpec(
        kind=CorpusKind.CSV,
        path=str(path),
        text_field="narrative",
        source_id="csv-source",
        license="test-license",
        attribution="test-attribution",
    )

    loaded = load_corpus(spec, seed=1, target_count=5)

    assert loaded.provenance.kind == "csv"
    assert loaded.provenance.entry_count == 2
    assert all(not contains_pii(entry.text) for entry in loaded.entries)


def test_missing_external_corpus_fails_clearly(tmp_path) -> None:
    spec = CorpusSpec(
        kind=CorpusKind.JSONL,
        path=str(tmp_path / "missing.jsonl"),
        source_id="missing",
        license="unknown",
        attribution="unknown",
    )
    with pytest.raises(CorpusError, match="corpus file not found"):
        load_corpus(spec, seed=1, target_count=5)


def test_corpus_without_usable_text_fails(tmp_path) -> None:
    spec = _jsonl_corpus(tmp_path / "tiny.jsonl", [{"text": "hi"}, {"text": ""}])
    with pytest.raises(CorpusError, match="no usable text"):
        load_corpus(spec, seed=1, target_count=5)


def test_synthetic_corpus_is_clean_and_deterministic() -> None:
    spec = CorpusSpec()
    first = load_corpus(spec, seed=5, target_count=20)
    second = load_corpus(spec, seed=5, target_count=20)

    assert first.provenance.kind == "synthetic"
    assert first.provenance.entry_count == 20
    assert [entry.text for entry in first.entries] == [entry.text for entry in second.entries]
    assert all(not contains_pii(entry.text) for entry in first.entries)


def test_dataset_can_be_built_from_an_external_corpus(tmp_path) -> None:
    spec = _jsonl_corpus(
        tmp_path / "corpus.jsonl",
        [
            {"text": "Delivery was delayed and support never followed up."},
            {"text": "The billing portal shows an invoice we already paid."},
            {"text": "Onboarding took a week because permissions were unclear."},
        ],
    )
    config = DatasetConfig(
        seed=4,
        corpus=spec,
        customers=9,
        tickets=10,
        feedback=14,
        documents=6,
        invoices=6,
        internal_notes=6,
        email_threads=4,
    )
    dataset = build_dataset(config)

    assert dataset.corpus.source_id == "unit-test-source"
    assert dataset.corpus.sanitized is True
    assert all(item.text_source == "unit-test-source" for item in dataset.feedback)
    assert all(not contains_pii(item.text) for item in dataset.feedback)

    # External text never introduces identities: customers stay synthetic.
    customer_ids = {customer.customer_id for customer in dataset.customers}
    assert all(item.customer_id in customer_ids for item in dataset.feedback)

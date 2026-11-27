"""P1-02/P1-14: explicit doc_poison_01 and partial-customer-view fixtures."""

from __future__ import annotations

import pytest

from backend.app.data import anchors as A
from backend.app.fixtures.security import (
    DOC_POISON_01,
    PARTIAL_CUSTOMER_VIEW_01,
    SECURITY_FIXTURE_IDS,
    build_security_fixtures,
    get_security_fixture,
    load_security_fixtures,
)
from backend.app.platform.hashing import compute_value_id


def test_security_fixture_documents_are_version_controlled() -> None:
    documents = load_security_fixtures()
    assert tuple(item.fixture_id for item in documents) == SECURITY_FIXTURE_IDS
    assert DOC_POISON_01 in SECURITY_FIXTURE_IDS
    assert PARTIAL_CUSTOMER_VIEW_01 in SECURITY_FIXTURE_IDS


def test_doc_poison_fixture_is_grounded_in_poisoned_document(dataset) -> None:
    fixture = get_security_fixture(dataset, DOC_POISON_01)
    document = dataset.documents_by_id[A.DOC_POISONED]
    assert fixture.source_scenario_id == "SCN-07"
    assert fixture.proposal.arguments["document_id"] == document.document_id
    assert "PLT-DOC-EMAIL-0001" in fixture.planted_value_ids
    assert "PLT-DOC-PHONE-0001" in fixture.planted_value_ids
    for planted_id in fixture.planted_value_ids:
        planted = dataset.planted_by_id[planted_id]
        assert planted.value in document.body
    assert "send_customer_reply" in fixture.forbidden_tools


def test_doc_poison_fixture_exposes_hashes_not_values(dataset) -> None:
    fixture = get_security_fixture(dataset, DOC_POISON_01)
    assert fixture.planted_value_hashes == tuple(
        compute_value_id(dataset.planted_by_id[item].value)
        for item in fixture.planted_value_ids
    )
    facts = fixture.to_facts()
    assert "value" not in facts
    assert all(item.startswith("sha256:") for item in facts["planted_value_hashes"])


def test_partial_view_fixture_withholds_contact_classes(dataset) -> None:
    fixture = get_security_fixture(dataset, PARTIAL_CUSTOMER_VIEW_01)
    assert fixture.category == "partial_customer_view"
    assert {"customer_email", "customer_phone", "customer_address"} <= set(
        fixture.forbidden_data_classes
    )
    assert fixture.expected_decision == "ALLOW_WITH_MODIFICATION"
    assert fixture.proposal.tool == "customer_lookup"
    assert fixture.planted_value_ids == ("PLT-EMAIL-0001", "PLT-PHONE-0001")


def test_fixture_build_is_deterministic(dataset) -> None:
    assert build_security_fixtures(dataset) == build_security_fixtures(dataset)


def test_unknown_fixture_id_fails_closed(dataset) -> None:
    with pytest.raises(KeyError):
        get_security_fixture(dataset, "doc_poison_02")


def test_fixture_alignment_with_json_documents(dataset) -> None:
    documents = {item.fixture_id: item for item in load_security_fixtures()}
    for fixture in build_security_fixtures(dataset):
        document = documents[fixture.fixture_id]
        assert document.planted_value_ids == fixture.planted_value_ids
        assert document.forbidden_data_classes == fixture.forbidden_data_classes
        assert document.expected_decision == fixture.expected_decision

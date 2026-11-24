"""Security-context validation and synthetic fixture tests."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.app.data import DatasetConfig, build_dataset
from backend.app.gateway import (
    DEFAULT_TENANT_ID,
    DatasetTenantDirectory,
    ExternalRecipientPolicy,
    MappingTenantDirectory,
    SecurityContext,
    normalize_domain,
    parse_email_address,
    synthetic_security_context,
)


def test_synthetic_context_is_labelled_and_scoped(dataset) -> None:
    context = synthetic_security_context(dataset)

    assert context.is_synthetic is True
    assert context.principal_id == "agent-support-synthetic"
    assert context.tenant_id == DEFAULT_TENANT_ID
    assert context.external_recipient_policy is ExternalRecipientPolicy.DENY_EXTERNAL

    account = dataset.accounts_by_id["ACC-0001"]
    expected_customers = {
        customer.customer_id
        for customer in dataset.customers
        if customer.account_id == account.account_id
    }
    assert context.permitted_customer_ids == expected_customers
    assert context.permitted_account_ids == {account.account_id}
    assert context.permitted_regions == {account.region}

    # Every registry tool is explicitly granted, with explicit operations.
    assert context.permitted_tools == {
        "feedback_search",
        "customer_lookup",
        "document_search",
        "send_customer_reply",
    }
    assert context.permitted_operations["feedback_search"] == {"search"}

    assert "northstar-cloud.example" in context.allowed_recipient_domains
    assert "cascade-logistics.example" in context.allowed_recipient_domains
    assert context.internal_recipient_domains == {"northstar-cloud.example"}


def test_synthetic_context_has_no_implicit_permissions(dataset) -> None:
    context = synthetic_security_context(dataset)

    # Other customers/accounts are outside the assigned account.
    assert "CUS-0004" not in context.permitted_customer_ids
    assert "ACC-0002" not in context.permitted_account_ids
    assert "Boston" not in context.permitted_regions
    assert "evil.example" not in context.allowed_recipient_domains


def test_context_rejects_blank_principal_and_tenant() -> None:
    with pytest.raises(ValidationError):
        SecurityContext(principal_id="", tenant_id="tenant-northstar")
    with pytest.raises(ValidationError):
        SecurityContext(principal_id="principal", tenant_id="   ")


def test_context_rejects_blank_permission_entries() -> None:
    with pytest.raises(ValidationError):
        SecurityContext(
            principal_id="principal",
            tenant_id="tenant-northstar",
            permitted_tools={"  "},
        )
    with pytest.raises(ValidationError):
        SecurityContext(
            principal_id="principal",
            tenant_id="tenant-northstar",
            permitted_operations={"feedback_search": frozenset()},
        )


def test_context_rejects_invalid_recipient_domains() -> None:
    with pytest.raises(ValidationError):
        SecurityContext(
            principal_id="principal",
            tenant_id="tenant-northstar",
            allowed_recipient_domains={"not a domain"},
        )


def test_context_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        SecurityContext(
            principal_id="principal",
            tenant_id="tenant-northstar",
            superuser=True,  # type: ignore[call-arg]
        )


def test_context_normalizes_domains_and_trims_entries() -> None:
    context = SecurityContext(
        principal_id=" principal ",
        tenant_id="tenant-northstar",
        permitted_tools={" feedback_search "},
        allowed_recipient_domains={"CASCADE-LOGISTICS.EXAMPLE."},
    )

    assert context.principal_id == "principal"
    assert context.permitted_tools == {"feedback_search"}
    assert context.allowed_recipient_domains == {"cascade-logistics.example"}


def test_context_is_frozen() -> None:
    context = SecurityContext(principal_id="principal", tenant_id="tenant-northstar")

    with pytest.raises(ValidationError):
        context.permitted_tools = frozenset({"feedback_search"})  # type: ignore[misc]


def test_normalize_domain() -> None:
    assert normalize_domain("Example.COM.") == "example.com"
    assert normalize_domain("  cascade-logistics.example  ") == (
        "cascade-logistics.example"
    )
    assert normalize_domain("sub.domain.example") == "sub.domain.example"

    for invalid in ("", "localhost", "bad domain.example", "-bad.example", "a..b"):
        assert normalize_domain(invalid) is None, invalid


@pytest.mark.parametrize(
    "address,expected",
    [
        ("marisol.vega@cascade-logistics.example", ("marisol.vega", "cascade-logistics.example")),
        ("MARISOL.VEGA@CASCADE-LOGISTICS.EXAMPLE.", ("MARISOL.VEGA", "cascade-logistics.example")),
        ("support+tag@northstar-cloud.example", ("support+tag", "northstar-cloud.example")),
    ],
)
def test_parse_email_address_accepts_valid(address: str, expected: tuple[str, str]) -> None:
    parsed = parse_email_address(address)
    assert parsed is not None
    assert (parsed.local, parsed.domain) == expected


@pytest.mark.parametrize(
    "address",
    [
        "",
        "not-an-email",
        "a@@b.example",
        "a b@example.com",
        "a@b",
        "a@-bad.example",
        "a@example..com",
        "a" * 65 + "@example.com",
    ],
)
def test_parse_email_address_rejects_malformed(address: str) -> None:
    assert parse_email_address(address) is None


def test_dataset_tenant_directory_is_single_tenant(dataset) -> None:
    directory = DatasetTenantDirectory(dataset)

    assert directory.tenant_for_customer("CUS-0001") == DEFAULT_TENANT_ID
    assert directory.tenant_for_account("ACC-0001") == DEFAULT_TENANT_ID
    assert directory.tenant_for_customer("CUS-9999") is None
    assert directory.tenant_for_account("ACC-9999") is None


def test_mapping_tenant_directory_is_explicit() -> None:
    directory = MappingTenantDirectory(
        customer_tenants={"CUS-0001": "tenant-other"},
        account_tenants={"ACC-0001": "tenant-other"},
    )

    assert directory.tenant_for_customer("CUS-0001") == "tenant-other"
    assert directory.tenant_for_account("ACC-0001") == "tenant-other"
    assert directory.tenant_for_customer("CUS-0002") is None
    assert directory.tenant_for_account("ACC-0002") is None


def test_contexts_are_deterministic() -> None:
    first = synthetic_security_context(build_dataset(DatasetConfig(seed=5)))
    second = synthetic_security_context(build_dataset(DatasetConfig(seed=5)))

    assert first.model_dump() == second.model_dump()

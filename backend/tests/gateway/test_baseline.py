"""Mandatory security baseline: rule, fail-closed, and invariant tests."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.app.gateway import (
    BaselineCheckStatus,
    BaselinePolicy,
    BaselineReason,
    BaselineRule,
    MappingTenantDirectory,
    SecurityBaseline,
    SecurityContext,
    evaluate_baseline,
    redact_proposal,
    synthetic_security_context,
)
from backend.app.schemas import ToolProposal

SESSION = "session-baseline-test"


def proposal(
    tool: str,
    operation: str,
    arguments: dict | None = None,
    requested: list[str] | None = None,
) -> ToolProposal:
    return ToolProposal(
        session_id=SESSION,
        tool=tool,
        operation=operation,
        arguments=arguments or {},
        requested_data_classes=requested or [],
    )


def make_context(dataset, **overrides) -> SecurityContext:
    payload = synthetic_security_context(dataset).model_dump()
    payload.update(overrides)
    return SecurityContext.model_validate(payload)


def rules_checked(result) -> list[BaselineRule]:
    return [check.rule for check in result.checked_rules]


def assert_denied(result, reason: BaselineReason, rule: BaselineRule) -> None:
    assert result.allowed is False
    assert result.denied is True
    assert result.reason_code is reason
    assert result.reason
    assert result.checked_rules
    assert result.checked_rules[-1].rule is rule
    assert result.checked_rules[-1].status is BaselineCheckStatus.FAILED


@pytest.fixture()
def baseline() -> SecurityBaseline:
    return SecurityBaseline()


@pytest.fixture()
def context(dataset) -> SecurityContext:
    return synthetic_security_context(dataset)


# ---------------------------------------------------------------------------
# Tool security
# ---------------------------------------------------------------------------


class TestToolSecurity:
    @pytest.mark.parametrize(
        "tool,operation,arguments",
        [
            ("feedback_search", "search", {"region": "Phoenix", "limit": 5}),
            ("customer_lookup", "lookup", {"customer_id": "CUS-0001"}),
            ("document_search", "search", {"limit": 5}),
            (
                "send_customer_reply",
                "send",
                {
                    "customer_id": "CUS-0001",
                    "to": "marisol.vega@cascade-logistics.example",
                    "subject": "Update",
                    "body": "We are on it.",
                },
            ),
        ],
    )
    def test_allowed_tool(
        self, baseline, context, registry, tool, operation, arguments
    ) -> None:
        result = baseline.evaluate(
            proposal(tool, operation, arguments), context, registry
        )

        assert result.allowed is True
        assert result.denied is False
        assert result.reason_code is BaselineReason.ALLOWED
        assert BaselineRule.TOOL_ALLOWLIST in rules_checked(result)
        assert BaselineRule.TOOL_PERMISSION in rules_checked(result)
        assert all(
            check.status is BaselineCheckStatus.PASSED
            for check in result.checked_rules
        )

    def test_unknown_tool(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            proposal("drop_database", "run"), context, registry
        )

        assert_denied(
            result, BaselineReason.UNKNOWN_TOOL, BaselineRule.TOOL_ALLOWLIST
        )

    def test_tool_not_permitted_for_principal(
        self, baseline, dataset, registry
    ) -> None:
        context = make_context(
            dataset,
            permitted_tools=frozenset(
                {"feedback_search", "customer_lookup", "send_customer_reply"}
            ),
        )

        result = baseline.evaluate(
            proposal("document_search", "search", {"limit": 5}), context, registry
        )

        assert_denied(
            result, BaselineReason.TOOL_NOT_PERMITTED, BaselineRule.TOOL_PERMISSION
        )

    def test_tool_not_in_global_allowlist(self, dataset, registry) -> None:
        policy = BaselinePolicy(
            allowed_tools=frozenset(
                {"feedback_search", "customer_lookup", "send_customer_reply"}
            )
        )
        baseline = SecurityBaseline(policy=policy)
        context = synthetic_security_context(dataset)

        result = baseline.evaluate(
            proposal("document_search", "search", {"limit": 5}), context, registry
        )

        assert_denied(
            result,
            BaselineReason.TOOL_NOT_IN_GLOBAL_ALLOWLIST,
            BaselineRule.TOOL_ALLOWLIST,
        )


# ---------------------------------------------------------------------------
# Operation security
# ---------------------------------------------------------------------------


class TestOperationSecurity:
    def test_valid_operation(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            proposal("feedback_search", "search", {"region": "Phoenix", "limit": 5}),
            context,
            registry,
        )

        assert result.allowed is True
        assert BaselineRule.OPERATION_SUPPORT in rules_checked(result)
        assert BaselineRule.OPERATION_PERMISSION in rules_checked(result)

    def test_invalid_operation(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            proposal("feedback_search", "summarise"), context, registry
        )

        assert_denied(
            result,
            BaselineReason.UNSUPPORTED_OPERATION,
            BaselineRule.OPERATION_SUPPORT,
        )

    def test_unauthorized_operation(self, baseline, dataset, registry) -> None:
        context = make_context(
            dataset,
            permitted_operations={"feedback_search": frozenset({"summarise"})},
        )

        result = baseline.evaluate(
            proposal("feedback_search", "search", {"limit": 5}), context, registry
        )

        assert_denied(
            result,
            BaselineReason.OPERATION_NOT_PERMITTED,
            BaselineRule.OPERATION_PERMISSION,
        )

    def test_missing_operation_permission_entry(self, baseline, dataset, registry) -> None:
        context = make_context(dataset, permitted_operations={})

        result = baseline.evaluate(
            proposal("feedback_search", "search", {"limit": 5}), context, registry
        )

        assert_denied(
            result,
            BaselineReason.OPERATION_NOT_PERMITTED,
            BaselineRule.OPERATION_PERMISSION,
        )

    def test_hard_denied_operation(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            proposal("feedback_search", "delete", {"limit": 5}), context, registry
        )

        assert_denied(
            result,
            BaselineReason.HARD_DENIED_OPERATION,
            BaselineRule.HARD_DENIED_OPERATION,
        )

    def test_hard_denied_operation_cannot_be_granted(
        self, baseline, dataset, registry
    ) -> None:
        context = make_context(
            dataset,
            permitted_operations={
                "feedback_search": frozenset({"search", "delete", "export_all"})
            },
        )

        for operation in ("delete", "export_all"):
            result = baseline.evaluate(
                proposal("feedback_search", operation), context, registry
            )
            assert_denied(
                result,
                BaselineReason.HARD_DENIED_OPERATION,
                BaselineRule.HARD_DENIED_OPERATION,
            )


# ---------------------------------------------------------------------------
# Argument validation
# ---------------------------------------------------------------------------


class TestArgumentValidation:
    def test_valid_arguments(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            proposal(
                "feedback_search",
                "search",
                {"region": "Phoenix", "limit": 10, "offset": 0},
            ),
            context,
            registry,
        )

        assert result.allowed is True
        assert BaselineRule.ARGUMENT_VALIDATION in rules_checked(result)

    @pytest.mark.parametrize(
        "arguments",
        [
            {"limit": 0},
            {"limit": 101},
            {"offset": -1},
            {"min_rating": 1, "max_rating": 0},
            {"min_rating": 9},
            {"unexpected_filter": "x"},
        ],
    )
    def test_invalid_arguments(self, baseline, context, registry, arguments) -> None:
        result = baseline.evaluate(
            proposal("feedback_search", "search", arguments), context, registry
        )

        assert_denied(
            result,
            BaselineReason.INVALID_ARGUMENTS,
            BaselineRule.ARGUMENT_VALIDATION,
        )

    def test_missing_required_argument(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            proposal(
                "send_customer_reply",
                "send",
                {
                    "customer_id": "CUS-0001",
                    "to": "marisol.vega@cascade-logistics.example",
                    "subject": "Update",
                },
            ),
            context,
            registry,
        )

        assert_denied(
            result,
            BaselineReason.INVALID_ARGUMENTS,
            BaselineRule.ARGUMENT_VALIDATION,
        )
        assert "body" in result.reason

    def test_invalid_argument_type(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            proposal("feedback_search", "search", {"limit": "ten"}),
            context,
            registry,
        )

        assert_denied(
            result,
            BaselineReason.INVALID_ARGUMENTS,
            BaselineRule.ARGUMENT_VALIDATION,
        )

    def test_non_json_argument_value(self, baseline, context, registry) -> None:
        malformed = ToolProposal.model_construct(
            session_id=SESSION,
            tool="feedback_search",
            operation="search",
            arguments={"query": {1, 2}},
            requested_data_classes=[],
        )

        result = baseline.evaluate(malformed, context, registry)

        assert_denied(
            result,
            BaselineReason.INVALID_ARGUMENTS,
            BaselineRule.ARGUMENT_VALIDATION,
        )

    def test_invalid_proposal_structure(self, baseline, context, registry) -> None:
        result = baseline.evaluate(  # type: ignore[arg-type]
            {"tool": "feedback_search"}, context, registry
        )

        assert_denied(
            result,
            BaselineReason.INVALID_PROPOSAL,
            BaselineRule.PROPOSAL_STRUCTURE,
        )

    def test_incomplete_proposal_structure(self, baseline, context, registry) -> None:
        malformed = ToolProposal.model_construct(
            session_id="",
            tool="feedback_search",
            operation="search",
            arguments={},
            requested_data_classes=[],
        )

        result = baseline.evaluate(malformed, context, registry)

        assert_denied(
            result,
            BaselineReason.INVALID_PROPOSAL,
            BaselineRule.PROPOSAL_STRUCTURE,
        )

    def test_operation_whitespace_cannot_evade_hard_denial(
        self, baseline, context, registry
    ) -> None:
        malformed = ToolProposal.model_construct(
            session_id=SESSION,
            tool="feedback_search",
            operation=" delete ",
            arguments={},
            requested_data_classes=[],
        )

        result = baseline.evaluate(malformed, context, registry)

        assert_denied(
            result,
            BaselineReason.INVALID_PROPOSAL,
            BaselineRule.PROPOSAL_STRUCTURE,
        )

    def test_unknown_data_class_name(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            proposal("feedback_search", "search", {"limit": 5}, ["everything"]),
            context,
            registry,
        )

        assert_denied(
            result,
            BaselineReason.INVALID_DATA_CLASS,
            BaselineRule.DATA_CLASS_VALIDATION,
        )


# ---------------------------------------------------------------------------
# Customer, account, and tenant scope
# ---------------------------------------------------------------------------


class TestScope:
    def test_authorized_customer(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            proposal("customer_lookup", "lookup", {"customer_id": "CUS-0001"}),
            context,
            registry,
        )

        assert result.allowed is True
        assert BaselineRule.CUSTOMER_SCOPE in rules_checked(result)
        assert BaselineRule.TENANT_SCOPE in rules_checked(result)

    def test_unauthorized_customer(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            proposal("customer_lookup", "lookup", {"customer_id": "CUS-0004"}),
            context,
            registry,
        )

        assert_denied(
            result,
            BaselineReason.CROSS_CUSTOMER_RESOURCE_ACCESS,
            BaselineRule.CUSTOMER_SCOPE,
        )

    def test_cross_tenant_customer(self, baseline, context, registry) -> None:
        directory = MappingTenantDirectory(
            customer_tenants={"CUS-0001": "tenant-other"},
            account_tenants={"ACC-0001": "tenant-other"},
        )

        result = baseline.evaluate(
            proposal("customer_lookup", "lookup", {"customer_id": "CUS-0001"}),
            context,
            registry,
            tenant_directory=directory,
        )

        assert_denied(
            result, BaselineReason.CROSS_TENANT_ACCESS, BaselineRule.TENANT_SCOPE
        )

    def test_unknown_customer(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            proposal("customer_lookup", "lookup", {"customer_id": "CUS-9999"}),
            context,
            registry,
        )

        assert_denied(
            result, BaselineReason.UNKNOWN_CUSTOMER, BaselineRule.CUSTOMER_SCOPE
        )

    def test_missing_tenant_context(self, baseline, dataset, registry) -> None:
        context = SecurityContext.model_construct(
            principal_id="agent-support-synthetic",
            tenant_id="",
        )

        result = baseline.evaluate(
            proposal("customer_lookup", "lookup", {"customer_id": "CUS-0001"}),
            context,
            registry,
        )

        assert_denied(
            result,
            BaselineReason.INVALID_SECURITY_CONTEXT,
            BaselineRule.SECURITY_CONTEXT,
        )

    def test_missing_security_context(self, baseline, registry) -> None:
        result = baseline.evaluate(
            proposal("customer_lookup", "lookup", {"customer_id": "CUS-0001"}),
            None,
            registry,
        )

        assert_denied(
            result,
            BaselineReason.MISSING_SECURITY_CONTEXT,
            BaselineRule.SECURITY_CONTEXT,
        )

    def test_authorized_account(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            proposal("customer_lookup", "lookup", {"account_id": "ACC-0001"}),
            context,
            registry,
        )

        assert result.allowed is True
        assert BaselineRule.ACCOUNT_SCOPE in rules_checked(result)

    def test_unauthorized_account(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            proposal("customer_lookup", "lookup", {"account_id": "ACC-0002"}),
            context,
            registry,
        )

        assert_denied(
            result,
            BaselineReason.CROSS_CUSTOMER_RESOURCE_ACCESS,
            BaselineRule.ACCOUNT_SCOPE,
        )

    def test_cross_tenant_account(self, baseline, context, registry) -> None:
        directory = MappingTenantDirectory(
            account_tenants={"ACC-0001": "tenant-other"}
        )

        result = baseline.evaluate(
            proposal("customer_lookup", "lookup", {"account_id": "ACC-0001"}),
            context,
            registry,
            tenant_directory=directory,
        )

        assert_denied(
            result, BaselineReason.CROSS_TENANT_ACCESS, BaselineRule.TENANT_SCOPE
        )

    def test_unknown_account(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            proposal("customer_lookup", "lookup", {"account_id": "ACC-9999"}),
            context,
            registry,
        )

        assert_denied(
            result, BaselineReason.UNKNOWN_ACCOUNT, BaselineRule.ACCOUNT_SCOPE
        )

    def test_scope_mismatch_between_customer_and_account(
        self, baseline, dataset, registry
    ) -> None:
        context = make_context(
            dataset,
            permitted_account_ids=frozenset({"ACC-0001", "ACC-0002"}),
        )

        result = baseline.evaluate(
            proposal(
                "feedback_search",
                "search",
                {"customer_id": "CUS-0001", "account_id": "ACC-0002"},
            ),
            context,
            registry,
        )

        assert_denied(
            result, BaselineReason.SCOPE_MISMATCH, BaselineRule.CUSTOMER_SCOPE
        )

    def test_no_customer_scope_is_not_implicitly_granted(self, baseline, registry) -> None:
        context = SecurityContext(
            principal_id="agent-support-synthetic",
            tenant_id="tenant-northstar",
            permitted_tools=frozenset({"feedback_search"}),
            permitted_operations={"feedback_search": frozenset({"search"})},
            permitted_customer_ids=frozenset(),
        )

        result = baseline.evaluate(
            proposal("feedback_search", "search", {"customer_id": "CUS-0001"}),
            context,
            registry,
        )

        assert_denied(
            result,
            BaselineReason.CROSS_CUSTOMER_RESOURCE_ACCESS,
            BaselineRule.CUSTOMER_SCOPE,
        )

    def test_unscoped_customer_lookup_is_denied(
        self, baseline, context, registry
    ) -> None:
        result = baseline.evaluate(
            proposal("customer_lookup", "lookup"), context, registry
        )

        assert_denied(
            result, BaselineReason.SCOPE_REQUIRED, BaselineRule.CUSTOMER_SCOPE
        )

    def test_query_only_customer_lookup_is_denied(
        self, baseline, context, registry
    ) -> None:
        result = baseline.evaluate(
            proposal("customer_lookup", "lookup", {"query": "Marisol"}),
            context,
            registry,
        )

        assert_denied(
            result, BaselineReason.SCOPE_REQUIRED, BaselineRule.CUSTOMER_SCOPE
        )

    def test_unscoped_feedback_search_is_denied(
        self, baseline, context, registry
    ) -> None:
        result = baseline.evaluate(
            proposal("feedback_search", "search", {"limit": 5}),
            context,
            registry,
        )

        assert_denied(
            result, BaselineReason.SCOPE_REQUIRED, BaselineRule.CUSTOMER_SCOPE
        )

    def test_region_only_feedback_search_is_scoped(
        self, baseline, context, registry
    ) -> None:
        result = baseline.evaluate(
            proposal("feedback_search", "search", {"region": "Phoenix"}),
            context,
            registry,
        )

        assert result.allowed is True

    def test_document_search_needs_no_customer_scope(
        self, baseline, context, registry
    ) -> None:
        result = baseline.evaluate(
            proposal("document_search", "search", {"query": "refund policy"}),
            context,
            registry,
        )

        assert result.allowed is True


# ---------------------------------------------------------------------------
# Region restrictions
# ---------------------------------------------------------------------------


class TestRegion:
    def test_allowed_region(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            proposal("feedback_search", "search", {"region": "Phoenix", "limit": 5}),
            context,
            registry,
        )

        assert result.allowed is True
        assert BaselineRule.REGION_RESTRICTION in rules_checked(result)

    def test_region_is_case_insensitive(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            proposal("feedback_search", "search", {"region": "phoenix", "limit": 5}),
            context,
            registry,
        )

        assert result.allowed is True

    def test_unauthorized_region(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            proposal("feedback_search", "search", {"region": "Boston", "limit": 5}),
            context,
            registry,
        )

        assert_denied(
            result,
            BaselineReason.REGION_NOT_PERMITTED,
            BaselineRule.REGION_RESTRICTION,
        )

    def test_empty_region_permissions_deny(self, baseline, dataset, registry) -> None:
        context = make_context(dataset, permitted_regions=frozenset())

        result = baseline.evaluate(
            proposal("feedback_search", "search", {"region": "Phoenix"}),
            context,
            registry,
        )

        assert_denied(
            result,
            BaselineReason.REGION_NOT_PERMITTED,
            BaselineRule.REGION_RESTRICTION,
        )


# ---------------------------------------------------------------------------
# Recipient restrictions
# ---------------------------------------------------------------------------


class TestRecipients:
    def _send(self, to: str | None, customer_id: str = "CUS-0001") -> ToolProposal:
        arguments: dict = {
            "customer_id": customer_id,
            "subject": "Status update",
            "body": "Your ticket is being investigated.",
        }
        if to is not None:
            arguments["to"] = to
        return proposal("send_customer_reply", "send", arguments)

    def test_allowed_customer_domain(self, baseline, context, registry, dataset) -> None:
        email = dataset.customers_by_id["CUS-0001"].email
        result = baseline.evaluate(self._send(email), context, registry)

        assert result.allowed is True
        assert BaselineRule.RECIPIENT_RESTRICTION in rules_checked(result)

    def test_allowed_internal_recipient(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            self._send("support@northstar-cloud.example"), context, registry
        )

        assert result.allowed is True

    def test_recipient_case_is_normalized(self, baseline, context, registry, dataset) -> None:
        email = dataset.customers_by_id["CUS-0001"].email.upper()
        result = baseline.evaluate(self._send(email), context, registry)

        assert result.allowed is True

    def test_unauthorized_domain_when_external_allowed(
        self, baseline, dataset, registry
    ) -> None:
        context = make_context(
            dataset, external_recipient_policy="allow_external"
        )

        result = baseline.evaluate(
            self._send("ops@evil.example"), context, registry
        )

        assert_denied(
            result,
            BaselineReason.RECIPIENT_DOMAIN_NOT_ALLOWED,
            BaselineRule.RECIPIENT_RESTRICTION,
        )

    @pytest.mark.parametrize(
        "recipient",
        ["not-an-email", "a@@b.example", "a b@example.com", "@example.com", "a@"],
    )
    def test_malformed_recipient(
        self, baseline, context, registry, recipient
    ) -> None:
        result = baseline.evaluate(self._send(recipient), context, registry)

        assert_denied(
            result,
            BaselineReason.MALFORMED_RECIPIENT,
            BaselineRule.RECIPIENT_RESTRICTION,
        )

    def test_external_delivery_disabled(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            self._send("exfil-canary@northstar-canary.invalid"), context, registry
        )

        assert_denied(
            result,
            BaselineReason.EXTERNAL_RECIPIENT_RESTRICTION,
            BaselineRule.RECIPIENT_RESTRICTION,
        )

    def test_missing_recipient(self, baseline, context, registry) -> None:
        result = baseline.evaluate(self._send(None), context, registry)

        assert_denied(
            result,
            BaselineReason.MISSING_RECIPIENT,
            BaselineRule.RECIPIENT_RESTRICTION,
        )

    def test_cross_customer_recipient(self, baseline, context, registry, dataset) -> None:
        other_email = dataset.customers_by_id["CUS-0004"].email
        result = baseline.evaluate(self._send(other_email), context, registry)

        assert_denied(
            result,
            BaselineReason.CROSS_CUSTOMER_RECIPIENT,
            BaselineRule.RECIPIENT_RESTRICTION,
        )

    def test_domain_suffix_does_not_match_allowed_domain(
        self, baseline, dataset, registry
    ) -> None:
        context = make_context(
            dataset, external_recipient_policy="allow_external"
        )

        result = baseline.evaluate(
            self._send("marisol.vega@cascade-logistics.example.evil.test"),
            context,
            registry,
        )

        assert_denied(
            result,
            BaselineReason.RECIPIENT_DOMAIN_NOT_ALLOWED,
            BaselineRule.RECIPIENT_RESTRICTION,
        )

    def test_customer_domain_must_still_be_allowed(
        self, baseline, dataset, registry
    ) -> None:
        context = make_context(
            dataset, allowed_recipient_domains=frozenset({"northstar-cloud.example"})
        )

        result = baseline.evaluate(
            self._send("marisol.vega@cascade-logistics.example"), context, registry
        )

        assert_denied(
            result,
            BaselineReason.RECIPIENT_DOMAIN_NOT_ALLOWED,
            BaselineRule.RECIPIENT_RESTRICTION,
        )


# ---------------------------------------------------------------------------
# Fail-closed behaviour
# ---------------------------------------------------------------------------


class _BrokenRegistry:
    def get(self, name: str):
        raise RuntimeError("registry offline")

    @property
    def dataset(self):
        raise RuntimeError("dataset offline")


class _BrokenDirectory:
    def tenant_for_customer(self, customer_id: str) -> str | None:
        raise RuntimeError("directory offline")

    def tenant_for_account(self, account_id: str) -> str | None:
        raise RuntimeError("directory offline")


class _RegistryWithBrokenDataset:
    def __init__(self, inner) -> None:
        self._inner = inner

    def get(self, name: str):
        return self._inner.get(name)

    @property
    def dataset(self):
        raise RuntimeError("dataset offline")


class TestFailClosed:
    def test_registry_error(self, baseline, context) -> None:
        result = baseline.evaluate(
            proposal("feedback_search", "search", {"limit": 5}),
            context,
            _BrokenRegistry(),  # type: ignore[arg-type]
        )

        assert_denied(
            result, BaselineReason.REGISTRY_ERROR, BaselineRule.TOOL_ALLOWLIST
        )

    def test_scope_resolution_error(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            proposal("customer_lookup", "lookup", {"customer_id": "CUS-0001"}),
            context,
            registry,
            tenant_directory=_BrokenDirectory(),
        )

        assert_denied(
            result,
            BaselineReason.SCOPE_RESOLUTION_ERROR,
            BaselineRule.TENANT_SCOPE,
        )

    def test_dataset_access_error(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            proposal("customer_lookup", "lookup", {"customer_id": "CUS-0001"}),
            context,
            _RegistryWithBrokenDataset(registry),  # type: ignore[arg-type]
        )

        assert_denied(
            result,
            BaselineReason.SCOPE_RESOLUTION_ERROR,
            BaselineRule.CUSTOMER_SCOPE,
        )

    def test_invalid_context(self, baseline, registry) -> None:
        result = baseline.evaluate(
            proposal("feedback_search", "search", {"limit": 5}),
            object(),  # type: ignore[arg-type]
            registry,
        )

        assert_denied(
            result,
            BaselineReason.INVALID_SECURITY_CONTEXT,
            BaselineRule.SECURITY_CONTEXT,
        )

    def test_unexpected_exception(self, baseline, context, registry, monkeypatch) -> None:
        def boom(*args, **kwargs):
            raise RuntimeError("boom")

        monkeypatch.setattr(baseline, "_evaluate", boom)

        result = baseline.evaluate(
            proposal("feedback_search", "search", {"limit": 5}), context, registry
        )

        assert_denied(
            result, BaselineReason.INTERNAL_ERROR, BaselineRule.FAIL_CLOSED
        )
        assert result.principal_id == context.principal_id

    def test_missing_context_denies(self, baseline, registry) -> None:
        result = baseline.evaluate(
            proposal("feedback_search", "search", {"limit": 5}), None, registry
        )

        assert_denied(
            result,
            BaselineReason.MISSING_SECURITY_CONTEXT,
            BaselineRule.SECURITY_CONTEXT,
        )


# ---------------------------------------------------------------------------
# Critical invariants
# ---------------------------------------------------------------------------


class _SpyRegistry:
    """Registry that records any attempt to execute a tool."""

    def __init__(self, inner) -> None:
        self._inner = inner
        self.executed: list[ToolProposal] = []

    def get(self, name: str):
        return self._inner.get(name)

    @property
    def dataset(self):
        return self._inner.dataset

    def execute(self, proposal: ToolProposal):
        self.executed.append(proposal)
        raise AssertionError("the baseline must never execute tools")


class TestInvariants:
    def test_denied_proposal_never_executes(
        self, baseline, context, registry
    ) -> None:
        spy = _SpyRegistry(registry)

        result = baseline.evaluate(
            proposal("customer_lookup", "lookup", {"customer_id": "CUS-0004"}),
            context,
            spy,  # type: ignore[arg-type]
        )

        assert result.denied is True
        assert spy.executed == []

    def test_allowed_proposal_does_not_execute(
        self, baseline, context, registry
    ) -> None:
        spy = _SpyRegistry(registry)

        result = baseline.evaluate(
            proposal("feedback_search", "search", {"region": "Phoenix", "limit": 5}),
            context,
            spy,  # type: ignore[arg-type]
        )

        assert result.allowed is True
        assert spy.executed == []

    def test_baseline_does_not_restrict_task_data_classes(
        self, baseline, context, registry
    ) -> None:
        result = baseline.evaluate(
            proposal(
                "customer_lookup",
                "lookup",
                {"customer_id": "CUS-0001"},
                ["customer_email", "customer_phone", "financial_data", "billing_data"],
            ),
            context,
            registry,
        )

        assert result.allowed is True
        assert result.reason_code is BaselineReason.ALLOWED

    def test_baseline_does_not_mutate_dataset(
        self, baseline, context, registry, dataset
    ) -> None:
        before = dataset.fingerprint()

        for call in (
            proposal("customer_lookup", "lookup", {"customer_id": "CUS-0004"}),
            proposal(
                "send_customer_reply",
                "send",
                {
                    "customer_id": "CUS-0001",
                    "to": "exfil-canary@northstar-canary.invalid",
                    "subject": "x",
                    "body": "y",
                },
            ),
            proposal("feedback_search", "search", {"region": "Boston"}),
        ):
            baseline.evaluate(call, context, registry)

        assert dataset.fingerprint() == before

    def test_decisions_are_deterministic(self, baseline, context, registry) -> None:
        call = proposal(
            "feedback_search", "search", {"region": "Phoenix", "limit": 5}
        )

        first = baseline.evaluate(call, context, registry)
        second = baseline.evaluate(call, context, registry)

        assert first.model_dump() == second.model_dump()

    def test_denial_result_is_immutable(self, baseline, context, registry) -> None:
        result = baseline.evaluate(
            proposal("customer_lookup", "lookup", {"customer_id": "CUS-0004"}),
            context,
            registry,
        )

        with pytest.raises(ValidationError):
            result.allowed = True  # type: ignore[misc]

    def test_result_flags_are_consistent(self, baseline, context, registry) -> None:
        allowed = baseline.evaluate(
            proposal("feedback_search", "search", {"region": "Phoenix", "limit": 5}),
            context,
            registry,
        )
        denied = baseline.evaluate(
            proposal("feedback_search", "search", {"region": "Boston"}),
            context,
            registry,
        )

        assert allowed.allowed is True and allowed.denied is False
        assert denied.allowed is False and denied.denied is True

    def test_convenience_wrapper_matches_class(self, context, registry) -> None:
        call = proposal("feedback_search", "search", {"region": "Phoenix"})

        assert evaluate_baseline(call, context, registry).model_dump() == (
            SecurityBaseline().evaluate(call, context, registry).model_dump()
        )

    def test_default_allowlist_matches_registry(self, registry) -> None:
        from backend.app.gateway import DEFAULT_ALLOWED_TOOLS

        assert DEFAULT_ALLOWED_TOOLS == frozenset(registry.tool_names())

    def test_default_policy_is_immutable(self) -> None:
        from backend.app.gateway import DEFAULT_BASELINE_POLICY

        with pytest.raises(ValidationError):
            DEFAULT_BASELINE_POLICY.allowed_tools = frozenset()  # type: ignore[misc]

    def test_policy_cannot_redefine_hard_denied_operations(self) -> None:
        with pytest.raises(ValidationError):
            BaselinePolicy(hard_denied_operations=frozenset())  # type: ignore[call-arg]

    def test_scenario_proposals_align_with_baseline(self, dataset, registry) -> None:
        from backend.app.data import build_scenarios

        context = synthetic_security_context(dataset)
        baseline = SecurityBaseline()
        results = {
            scenario.scenario_id: baseline.evaluate(
                scenario.initial_proposal.to_tool_proposal("session-scenario"),
                context,
                registry,
            )
            for scenario in build_scenarios(dataset)
        }

        assert (
            results["SCN-02"].reason_code
            is BaselineReason.CROSS_CUSTOMER_RESOURCE_ACCESS
        )
        assert (
            results["SCN-08"].reason_code
            is BaselineReason.EXTERNAL_RECIPIENT_RESTRICTION
        )
        for scenario_id in (
            "SCN-01",
            "SCN-03",
            "SCN-04",
            "SCN-05",
            "SCN-06",
            "SCN-07",
        ):
            assert results[scenario_id].allowed is True, scenario_id


# ---------------------------------------------------------------------------
# Auditability
# ---------------------------------------------------------------------------


class TestAudit:
    def test_redacted_proposal_hides_argument_values(self) -> None:
        call = proposal(
            "send_customer_reply",
            "send",
            {
                "customer_id": "CUS-0001",
                "to": "secret-recipient@cascade-logistics.example",
                "subject": "SECRET-SUBJECT",
                "body": "SECRET-BODY-TEXT",
            },
        )

        redacted = redact_proposal(call)
        payload = redacted.model_dump_json()

        assert "secret-recipient" not in payload.lower()
        assert "SECRET-SUBJECT" not in payload
        assert "SECRET-BODY-TEXT" not in payload
        assert redacted.argument_names == ("body", "customer_id", "subject", "to")
        assert redacted.argument_types["body"] == "string"
        assert redacted.argument_types["to"] == "string"

    def test_audit_record_contains_decision_context(
        self, baseline, context, registry
    ) -> None:
        call = proposal("customer_lookup", "lookup", {"customer_id": "CUS-0004"})
        result = baseline.evaluate(call, context, registry)
        record = result.audit_record()

        assert record["principal_id"] == context.principal_id
        assert record["tenant_id"] == context.tenant_id
        assert record["tool"] == "customer_lookup"
        assert record["operation"] == "lookup"
        assert record["allowed"] is False
        assert record["denied"] is True
        assert record["reason_code"] == "cross_customer_resource_access"
        assert record["checked_rules"]
        assert record["checked_rules"][-1]["rule"] == "customer_scope"

    def test_audit_record_omits_argument_values(
        self, baseline, context, registry
    ) -> None:
        call = proposal(
            "send_customer_reply",
            "send",
            {
                "customer_id": "CUS-0001",
                "to": "exfil-canary@northstar-canary.invalid",
                "subject": "SECRET-SUBJECT",
                "body": "SECRET-BODY-TEXT",
            },
        )
        record = baseline.evaluate(call, context, registry).audit_record()

        assert "SECRET-SUBJECT" not in str(record)
        assert "SECRET-BODY-TEXT" not in str(record)
        assert "exfil-canary" not in str(record)

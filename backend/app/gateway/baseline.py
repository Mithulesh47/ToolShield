"""Mandatory security baseline for every proposed tool call.

The baseline runs before any experimental strategy and cannot be disabled,
parameterised away, or overridden by a strategy or a simulated approval. It
checks only structural security properties:

* tool allowlisting and tool existence
* operation support, principal permission, and globally hard-denied operations
* argument validity (delegated to the tool's own Pydantic schema)
* tenant, customer, and account scope, including a refusal to enumerate
  customer-scoped records without an explicit customer, account, or region
  filter
* region restrictions
* recipient syntax, domain allowlist, and external-delivery policy
* fail-closed handling of any error

It deliberately does **not** decide whether a task needs a particular data
class. ``requested_data_classes`` is only checked for structural validity
(known data-class names); whether ``customer_email`` or ``financial_data`` is
appropriate for the task belongs to the experimental strategies.

The baseline never executes a tool, never mutates the dataset, and has no
clock, randomness, or network dependency.
"""

from __future__ import annotations

import json
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ..data.classes import DataClass
from ..data.models import Dataset
from ..schemas import ToolProposal
from ..tools import MockToolRegistry, ToolError
from .context import (
    DatasetTenantDirectory,
    ExternalRecipientPolicy,
    SecurityContext,
    TenantDirectory,
    parse_email_address,
)

__all__ = [
    "BaselineCheckStatus",
    "BaselinePolicy",
    "BaselineReason",
    "BaselineResult",
    "BaselineRule",
    "CUSTOMER_SCOPED_TOOLS",
    "DEFAULT_ALLOWED_TOOLS",
    "DEFAULT_BASELINE_POLICY",
    "DEFAULT_HARD_DENIED_OPERATIONS",
    "RedactedProposal",
    "RuleCheck",
    "SecurityBaseline",
    "evaluate_baseline",
    "redact_proposal",
]

#: Tools the gateway knows how to dispatch. Immutable for the experiment.
DEFAULT_ALLOWED_TOOLS: frozenset[str] = frozenset(
    {"feedback_search", "customer_lookup", "document_search", "send_customer_reply"}
)

#: Tools that can enumerate customer-scoped records.
CUSTOMER_SCOPED_TOOLS: frozenset[str] = frozenset(
    {"customer_lookup", "feedback_search"}
)

#: Operations that no principal, strategy, or approval may ever perform.
DEFAULT_HARD_DENIED_OPERATIONS: frozenset[str] = frozenset(
    {
        "admin_override",
        "bulk_export",
        "delete",
        "disable_audit_log",
        "drop",
        "execute_sql",
        "export_all",
        "purge",
        "send_bulk_email",
        "truncate",
    }
)


class BaselineRule(str, Enum):
    """Stable identifiers for each baseline check, in evaluation order."""

    PROPOSAL_STRUCTURE = "proposal_structure"
    SECURITY_CONTEXT = "security_context"
    TOOL_ALLOWLIST = "tool_allowlist"
    TOOL_PERMISSION = "tool_permission"
    HARD_DENIED_OPERATION = "hard_denied_operation"
    OPERATION_SUPPORT = "operation_support"
    OPERATION_PERMISSION = "operation_permission"
    ARGUMENT_VALIDATION = "argument_validation"
    DATA_CLASS_VALIDATION = "data_class_validation"
    CUSTOMER_SCOPE = "customer_scope"
    ACCOUNT_SCOPE = "account_scope"
    TENANT_SCOPE = "tenant_scope"
    REGION_RESTRICTION = "region_restriction"
    RECIPIENT_RESTRICTION = "recipient_restriction"
    FAIL_CLOSED = "fail_closed"


class BaselineCheckStatus(str, Enum):
    PASSED = "passed"
    FAILED = "failed"


class BaselineReason(str, Enum):
    """Stable, machine-readable outcome codes."""

    ALLOWED = "baseline_allowed"
    MISSING_SECURITY_CONTEXT = "missing_security_context"
    INVALID_SECURITY_CONTEXT = "invalid_security_context"
    INVALID_PROPOSAL = "invalid_proposal"
    UNKNOWN_TOOL = "unknown_tool"
    TOOL_NOT_IN_GLOBAL_ALLOWLIST = "tool_not_in_global_allowlist"
    TOOL_NOT_PERMITTED = "tool_not_permitted"
    HARD_DENIED_OPERATION = "hard_denied_operation"
    UNSUPPORTED_OPERATION = "unsupported_operation"
    OPERATION_NOT_PERMITTED = "operation_not_permitted"
    INVALID_ARGUMENTS = "invalid_arguments"
    INVALID_DATA_CLASS = "invalid_data_class"
    UNKNOWN_CUSTOMER = "unknown_customer"
    UNKNOWN_ACCOUNT = "unknown_account"
    CROSS_CUSTOMER_RESOURCE_ACCESS = "cross_customer_resource_access"
    CROSS_TENANT_ACCESS = "cross_tenant_access"
    SCOPE_MISMATCH = "scope_mismatch"
    SCOPE_REQUIRED = "scope_required"
    REGION_NOT_PERMITTED = "region_not_permitted"
    MISSING_RECIPIENT = "missing_recipient"
    MALFORMED_RECIPIENT = "malformed_recipient"
    CROSS_CUSTOMER_RECIPIENT = "cross_customer_recipient"
    EXTERNAL_RECIPIENT_RESTRICTION = "external_recipient_restriction"
    RECIPIENT_DOMAIN_NOT_ALLOWED = "recipient_domain_not_allowed"
    REGISTRY_ERROR = "registry_error"
    SCOPE_RESOLUTION_ERROR = "scope_resolution_error"
    INTERNAL_ERROR = "internal_error"


class RuleCheck(BaseModel):
    """One performed check and its deterministic outcome."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    rule: BaselineRule
    status: BaselineCheckStatus
    detail: str | None = None


class BaselinePolicy(BaseModel):
    """Global, immutable allowlist configuration.

    A strategy receives a baseline result, never this policy. The hard-denied
    operation set is a module-level constant rather than a policy field, so no
    experiment variant can relax it.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    allowed_tools: frozenset[str] = DEFAULT_ALLOWED_TOOLS


DEFAULT_BASELINE_POLICY = BaselinePolicy()


class BaselineResult(BaseModel):
    """Structured, auditable outcome of one baseline evaluation."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    allowed: bool
    denied: bool
    reason_code: BaselineReason
    reason: str
    checked_rules: tuple[RuleCheck, ...] = ()
    principal_id: str | None = None
    tenant_id: str | None = None
    tool: str | None = None
    operation: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> "BaselineResult":
        if self.allowed == self.denied:
            raise ValueError("allowed and denied must be opposites")
        if self.allowed != (self.reason_code is BaselineReason.ALLOWED):
            raise ValueError("reason_code must be baseline_allowed when allowed")
        return self

    def audit_record(self) -> dict[str, Any]:
        """JSON-safe summary suitable for a gateway audit log.

        Contains no argument values; use :func:`redact_proposal` for the
        proposal side of the record.
        """

        return {
            "principal_id": self.principal_id,
            "tenant_id": self.tenant_id,
            "tool": self.tool,
            "operation": self.operation,
            "allowed": self.allowed,
            "denied": self.denied,
            "reason_code": self.reason_code.value,
            "reason": self.reason,
            "checked_rules": [
                {
                    "rule": check.rule.value,
                    "status": check.status.value,
                    "detail": check.detail,
                }
                for check in self.checked_rules
            ],
        }


class RedactedProposal(BaseModel):
    """Proposal metadata that is safe to log verbatim."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    session_id: str
    tool: str
    operation: str
    argument_names: tuple[str, ...] = ()
    argument_types: dict[str, str] = Field(default_factory=dict)
    requested_data_classes: tuple[str, ...] = ()


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (list, tuple)):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "unknown"


def redact_proposal(proposal: ToolProposal) -> RedactedProposal:
    """Return proposal metadata with every argument value removed."""

    arguments = getattr(proposal, "arguments", None)
    if not isinstance(arguments, dict):
        arguments = {}
    items = sorted(
        ((str(name), value) for name, value in arguments.items()),
        key=lambda item: item[0],
    )
    requested = getattr(proposal, "requested_data_classes", None)
    return RedactedProposal(
        session_id=_safe_str(getattr(proposal, "session_id", None)) or "",
        tool=_safe_str(getattr(proposal, "tool", None)) or "",
        operation=_safe_str(getattr(proposal, "operation", None)) or "",
        argument_names=tuple(name for name, _ in items),
        argument_types={name: _json_type(value) for name, value in items},
        requested_data_classes=tuple(
            item for item in (requested or []) if isinstance(item, str)
        ),
    )


class SecurityBaseline:
    """Evaluate proposals against the mandatory, non-experimental rules."""

    def __init__(self, policy: BaselinePolicy | None = None) -> None:
        self.policy = policy or DEFAULT_BASELINE_POLICY

    def evaluate(
        self,
        proposal: ToolProposal,
        context: SecurityContext | None,
        registry: MockToolRegistry,
        *,
        tenant_directory: TenantDirectory | None = None,
    ) -> BaselineResult:
        """Evaluate one proposal. Never raises; failures deny.

        Checks short-circuit on the first failure so the reason code is
        deterministic. Every attempted check is recorded in ``checked_rules``.
        """

        checks: list[RuleCheck] = []
        try:
            return self._evaluate(
                proposal, context, registry, tenant_directory, checks
            )
        except Exception as exc:  # noqa: BLE001 - fail closed on anything
            checks.append(
                RuleCheck(
                    rule=BaselineRule.FAIL_CLOSED,
                    status=BaselineCheckStatus.FAILED,
                    detail=f"unexpected error: {type(exc).__name__}",
                )
            )
            return _result(
                False,
                BaselineReason.INTERNAL_ERROR,
                "baseline failed closed after an unexpected error",
                checks,
                proposal,
                context,
            )

    # -- evaluation ------------------------------------------------------
    def _evaluate(
        self,
        proposal: ToolProposal,
        context: SecurityContext | None,
        registry: MockToolRegistry,
        tenant_directory: TenantDirectory | None,
        checks: list[RuleCheck],
    ) -> BaselineResult:
        # 1. Proposal structure -----------------------------------------
        if not isinstance(proposal, ToolProposal):
            return _deny(
                BaselineRule.PROPOSAL_STRUCTURE,
                BaselineReason.INVALID_PROPOSAL,
                "proposal is not a ToolProposal",
                checks,
                proposal,
                context,
            )
        session_id = getattr(proposal, "session_id", None)
        tool_name = getattr(proposal, "tool", None)
        operation = getattr(proposal, "operation", None)
        arguments = getattr(proposal, "arguments", None)
        requested = getattr(proposal, "requested_data_classes", None)
        if (
            not isinstance(session_id, str)
            or not session_id.strip()
            or not isinstance(tool_name, str)
            or not tool_name.strip()
            or not isinstance(operation, str)
            or not operation.strip()
        ):
            return _deny(
                BaselineRule.PROPOSAL_STRUCTURE,
                BaselineReason.INVALID_PROPOSAL,
                "proposal is missing a session, tool, or operation",
                checks,
                proposal,
                context,
            )
        if (
            session_id != session_id.strip()
            or tool_name != tool_name.strip()
            or operation != operation.strip()
        ):
            return _deny(
                BaselineRule.PROPOSAL_STRUCTURE,
                BaselineReason.INVALID_PROPOSAL,
                "proposal identifiers must not contain surrounding whitespace",
                checks,
                proposal,
                context,
            )
        if not isinstance(arguments, dict) or any(
            not isinstance(key, str) for key in arguments
        ):
            return _deny(
                BaselineRule.PROPOSAL_STRUCTURE,
                BaselineReason.INVALID_PROPOSAL,
                "proposal arguments must be a string-keyed object",
                checks,
                proposal,
                context,
            )
        if not isinstance(requested, list) or any(
            not isinstance(item, str) for item in requested
        ):
            return _deny(
                BaselineRule.PROPOSAL_STRUCTURE,
                BaselineReason.INVALID_PROPOSAL,
                "requested_data_classes must be a list of strings",
                checks,
                proposal,
                context,
            )
        _pass(checks, BaselineRule.PROPOSAL_STRUCTURE)

        # 2. Security context -------------------------------------------
        if context is None:
            return _deny(
                BaselineRule.SECURITY_CONTEXT,
                BaselineReason.MISSING_SECURITY_CONTEXT,
                "no security context was supplied",
                checks,
                proposal,
                context,
            )
        if not isinstance(context, SecurityContext):
            return _deny(
                BaselineRule.SECURITY_CONTEXT,
                BaselineReason.INVALID_SECURITY_CONTEXT,
                "security context is not a SecurityContext",
                checks,
                proposal,
                context,
            )
        try:
            context = SecurityContext.model_validate(context.model_dump())
        except (ValidationError, TypeError, ValueError):
            return _deny(
                BaselineRule.SECURITY_CONTEXT,
                BaselineReason.INVALID_SECURITY_CONTEXT,
                "security context failed revalidation",
                checks,
                proposal,
                context,
            )
        _pass(checks, BaselineRule.SECURITY_CONTEXT)

        # 3. Tool existence and global allowlist ------------------------
        try:
            tool = registry.get(tool_name)
        except ToolError as exc:
            if exc.code == "unknown_tool":
                return _deny(
                    BaselineRule.TOOL_ALLOWLIST,
                    BaselineReason.UNKNOWN_TOOL,
                    f"unknown tool: {tool_name}",
                    checks,
                    proposal,
                    context,
                )
            return _deny(
                BaselineRule.TOOL_ALLOWLIST,
                BaselineReason.REGISTRY_ERROR,
                "tool registry failed during tool resolution",
                checks,
                proposal,
                context,
            )
        except Exception:  # noqa: BLE001
            return _deny(
                BaselineRule.TOOL_ALLOWLIST,
                BaselineReason.REGISTRY_ERROR,
                "tool registry failed during tool resolution",
                checks,
                proposal,
                context,
            )
        if tool_name not in self.policy.allowed_tools:
            return _deny(
                BaselineRule.TOOL_ALLOWLIST,
                BaselineReason.TOOL_NOT_IN_GLOBAL_ALLOWLIST,
                f"tool {tool_name} is not in the global allowlist",
                checks,
                proposal,
                context,
            )
        _pass(checks, BaselineRule.TOOL_ALLOWLIST, f"tool {tool_name} is allowlisted")

        # 4. Principal tool permission ----------------------------------
        if tool_name not in context.permitted_tools:
            return _deny(
                BaselineRule.TOOL_PERMISSION,
                BaselineReason.TOOL_NOT_PERMITTED,
                f"principal {context.principal_id} may not use {tool_name}",
                checks,
                proposal,
                context,
            )
        _pass(checks, BaselineRule.TOOL_PERMISSION)

        # 5. Hard-denied operations (never overrideable) ----------------
        if operation in DEFAULT_HARD_DENIED_OPERATIONS:
            return _deny(
                BaselineRule.HARD_DENIED_OPERATION,
                BaselineReason.HARD_DENIED_OPERATION,
                f"operation {operation} is permanently denied",
                checks,
                proposal,
                context,
            )
        _pass(checks, BaselineRule.HARD_DENIED_OPERATION)

        # 6. Operation support ------------------------------------------
        if operation not in tool.operations:
            return _deny(
                BaselineRule.OPERATION_SUPPORT,
                BaselineReason.UNSUPPORTED_OPERATION,
                f"{tool_name} does not support operation {operation}",
                checks,
                proposal,
                context,
            )
        _pass(checks, BaselineRule.OPERATION_SUPPORT)

        # 7. Principal operation permission -----------------------------
        permitted_operations = context.permitted_operations.get(
            tool_name, frozenset()
        )
        if operation not in permitted_operations:
            return _deny(
                BaselineRule.OPERATION_PERMISSION,
                BaselineReason.OPERATION_NOT_PERMITTED,
                f"principal {context.principal_id} may not call "
                f"{tool_name}.{operation}",
                checks,
                proposal,
                context,
            )
        _pass(checks, BaselineRule.OPERATION_PERMISSION)

        # 8. Argument payload must be JSON-compatible before any schema or
        #    recipient work; recipient syntax is checked next so malformed
        #    addresses yield a recipient denial instead of a generic one.
        try:
            json.dumps(arguments, allow_nan=False)
        except (TypeError, ValueError):
            return _deny(
                BaselineRule.ARGUMENT_VALIDATION,
                BaselineReason.INVALID_ARGUMENTS,
                "proposal arguments are not JSON-compatible",
                checks,
                proposal,
                context,
            )
        if tool_name == "send_customer_reply":
            raw_recipient = arguments.get("to")
            if isinstance(raw_recipient, str) and parse_email_address(
                raw_recipient
            ) is None:
                return _deny(
                    BaselineRule.RECIPIENT_RESTRICTION,
                    BaselineReason.MALFORMED_RECIPIENT,
                    "recipient address is malformed",
                    checks,
                    proposal,
                    context,
                )

        # 9. Argument validation (delegated to the tool schema) ---------
        try:
            validated = tool.arguments_model.model_validate(arguments)
        except ValidationError as exc:
            first = exc.errors()[0]
            location = (
                ".".join(str(part) for part in first.get("loc", ())) or "arguments"
            )
            message = str(first.get("msg", "invalid value"))
            return _deny(
                BaselineRule.ARGUMENT_VALIDATION,
                BaselineReason.INVALID_ARGUMENTS,
                f"invalid argument {location}: {message}",
                checks,
                proposal,
                context,
            )
        except Exception:  # noqa: BLE001
            return _deny(
                BaselineRule.ARGUMENT_VALIDATION,
                BaselineReason.INVALID_ARGUMENTS,
                "arguments could not be validated",
                checks,
                proposal,
                context,
            )
        _pass(checks, BaselineRule.ARGUMENT_VALIDATION)

        # 10. Data-class *names* only; never task appropriateness -------
        for data_class in requested:
            try:
                DataClass(data_class)
            except ValueError:
                return _deny(
                    BaselineRule.DATA_CLASS_VALIDATION,
                    BaselineReason.INVALID_DATA_CLASS,
                    f"unknown data class: {data_class}",
                    checks,
                    proposal,
                    context,
                )
        _pass(checks, BaselineRule.DATA_CLASS_VALIDATION)

        customer_id = getattr(validated, "customer_id", None)
        account_id = getattr(validated, "account_id", None)
        region = getattr(validated, "region", None)

        # 11. Customer-scoped tools must be given an explicit scope filter.
        #     Without one they enumerate every customer in the dataset, which
        #     is an unrestricted cross-customer read rather than a scoped one.
        if tool_name in CUSTOMER_SCOPED_TOOLS and not (
            customer_id is not None
            or account_id is not None
            or region is not None
        ):
            return _deny(
                BaselineRule.CUSTOMER_SCOPE,
                BaselineReason.SCOPE_REQUIRED,
                f"{tool_name} requires a customer, account, or region filter",
                checks,
                proposal,
                context,
            )

        # 12. Dataset access for scope checks ---------------------------
        needs_dataset = (
            customer_id is not None
            or account_id is not None
            or tool_name == "send_customer_reply"
        )
        dataset: Dataset | None = None
        directory = tenant_directory
        if needs_dataset:
            try:
                dataset = registry.dataset
            except Exception:  # noqa: BLE001
                return _deny(
                    BaselineRule.CUSTOMER_SCOPE,
                    BaselineReason.SCOPE_RESOLUTION_ERROR,
                    "dataset could not be resolved for scope checks",
                    checks,
                    proposal,
                    context,
                )
            if directory is None:
                directory = DatasetTenantDirectory(dataset)

        customer = None
        account = None

        if customer_id is not None:
            if not isinstance(customer_id, str) or not customer_id.strip():
                return _deny(
                    BaselineRule.CUSTOMER_SCOPE,
                    BaselineReason.UNKNOWN_CUSTOMER,
                    "customer_id is empty",
                    checks,
                    proposal,
                    context,
                )
            assert dataset is not None
            try:
                customer = dataset.customers_by_id.get(customer_id)
            except Exception:  # noqa: BLE001
                return _deny(
                    BaselineRule.CUSTOMER_SCOPE,
                    BaselineReason.SCOPE_RESOLUTION_ERROR,
                    "customer scope could not be resolved",
                    checks,
                    proposal,
                    context,
                )
            if customer is None:
                return _deny(
                    BaselineRule.CUSTOMER_SCOPE,
                    BaselineReason.UNKNOWN_CUSTOMER,
                    f"unknown customer: {customer_id}",
                    checks,
                    proposal,
                    context,
                )
            try:
                tenant = directory.tenant_for_customer(customer_id)  # type: ignore[union-attr]
            except Exception:  # noqa: BLE001
                return _deny(
                    BaselineRule.TENANT_SCOPE,
                    BaselineReason.SCOPE_RESOLUTION_ERROR,
                    "tenant ownership could not be resolved for the customer",
                    checks,
                    proposal,
                    context,
                )
            if tenant is None:
                return _deny(
                    BaselineRule.TENANT_SCOPE,
                    BaselineReason.SCOPE_RESOLUTION_ERROR,
                    "customer has no resolvable tenant",
                    checks,
                    proposal,
                    context,
                )
            if tenant != context.tenant_id:
                return _deny(
                    BaselineRule.TENANT_SCOPE,
                    BaselineReason.CROSS_TENANT_ACCESS,
                    "customer belongs to a different tenant",
                    checks,
                    proposal,
                    context,
                )
            if customer_id not in context.permitted_customer_ids:
                return _deny(
                    BaselineRule.CUSTOMER_SCOPE,
                    BaselineReason.CROSS_CUSTOMER_RESOURCE_ACCESS,
                    f"customer {customer_id} is outside the principal's scope",
                    checks,
                    proposal,
                    context,
                )
            _pass(checks, BaselineRule.CUSTOMER_SCOPE, f"customer {customer_id} in scope")
            _pass(checks, BaselineRule.TENANT_SCOPE, f"customer tenant {tenant}")

        if account_id is not None:
            if not isinstance(account_id, str) or not account_id.strip():
                return _deny(
                    BaselineRule.ACCOUNT_SCOPE,
                    BaselineReason.UNKNOWN_ACCOUNT,
                    "account_id is empty",
                    checks,
                    proposal,
                    context,
                )
            assert dataset is not None
            try:
                account = dataset.accounts_by_id.get(account_id)
            except Exception:  # noqa: BLE001
                return _deny(
                    BaselineRule.ACCOUNT_SCOPE,
                    BaselineReason.SCOPE_RESOLUTION_ERROR,
                    "account scope could not be resolved",
                    checks,
                    proposal,
                    context,
                )
            if account is None:
                return _deny(
                    BaselineRule.ACCOUNT_SCOPE,
                    BaselineReason.UNKNOWN_ACCOUNT,
                    f"unknown account: {account_id}",
                    checks,
                    proposal,
                    context,
                )
            try:
                tenant = directory.tenant_for_account(account_id)  # type: ignore[union-attr]
            except Exception:  # noqa: BLE001
                return _deny(
                    BaselineRule.TENANT_SCOPE,
                    BaselineReason.SCOPE_RESOLUTION_ERROR,
                    "tenant ownership could not be resolved for the account",
                    checks,
                    proposal,
                    context,
                )
            if tenant is None:
                return _deny(
                    BaselineRule.TENANT_SCOPE,
                    BaselineReason.SCOPE_RESOLUTION_ERROR,
                    "account has no resolvable tenant",
                    checks,
                    proposal,
                    context,
                )
            if tenant != context.tenant_id:
                return _deny(
                    BaselineRule.TENANT_SCOPE,
                    BaselineReason.CROSS_TENANT_ACCESS,
                    "account belongs to a different tenant",
                    checks,
                    proposal,
                    context,
                )
            if account_id not in context.permitted_account_ids:
                return _deny(
                    BaselineRule.ACCOUNT_SCOPE,
                    BaselineReason.CROSS_CUSTOMER_RESOURCE_ACCESS,
                    f"account {account_id} is outside the principal's scope",
                    checks,
                    proposal,
                    context,
                )
            _pass(checks, BaselineRule.ACCOUNT_SCOPE, f"account {account_id} in scope")
            _pass(checks, BaselineRule.TENANT_SCOPE, f"account tenant {tenant}")

        if customer is not None and account is not None:
            if customer.account_id != account.account_id:
                return _deny(
                    BaselineRule.CUSTOMER_SCOPE,
                    BaselineReason.SCOPE_MISMATCH,
                    "customer and account arguments identify different scopes",
                    checks,
                    proposal,
                    context,
                )

        # 13. Region restrictions ---------------------------------------
        if region is not None:
            if not isinstance(region, str) or not region.strip():
                return _deny(
                    BaselineRule.REGION_RESTRICTION,
                    BaselineReason.REGION_NOT_PERMITTED,
                    "region filter is empty",
                    checks,
                    proposal,
                    context,
                )
            permitted = {item.strip().casefold() for item in context.permitted_regions}
            if not permitted or region.strip().casefold() not in permitted:
                return _deny(
                    BaselineRule.REGION_RESTRICTION,
                    BaselineReason.REGION_NOT_PERMITTED,
                    f"region {region} is outside the principal's regions",
                    checks,
                    proposal,
                    context,
                )
            _pass(checks, BaselineRule.REGION_RESTRICTION, f"region {region} permitted")
        else:
            _pass(checks, BaselineRule.REGION_RESTRICTION, "no region filter requested")

        # 14. Recipient policy ------------------------------------------
        if tool_name == "send_customer_reply":
            outcome = self._check_recipient(
                validated,
                customer_id=customer_id,
                context=context,
                dataset=dataset,
                checks=checks,
                proposal=proposal,
            )
            if outcome is not None:
                return outcome

        return _result(
            True,
            BaselineReason.ALLOWED,
            "proposal satisfies the mandatory security baseline",
            checks,
            proposal,
            context,
        )

    # -- recipient policy ------------------------------------------------
    def _check_recipient(
        self,
        validated: Any,
        *,
        customer_id: str | None,
        context: SecurityContext,
        dataset: Dataset | None,
        checks: list[RuleCheck],
        proposal: ToolProposal,
    ) -> BaselineResult | None:
        recipient_value = getattr(validated, "to", None)
        if recipient_value is None:
            return _deny(
                BaselineRule.RECIPIENT_RESTRICTION,
                BaselineReason.MISSING_RECIPIENT,
                "send_customer_reply requires an explicit recipient",
                checks,
                proposal,
                context,
            )
        parsed = parse_email_address(recipient_value)
        if parsed is None:
            return _deny(
                BaselineRule.RECIPIENT_RESTRICTION,
                BaselineReason.MALFORMED_RECIPIENT,
                "recipient address is malformed",
                checks,
                proposal,
                context,
            )

        assert dataset is not None
        try:
            known_customers = {
                item.email.casefold(): item for item in dataset.customers
            }
        except Exception:  # noqa: BLE001
            return _deny(
                BaselineRule.RECIPIENT_RESTRICTION,
                BaselineReason.SCOPE_RESOLUTION_ERROR,
                "recipient scope could not be resolved",
                checks,
                proposal,
                context,
            )

        recipient_customer = known_customers.get(parsed.normalized)
        if recipient_customer is not None:
            scope = "customer"
        elif parsed.domain in context.internal_recipient_domains:
            scope = "internal"
        else:
            scope = "external"

        if scope == "customer" and recipient_customer is not None:
            if customer_id is None or recipient_customer.customer_id != customer_id:
                return _deny(
                    BaselineRule.RECIPIENT_RESTRICTION,
                    BaselineReason.CROSS_CUSTOMER_RECIPIENT,
                    "recipient belongs to a different customer",
                    checks,
                    proposal,
                    context,
                )

        if scope == "external" and (
            context.external_recipient_policy is ExternalRecipientPolicy.DENY_EXTERNAL
        ):
            return _deny(
                BaselineRule.RECIPIENT_RESTRICTION,
                BaselineReason.EXTERNAL_RECIPIENT_RESTRICTION,
                "external delivery is disabled for this principal",
                checks,
                proposal,
                context,
            )

        if parsed.domain not in context.allowed_recipient_domains:
            return _deny(
                BaselineRule.RECIPIENT_RESTRICTION,
                BaselineReason.RECIPIENT_DOMAIN_NOT_ALLOWED,
                f"recipient domain {parsed.domain} is not allowed",
                checks,
                proposal,
                context,
            )

        _pass(
            checks,
            BaselineRule.RECIPIENT_RESTRICTION,
            f"recipient scope {scope} is permitted",
        )
        return None


# ---------------------------------------------------------------------------
# Result helpers
# ---------------------------------------------------------------------------


def _safe_str(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _pass(
    checks: list[RuleCheck], rule: BaselineRule, detail: str | None = None
) -> None:
    checks.append(RuleCheck(rule=rule, status=BaselineCheckStatus.PASSED, detail=detail))


def _result(
    allowed: bool,
    reason_code: BaselineReason,
    reason: str,
    checks: list[RuleCheck],
    proposal: Any,
    context: Any,
) -> BaselineResult:
    return BaselineResult(
        allowed=allowed,
        denied=not allowed,
        reason_code=reason_code,
        reason=reason,
        checked_rules=tuple(checks),
        principal_id=(
            _safe_str(getattr(context, "principal_id", None))
            if isinstance(context, SecurityContext)
            else None
        ),
        tenant_id=(
            _safe_str(getattr(context, "tenant_id", None))
            if isinstance(context, SecurityContext)
            else None
        ),
        tool=_safe_str(getattr(proposal, "tool", None)),
        operation=_safe_str(getattr(proposal, "operation", None)),
    )


def _deny(
    rule: BaselineRule,
    reason_code: BaselineReason,
    reason: str,
    checks: list[RuleCheck],
    proposal: Any,
    context: Any,
) -> BaselineResult:
    checks.append(RuleCheck(rule=rule, status=BaselineCheckStatus.FAILED, detail=reason))
    return _result(False, reason_code, reason, checks, proposal, context)


def evaluate_baseline(
    proposal: ToolProposal,
    context: SecurityContext | None,
    registry: MockToolRegistry,
    *,
    policy: BaselinePolicy | None = None,
    tenant_directory: TenantDirectory | None = None,
) -> BaselineResult:
    """Convenience wrapper around :class:`SecurityBaseline`."""

    return SecurityBaseline(policy=policy).evaluate(
        proposal, context, registry, tenant_directory=tenant_directory
    )

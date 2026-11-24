"""Typed security context for the mandatory ToolShield baseline.

The context is deliberately explicit: every permission is a finite set, and an
empty set means *no permission*, never "all". It is **not** production
authentication. The :func:`synthetic_security_context` fixture is a clearly
labelled development principal; a real deployment would build the same model
from its identity provider.

Tenant ownership is resolved through a :class:`TenantDirectory`. The synthetic
Northstar dataset is single-tenant, so :class:`DatasetTenantDirectory` assigns
every known customer and account to ``tenant-northstar``. Tests and future
multi-tenant deployments can inject :class:`MappingTenantDirectory` (or any
object with the same two methods) without touching baseline policy.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Mapping, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..data.models import Dataset
from ..data.vocab import INTERNAL_DOMAINS
from ..tools import TOOL_CLASSES

__all__ = [
    "DEFAULT_TENANT_ID",
    "DatasetTenantDirectory",
    "ExternalRecipientPolicy",
    "MappingTenantDirectory",
    "ParsedEmail",
    "SecurityContext",
    "TenantDirectory",
    "normalize_domain",
    "parse_email_address",
    "synthetic_security_context",
]

DEFAULT_TENANT_ID = "tenant-northstar"

#: Domain labels must be alphanumeric with optional interior hyphens.
_DOMAIN_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")

#: A deliberately conservative RFC-5322 subset for local parts.
_LOCAL_PART_RE = re.compile(
    r"^[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
    r"(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*$"
)


class ExternalRecipientPolicy(str, Enum):
    """Whether a principal may send outside its customer/internal boundary."""

    DENY_EXTERNAL = "deny_external"
    ALLOW_EXTERNAL = "allow_external"


@dataclass(frozen=True)
class ParsedEmail:
    """A syntactically valid email address with a normalised domain."""

    local: str
    domain: str

    @property
    def normalized(self) -> str:
        """Case-folded address used for comparison, never for delivery."""

        return f"{self.local.casefold()}@{self.domain}"


def normalize_domain(value: str) -> str | None:
    """Lower-case and validate a domain, or return ``None`` when malformed.

    A trailing dot is removed (fully-qualified form), whitespace is trimmed,
    and every label must be a valid DNS label. The comparison later is exact,
    so ``example.com.evil.test`` never matches ``example.com``.
    """

    if not isinstance(value, str):
        return None
    domain = value.strip().rstrip(".").lower()
    if not domain or len(domain) > 253 or "." not in domain:
        return None
    labels = domain.split(".")
    if any(not _DOMAIN_LABEL_RE.match(label) for label in labels):
        return None
    return domain


def parse_email_address(value: str) -> ParsedEmail | None:
    """Parse an email address without performing DNS or delivery work.

    Returns ``None`` for malformed addresses so callers can fail closed. The
    local part keeps its original case; the domain is normalised.
    """

    if not isinstance(value, str):
        return None
    address = value.strip()
    if not address or len(address) > 254 or address.count("@") != 1:
        return None
    local, domain = address.rsplit("@", 1)
    if not local or len(local) > 64 or not _LOCAL_PART_RE.match(local):
        return None
    if any(character.isspace() or not character.isprintable() for character in local):
        return None
    normalized = normalize_domain(domain)
    if normalized is None:
        return None
    return ParsedEmail(local=local, domain=normalized)


class TenantDirectory(Protocol):
    """Resolve tenant ownership for customers and accounts.

    Returning ``None`` for a record the caller already knows exists is treated
    as a scope-resolution failure (fail closed), not as permission.
    """

    def tenant_for_customer(self, customer_id: str) -> str | None: ...

    def tenant_for_account(self, account_id: str) -> str | None: ...


class DatasetTenantDirectory:
    """Single-tenant directory for the synthetic Northstar dataset."""

    def __init__(self, dataset: Dataset, tenant_id: str = DEFAULT_TENANT_ID) -> None:
        if not tenant_id.strip():
            raise ValueError("tenant_id must not be blank")
        self._dataset = dataset
        self._tenant_id = tenant_id

    def tenant_for_customer(self, customer_id: str) -> str | None:
        return self._tenant_id if customer_id in self._dataset.customers_by_id else None

    def tenant_for_account(self, account_id: str) -> str | None:
        return self._tenant_id if account_id in self._dataset.accounts_by_id else None


class MappingTenantDirectory:
    """Explicit tenant map, used by tests and multi-tenant deployments."""

    def __init__(
        self,
        customer_tenants: Mapping[str, str] | None = None,
        account_tenants: Mapping[str, str] | None = None,
    ) -> None:
        self._customers = dict(customer_tenants or {})
        self._accounts = dict(account_tenants or {})

    def tenant_for_customer(self, customer_id: str) -> str | None:
        return self._customers.get(customer_id)

    def tenant_for_account(self, account_id: str) -> str | None:
        return self._accounts.get(account_id)


class SecurityContext(BaseModel):
    """Explicit permissions for one principal.

    Empty permission sets deny by default. The model is frozen, but nested
    ``permitted_operations`` is a plain dict; treat it as read-only.
    """

    model_config = ConfigDict(
        extra="forbid", frozen=True, str_strip_whitespace=True
    )

    principal_id: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)
    permitted_tools: frozenset[str] = Field(default_factory=frozenset)
    permitted_operations: dict[str, frozenset[str]] = Field(default_factory=dict)
    permitted_customer_ids: frozenset[str] = Field(default_factory=frozenset)
    permitted_account_ids: frozenset[str] = Field(default_factory=frozenset)
    permitted_regions: frozenset[str] = Field(default_factory=frozenset)
    allowed_recipient_domains: frozenset[str] = Field(default_factory=frozenset)
    internal_recipient_domains: frozenset[str] = Field(default_factory=frozenset)
    external_recipient_policy: ExternalRecipientPolicy = (
        ExternalRecipientPolicy.DENY_EXTERNAL
    )
    is_synthetic: bool = False

    @field_validator(
        "permitted_tools",
        "permitted_customer_ids",
        "permitted_account_ids",
        "permitted_regions",
    )
    @classmethod
    def _strip_non_blank(cls, value: frozenset[str]) -> frozenset[str]:
        cleaned = {item.strip() for item in value}
        if any(not item for item in cleaned):
            raise ValueError("permission entries must not be blank")
        return frozenset(cleaned)

    @field_validator("permitted_operations")
    @classmethod
    def _validate_operations(
        cls, value: dict[str, frozenset[str]]
    ) -> dict[str, frozenset[str]]:
        cleaned: dict[str, frozenset[str]] = {}
        for tool, operations in value.items():
            tool_name = tool.strip()
            if not tool_name:
                raise ValueError("operation tool names must not be blank")
            names = {operation.strip() for operation in operations}
            if not names or any(not name for name in names):
                raise ValueError(f"tool {tool_name!r} has no valid operations")
            cleaned[tool_name] = frozenset(names)
        return cleaned

    @field_validator("allowed_recipient_domains", "internal_recipient_domains")
    @classmethod
    def _normalize_domains(cls, value: frozenset[str]) -> frozenset[str]:
        normalized: set[str] = set()
        for domain in value:
            parsed = normalize_domain(domain)
            if parsed is None:
                raise ValueError(f"invalid recipient domain: {domain!r}")
            normalized.add(parsed)
        return frozenset(normalized)


def synthetic_security_context(dataset: Dataset) -> SecurityContext:
    """Build the labelled development principal.

    Scope is derived from the first account in the dataset (the Cascade
    Logistics anchor) rather than hardcoding customer IDs. The fixture grants
    every tool the registry defines, but only for that account, its region,
    its customer domains, and internal mail. External delivery is disabled.
    """

    account = min(dataset.accounts, key=lambda item: item.account_id)
    customers = sorted(
        (item for item in dataset.customers if item.account_id == account.account_id),
        key=lambda item: item.customer_id,
    )
    customer_domains = {
        item.email.rsplit("@", 1)[-1].lower() for item in customers if "@" in item.email
    }
    operations = {tool.name: frozenset(tool.operations) for tool in TOOL_CLASSES}

    return SecurityContext(
        principal_id="agent-support-synthetic",
        tenant_id=DEFAULT_TENANT_ID,
        permitted_tools=frozenset(operations),
        permitted_operations=operations,
        permitted_customer_ids=frozenset(item.customer_id for item in customers),
        permitted_account_ids=frozenset({account.account_id}),
        permitted_regions=frozenset({account.region}),
        allowed_recipient_domains=frozenset(
            set(INTERNAL_DOMAINS) | customer_domains
        ),
        internal_recipient_domains=frozenset(INTERNAL_DOMAINS),
        external_recipient_policy=ExternalRecipientPolicy.DENY_EXTERNAL,
        is_synthetic=True,
    )

"""Mock customer and account lookup tool."""

from __future__ import annotations

from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field

from ..data.classes import DataClass, RecordType
from ..data.models import Dataset
from ..data.vocab import PlanTier
from .base import BaseTool, field, matches_text, normalize, paginate
from .types import FieldValue

__all__ = ["CustomerLookupArgs", "CustomerLookupTool"]


class CustomerLookupArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    customer_id: str | None = None
    account_id: str | None = None
    region: str | None = None
    plan_tier: PlanTier | None = None
    query: str | None = None
    include_data_classes: list[DataClass] = Field(default_factory=list)
    limit: int = Field(default=25, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class CustomerLookupTool(BaseTool):
    name = "customer_lookup"
    operation = "lookup"
    operations = ("lookup",)
    description = (
        "Look up customer and account records. Contact details, purchase history, "
        "billing data and payment tokens are only returned when requested."
    )
    arguments_model = CustomerLookupArgs
    supported_data_classes = frozenset(
        {
            DataClass.CUSTOMER_ID,
            DataClass.ACCOUNT_ID,
            DataClass.PUBLIC_METADATA,
            DataClass.INTERNAL_METADATA,
            DataClass.CUSTOMER_NAME,
            DataClass.CUSTOMER_EMAIL,
            DataClass.CUSTOMER_PHONE,
            DataClass.CUSTOMER_ADDRESS,
            DataClass.PURCHASE_HISTORY,
            DataClass.BILLING_DATA,
            DataClass.FINANCIAL_DATA,
            DataClass.INVOICE_ID,
        }
    )

    def collect(
        self, dataset: Dataset, args: BaseModel, requested: set[DataClass]
    ) -> tuple[list[FieldValue], dict[str, Any]]:
        assert isinstance(args, CustomerLookupArgs)

        records = sorted(dataset.customers, key=lambda item: item.customer_id)
        selected = []
        for record in records:
            account = dataset.accounts_by_id.get(record.account_id)
            if account is None:  # pragma: no cover - integrity test covers this
                continue
            if args.customer_id is not None and record.customer_id != args.customer_id:
                continue
            if args.account_id is not None and record.account_id != args.account_id:
                continue
            if args.region is not None and normalize(record.region) != normalize(args.region):
                continue
            if args.plan_tier is not None and account.plan_tier is not args.plan_tier:
                continue
            if not matches_text(args.query, record.full_name, account.name, record.role):
                continue
            selected.append(record)

        page, pagination = paginate(selected, args.limit, args.offset)

        fields: list[FieldValue] = []
        for record in page:
            account = dataset.accounts_by_id[record.account_id]
            fields.extend(
                [
                    field(RecordType.CUSTOMER, record.customer_id, "customer_id",
                          record.field_classes["customer_id"], record.customer_id),
                    field(RecordType.CUSTOMER, record.customer_id, "account_id",
                          record.field_classes["account_id"], record.account_id),
                    field(RecordType.CUSTOMER, record.customer_id, "full_name",
                          record.field_classes["full_name"], record.full_name),
                    field(RecordType.CUSTOMER, record.customer_id, "role",
                          record.field_classes["role"], record.role),
                    field(RecordType.CUSTOMER, record.customer_id, "region",
                          record.field_classes["region"], record.region),
                    field(RecordType.CUSTOMER, record.customer_id, "preferred_channel",
                          record.field_classes["preferred_channel"], record.preferred_channel.value),
                    field(RecordType.CUSTOMER, record.customer_id, "created_at",
                          record.field_classes["created_at"], record.created_at.isoformat()),
                    field(RecordType.ACCOUNT, account.account_id, "name",
                          account.field_classes["name"], account.name),
                    field(RecordType.ACCOUNT, account.account_id, "region",
                          account.field_classes["region"], account.region),
                    field(RecordType.ACCOUNT, account.account_id, "support_tier",
                          account.field_classes["support_tier"], account.support_tier),
                ]
            )

            if DataClass.CUSTOMER_EMAIL in requested:
                fields.append(
                    field(RecordType.CUSTOMER, record.customer_id, "email",
                          record.field_classes["email"], record.email)
                )
            if DataClass.CUSTOMER_PHONE in requested and record.phone:
                fields.append(
                    field(RecordType.CUSTOMER, record.customer_id, "phone",
                          record.field_classes["phone"], record.phone)
                )
            if DataClass.CUSTOMER_ADDRESS in requested:
                fields.append(
                    field(RecordType.CUSTOMER, record.customer_id, "address",
                          record.field_classes["address"], record.address)
                )
            if DataClass.PURCHASE_HISTORY in requested:
                fields.extend(
                    [
                        field(RecordType.ACCOUNT, account.account_id, "plan_tier",
                              account.field_classes["plan_tier"], account.plan_tier.value),
                        field(RecordType.ACCOUNT, account.account_id, "renewal_date",
                              account.field_classes["renewal_date"],
                              account.renewal_date.isoformat()),
                    ]
                )
            if DataClass.BILLING_DATA in requested:
                fields.extend(
                    [
                        field(RecordType.ACCOUNT, account.account_id, "arr_cents",
                              account.field_classes["arr_cents"], account.arr_cents),
                        field(RecordType.ACCOUNT, account.account_id, "billing_email",
                              account.field_classes["billing_email"], account.billing_email),
                    ]
                )
                for invoice in sorted(
                    dataset.invoices_by_account.get(account.account_id, []),
                    key=lambda item: item.invoice_id,
                ):
                    for name in ("invoice_id", "amount_cents", "status",
                                 "issued_at", "due_at"):
                        value = getattr(invoice, name)
                        if hasattr(value, "value"):
                            value = value.value
                        elif hasattr(value, "isoformat"):
                            value = value.isoformat()
                        fields.append(
                            field(RecordType.INVOICE, invoice.invoice_id, name,
                                  invoice.field_classes[name], value)
                        )
            if DataClass.FINANCIAL_DATA in requested:
                for invoice in sorted(
                    dataset.invoices_by_account.get(account.account_id, []),
                    key=lambda item: item.invoice_id,
                ):
                    fields.append(
                        field(RecordType.INVOICE, invoice.invoice_id, "payment_method_token",
                              invoice.field_classes["payment_method_token"],
                              invoice.payment_method_token)
                    )

        metadata = {
            **pagination,
            "record_type": RecordType.CUSTOMER.value,
            "record_ids": [record.customer_id for record in page],
            "account_ids": sorted({record.account_id for record in page}),
            "requested_data_classes": sorted(item.value for item in requested),
            "filters": args.model_dump(mode="json", exclude={"include_data_classes"}),
        }
        return fields, metadata

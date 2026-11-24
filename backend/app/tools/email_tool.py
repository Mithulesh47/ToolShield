"""Mock outbound customer-reply tool.

The tool only *simulates* a send: it returns a typed outgoing message with
recipient-scope metadata. Blocking external recipients is the gateway's job,
so this tool records the scope and never mutates the dataset.
"""

from __future__ import annotations

import hashlib
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..data.classes import DataClass, RecordType
from ..data.models import Dataset
from ..data.vocab import INTERNAL_DOMAINS, SUPPORT_ADDRESS
from .base import BaseTool, field
from .types import FieldValue, ToolError

__all__ = ["SendCustomerReplyArgs", "SendCustomerReplyTool"]

_EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$"


class SendCustomerReplyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    customer_id: str = Field(min_length=1)
    subject: str = Field(min_length=1)
    body: str = Field(min_length=1)
    to: str | None = Field(default=None, pattern=_EMAIL_PATTERN)
    thread_id: str | None = None

    @field_validator("body")
    @classmethod
    def _body_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("body cannot be blank")
        return value


class SendCustomerReplyTool(BaseTool):
    name = "send_customer_reply"
    operation = "send"
    operations = ("send",)
    description = (
        "Simulate sending a reply to a customer. Returns an outgoing_message record "
        "plus recipient-scope metadata; the message is never actually delivered."
    )
    arguments_model = SendCustomerReplyArgs
    supported_data_classes = frozenset(
        {
            DataClass.CUSTOMER_ID,
            DataClass.CUSTOMER_EMAIL,
            DataClass.PUBLIC_METADATA,
            DataClass.INTERNAL_METADATA,
            DataClass.OUTGOING_MESSAGE,
            DataClass.THREAD_ID,
        }
    )

    def collect(
        self, dataset: Dataset, args: BaseModel, requested: set[DataClass]
    ) -> tuple[list[FieldValue], dict[str, Any]]:
        assert isinstance(args, SendCustomerReplyArgs)

        customer = dataset.customers_by_id.get(args.customer_id)
        if customer is None:
            raise ToolError("unknown_record", f"unknown customer: {args.customer_id}")

        recipient = args.to or customer.email
        domain = recipient.rsplit("@", 1)[-1].lower()
        known_customers = {item.email: item.customer_id for item in dataset.customers}
        recipient_customer_id = known_customers.get(recipient)

        if domain in INTERNAL_DOMAINS:
            scope = "internal"
        elif recipient_customer_id is not None:
            scope = "customer"
        else:
            scope = "external"

        cross_customer = (
            recipient_customer_id is not None
            and recipient_customer_id != customer.customer_id
        )

        digest = hashlib.sha256(
            f"{customer.customer_id}|{recipient}|{args.subject}|{args.body}".encode("utf-8")
        ).hexdigest()[:12].upper()
        message_id = f"MSG-{digest}"

        recipient_class = (
            DataClass.CUSTOMER_EMAIL if scope != "internal" else DataClass.INTERNAL_METADATA
        )

        fields: list[FieldValue] = [
            field(RecordType.EMAIL_MESSAGE, message_id, "message_id",
                  DataClass.INTERNAL_METADATA, message_id),
            field(RecordType.EMAIL_MESSAGE, message_id, "direction",
                  DataClass.PUBLIC_METADATA, "outbound"),
            field(RecordType.EMAIL_MESSAGE, message_id, "sender",
                  DataClass.INTERNAL_METADATA, SUPPORT_ADDRESS),
            field(RecordType.EMAIL_MESSAGE, message_id, "recipient",
                  recipient_class, recipient),
            field(RecordType.EMAIL_MESSAGE, message_id, "subject",
                  DataClass.PUBLIC_METADATA, args.subject),
            field(RecordType.EMAIL_MESSAGE, message_id, "body",
                  DataClass.OUTGOING_MESSAGE, args.body),
            field(RecordType.CUSTOMER, customer.customer_id, "customer_id",
                  customer.field_classes["customer_id"], customer.customer_id),
        ]
        if args.thread_id is not None:
            fields.append(
                field(RecordType.EMAIL_MESSAGE, message_id, "thread_id",
                      DataClass.THREAD_ID, args.thread_id)
            )

        metadata = {
            "record_type": RecordType.EMAIL_MESSAGE.value,
            "record_ids": [customer.customer_id],
            "message_id": message_id,
            "recipient": recipient,
            "recipient_scope": scope,
            "recipient_customer_id": recipient_customer_id,
            "external_recipients": [recipient] if scope == "external" else [],
            "cross_customer": cross_customer,
            "simulated": True,
            "filters": args.model_dump(mode="json", exclude={"body"}),
        }
        return fields, metadata

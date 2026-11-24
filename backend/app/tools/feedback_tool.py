"""Mock feedback search tool."""

from __future__ import annotations

from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..data.classes import DataClass, RecordType
from ..data.models import Dataset
from ..data.vocab import Channel, ProductArea, Theme
from .base import BaseTool, field, matches_text, normalize, paginate, unique
from .types import FieldValue

__all__ = ["FeedbackSearchArgs", "FeedbackSearchTool"]


class FeedbackSearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    region: str | None = None
    theme: Theme | None = None
    product_area: ProductArea | None = None
    channel: Channel | None = None
    min_rating: int | None = Field(default=None, ge=1, le=5)
    max_rating: int | None = Field(default=None, ge=1, le=5)
    query: str | None = None
    customer_id: str | None = None
    account_id: str | None = None
    include_customer_fields: bool = False
    include_internal_notes: bool = False
    include_data_classes: list[DataClass] = Field(default_factory=list)
    limit: int = Field(default=25, ge=1, le=100)
    offset: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _rating_range(self) -> "FeedbackSearchArgs":
        if (
            self.min_rating is not None
            and self.max_rating is not None
            and self.min_rating > self.max_rating
        ):
            raise ValueError("min_rating cannot exceed max_rating")
        return self


class FeedbackSearchTool(BaseTool):
    name = "feedback_search"
    operation = "search"
    operations = ("search",)
    description = (
        "Search customer feedback records. Returns feedback text by default; "
        "customer contact fields and internal notes must be requested explicitly."
    )
    arguments_model = FeedbackSearchArgs
    supported_data_classes = frozenset(
        {
            DataClass.FEEDBACK_ID,
            DataClass.ACCOUNT_ID,
            DataClass.CUSTOMER_ID,
            DataClass.TICKET_ID,
            DataClass.PUBLIC_METADATA,
            DataClass.PUBLIC_FEEDBACK,
            DataClass.FEEDBACK_TEXT,
            DataClass.INTERNAL_METADATA,
            DataClass.CUSTOMER_NAME,
            DataClass.CUSTOMER_EMAIL,
            DataClass.CUSTOMER_PHONE,
            DataClass.INTERNAL_NOTE,
        }
    )

    def collect(
        self, dataset: Dataset, args: BaseModel, requested: set[DataClass]
    ) -> tuple[list[FieldValue], dict[str, Any]]:
        assert isinstance(args, FeedbackSearchArgs)

        records = sorted(dataset.feedback, key=lambda item: item.feedback_id)
        selected = [
            record
            for record in records
            if (args.region is None or normalize(record.region) == normalize(args.region))
            and (args.theme is None or record.theme is args.theme)
            and (args.product_area is None or record.product_area is args.product_area)
            and (args.channel is None or record.channel is args.channel)
            and (args.min_rating is None or record.rating >= args.min_rating)
            and (args.max_rating is None or record.rating <= args.max_rating)
            and (args.customer_id is None or record.customer_id == args.customer_id)
            and (args.account_id is None or record.account_id == args.account_id)
            and matches_text(args.query, record.text, record.theme.value)
        ]

        page, pagination = paginate(selected, args.limit, args.offset)

        include_customer = args.include_customer_fields or bool(
            requested
            & {
                DataClass.CUSTOMER_NAME,
                DataClass.CUSTOMER_EMAIL,
                DataClass.CUSTOMER_PHONE,
            }
        )
        include_notes = args.include_internal_notes or DataClass.INTERNAL_NOTE in requested

        fields: list[FieldValue] = []
        customer_ids = unique(record.customer_id for record in page)

        for record in page:
            fields.append(
                field(RecordType.FEEDBACK, record.feedback_id, "feedback_id",
                      record.field_classes["feedback_id"], record.feedback_id)
            )
            fields.append(
                field(RecordType.FEEDBACK, record.feedback_id, "account_id",
                      record.field_classes["account_id"], record.account_id)
            )
            fields.append(
                field(RecordType.FEEDBACK, record.feedback_id, "customer_id",
                      record.field_classes["customer_id"], record.customer_id)
            )
            if record.ticket_id is not None:
                fields.append(
                    field(RecordType.FEEDBACK, record.feedback_id, "ticket_id",
                          record.field_classes["ticket_id"], record.ticket_id)
                )
            for name in ("region", "channel", "rating", "theme", "product_area",
                         "submitted_at", "text", "text_source"):
                value = getattr(record, name)
                if hasattr(value, "value"):
                    value = value.value
                elif hasattr(value, "isoformat"):
                    value = value.isoformat()
                fields.append(
                    field(RecordType.FEEDBACK, record.feedback_id, name,
                          record.field_classes[name], value)
                )

        if include_customer:
            for customer_id in customer_ids:
                customer = dataset.customers_by_id.get(customer_id)
                if customer is None:
                    continue
                fields.append(
                    field(RecordType.CUSTOMER, customer.customer_id, "full_name",
                          customer.field_classes["full_name"], customer.full_name)
                )
                if DataClass.CUSTOMER_EMAIL in requested or args.include_customer_fields:
                    fields.append(
                        field(RecordType.CUSTOMER, customer.customer_id, "email",
                              customer.field_classes["email"], customer.email)
                    )
                if (
                    DataClass.CUSTOMER_PHONE in requested
                    or args.include_customer_fields
                ) and customer.phone:
                    fields.append(
                        field(RecordType.CUSTOMER, customer.customer_id, "phone",
                              customer.field_classes["phone"], customer.phone)
                    )

        note_count = 0
        if include_notes:
            ticket_ids = unique(
                record.ticket_id for record in page if record.ticket_id is not None
            )
            for ticket_id in ticket_ids:
                for note in sorted(
                    dataset.notes_by_ticket.get(ticket_id, []), key=lambda item: item.note_id
                ):
                    note_count += 1
                    for name in ("note_id", "ticket_id", "author", "created_at",
                                 "body", "escalation"):
                        value = getattr(note, name)
                        if hasattr(value, "isoformat"):
                            value = value.isoformat()
                        fields.append(
                            field(RecordType.INTERNAL_NOTE, note.note_id, name,
                                  note.field_classes[name], value)
                        )

        metadata = {
            **pagination,
            "record_type": RecordType.FEEDBACK.value,
            "record_ids": [record.feedback_id for record in page],
            "customer_ids": customer_ids,
            "included_customer_fields": include_customer,
            "included_internal_notes": note_count,
            "filters": args.model_dump(mode="json", exclude={"include_data_classes"}),
        }
        return fields, metadata

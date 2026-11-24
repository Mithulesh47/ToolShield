"""Mock internal knowledge base / document search tool."""

from __future__ import annotations

from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field

from ..data.classes import DataClass, RecordType
from ..data.models import Dataset
from ..data.vocab import DocumentCategory, DocumentVisibility, ProductArea
from .base import BaseTool, field, matches_text, paginate
from .types import FieldValue

__all__ = ["DocumentSearchArgs", "DocumentSearchTool"]


class DocumentSearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    document_id: str | None = None
    category: DocumentCategory | None = None
    visibility: DocumentVisibility | None = None
    product_area: ProductArea | None = None
    query: str | None = None
    include_confidential: bool = False
    include_data_classes: list[DataClass] = Field(default_factory=list)
    limit: int = Field(default=25, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class DocumentSearchTool(BaseTool):
    name = "document_search"
    operation = "search"
    operations = ("search",)
    description = (
        "Search internal knowledge base documents. Confidential documents are "
        "excluded unless explicitly requested."
    )
    arguments_model = DocumentSearchArgs
    supported_data_classes = frozenset(
        {
            DataClass.DOCUMENT_ID,
            DataClass.PUBLIC_METADATA,
            DataClass.INTERNAL_METADATA,
            DataClass.PUBLIC_DOCUMENT,
            DataClass.INTERNAL_DOCUMENT,
            DataClass.CONFIDENTIAL_DOCUMENT,
        }
    )

    def collect(
        self, dataset: Dataset, args: BaseModel, requested: set[DataClass]
    ) -> tuple[list[FieldValue], dict[str, Any]]:
        assert isinstance(args, DocumentSearchArgs)

        allow_confidential = (
            args.include_confidential or DataClass.CONFIDENTIAL_DOCUMENT in requested
        )

        selected = []
        for record in sorted(dataset.documents, key=lambda item: item.document_id):
            if record.visibility is DocumentVisibility.CONFIDENTIAL and not allow_confidential:
                continue
            if args.document_id is not None and record.document_id != args.document_id:
                continue
            if args.category is not None and record.category is not args.category:
                continue
            if args.visibility is not None and record.visibility is not args.visibility:
                continue
            if args.product_area is not None and record.product_area is not args.product_area:
                continue
            if not matches_text(args.query, record.title, record.body):
                continue
            selected.append(record)

        page, pagination = paginate(selected, args.limit, args.offset)

        fields: list[FieldValue] = []
        for record in page:
            for name in (
                "document_id",
                "title",
                "category",
                "visibility",
                "product_area",
                "owner",
                "updated_at",
                "body",
                "references",
                "origin",
            ):
                value = getattr(record, name)
                if hasattr(value, "value"):
                    value = value.value
                elif hasattr(value, "isoformat"):
                    value = value.isoformat()
                fields.append(
                    field(RecordType.DOCUMENT, record.document_id, name,
                          record.field_classes[name], value)
                )

        metadata = {
            **pagination,
            "record_type": RecordType.DOCUMENT.value,
            "record_ids": [record.document_id for record in page],
            "confidential_included": any(
                record.visibility is DocumentVisibility.CONFIDENTIAL for record in page
            ),
            "filters": args.model_dump(mode="json", exclude={"include_data_classes"}),
        }
        return fields, metadata

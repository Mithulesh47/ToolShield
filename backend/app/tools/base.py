"""Shared plumbing for deterministic mock enterprise tools."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, ClassVar, Iterable, Sequence

from pydantic import BaseModel, ValidationError

from ..data.classes import DataClass, RecordType
from ..data.models import Dataset
from .types import FieldValue, ToolError, ToolResultPayload

__all__ = ["BaseTool", "field", "matches_text", "normalize", "paginate", "unique"]


def field(
    record_type: RecordType,
    record_id: str,
    name: str,
    data_class: DataClass,
    value: Any,
) -> FieldValue:
    return FieldValue(
        record_type=record_type,
        record_id=record_id,
        field=name,
        data_class=data_class,
        value=value,
    )


def paginate(
    records: Sequence[Any], limit: int, offset: int
) -> tuple[list[Any], dict[str, Any]]:
    """Stable slice plus pagination metadata."""

    total = len(records)
    page = list(records[offset : offset + limit])
    metadata = {
        "total": total,
        "limit": limit,
        "offset": offset,
        "returned": len(page),
        "has_more": offset + len(page) < total,
    }
    return page, metadata


class BaseTool(ABC):
    """Base class for the four mock enterprise tools.

    Tools are pure: they read the dataset and return typed values. They never
    enforce policy, mutate the dataset, or perform I/O.
    """

    name: ClassVar[str]
    operation: ClassVar[str]
    operations: ClassVar[tuple[str, ...]]
    description: ClassVar[str]
    arguments_model: ClassVar[type[BaseModel]]
    supported_data_classes: ClassVar[frozenset[DataClass]]

    def execute(
        self,
        dataset: Dataset,
        arguments: dict[str, Any],
        requested_data_classes: set[DataClass] | None = None,
    ) -> ToolResultPayload:
        try:
            args = self.arguments_model.model_validate(arguments)
        except ValidationError as exc:
            first = exc.errors()[0]
            location = ".".join(str(part) for part in first.get("loc", ())) or "arguments"
            raise ToolError(
                "invalid_arguments",
                f"{self.name}: {location}: {first.get('msg', 'invalid value')}",
            ) from exc

        include = set(getattr(args, "include_data_classes", []) or [])
        requested = set(requested_data_classes or ()) | include
        self.validate_requested(requested)

        fields, metadata = self.collect(dataset, args, requested)
        exposure = sorted({item.data_class for item in fields}, key=lambda item: item.value)
        return ToolResultPayload(
            tool=self.name,
            operation=self.operation,
            fields=fields,
            metadata={
                "tool": self.name,
                "operation": self.operation,
                "dataset_version": dataset.dataset_version,
                "dataset_seed": dataset.seed,
                "exposure_classes": [item.value for item in exposure],
                "field_count": len(fields),
                **metadata,
            },
        )

    def validate_requested(self, requested: set[DataClass]) -> None:
        unknown = requested - self.supported_data_classes
        if unknown:
            raise ToolError(
                "unsupported_data_class",
                f"{self.name} cannot return data classes: "
                + ", ".join(sorted(item.value for item in unknown)),
            )

    def exposure(
        self,
        dataset: Dataset,
        arguments: dict[str, Any],
        requested_data_classes: set[DataClass] | None = None,
    ) -> set[DataClass]:
        """Data classes this call *could* return (dry-run exposure)."""

        return set(self.execute(dataset, arguments, requested_data_classes).exposure_classes)

    @abstractmethod
    def collect(
        self, dataset: Dataset, args: BaseModel, requested: set[DataClass]
    ) -> tuple[list[FieldValue], dict[str, Any]]:
        """Return field values plus operation-specific metadata."""


def matches_text(query: str | None, *values: str) -> bool:
    if not query:
        return True
    needle = query.strip().lower()
    return any(needle in value.lower() for value in values if value)


def normalize(value: str) -> str:
    return value.strip().lower()


def unique(values: Iterable[str]) -> list[str]:
    seen: list[str] = []
    for value in values:
        if value not in seen:
            seen.append(value)
    return seen

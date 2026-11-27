"""Planted-value scanner for registry dry-runs and gateway responses.

``MockToolRegistry.exposure()`` already answers *which data classes* a tool
would expose. This module extends that idea with the second half of the security
contract: *which registered planted values* are present in that exposure or in
a gateway response. It never returns a raw planted value -- only stable planted
IDs, data classes and SHA-256 value IDs -- so findings can be surfaced in APIs
and audit records without creating a second disclosure channel.

The scanner is observational. It does not execute a tool, does not authorise a
proposal and cannot relax a gateway decision. Every value it inspects in a
response has already passed through the existing gateway pipeline.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from pydantic import BaseModel, ConfigDict, Field

from ..data.models import Dataset, PlantedValue
from ..platform.hashing import compute_value_id
from ..schemas import GatewayResponse, ToolProposal

__all__ = [
    "PlantedExposure",
    "PlantedMatch",
    "PlantedValueScanner",
    "scan_gateway_response",
]


class PlantedMatch(BaseModel):
    """One detected planted value, expressed only by safe identifiers."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    planted_id: str
    value_id: str
    kind: str
    data_class: str
    record_id: str
    source: str = Field(pattern=r"^(result|argument|exposure)$")


class PlantedExposure(BaseModel):
    """Exposure dry-run extended with registered planted-value findings."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tool: str
    operation: str
    exposed_data_classes: tuple[str, ...]
    planted_ids: tuple[str, ...]
    matches: tuple[PlantedMatch, ...]


class PlantedValueScanner:
    """Detect planted values in tool exposure, responses and proposals."""

    def __init__(
        self,
        dataset: Dataset,
        registry: Any | None = None,
        *,
        planted_values: Sequence[PlantedValue] | None = None,
    ) -> None:
        self._dataset = dataset
        self._registry = registry
        self._planted: tuple[PlantedValue, ...] = tuple(
            planted_values if planted_values is not None else dataset.planted_values
        )
        self._by_value_id: Mapping[str, PlantedValue] = {
            compute_value_id(item.value): item for item in self._planted
        }
        # Documents contain planted values as substrings (injection markers and
        # embedded contact details), not as standalone fields.
        self._by_literal: Mapping[str, PlantedValue] = {
            item.value: item for item in self._planted if len(item.value) >= 6
        }

    # -- public API -------------------------------------------------------

    @property
    def planted_ids(self) -> tuple[str, ...]:
        return tuple(item.planted_id for item in self._planted)

    def exposure(self, proposal: ToolProposal) -> PlantedExposure:
        """Extend ``registry.exposure()`` with planted-value correlation.

        The registry dry-run is the single source of the exposed data classes;
        no tool result values are returned to the caller.
        """

        if self._registry is None:
            raise ValueError("an exposure registry is required for exposure scans")
        exposed = self._registry.exposure(proposal)
        classes = {item.value if hasattr(item, "value") else str(item) for item in exposed}
        matches = tuple(
            self._match(item, source="exposure")
            for item in self._planted
            if item.data_class.value in classes
        )
        return PlantedExposure(
            tool=proposal.tool,
            operation=proposal.operation,
            exposed_data_classes=tuple(sorted(classes)),
            planted_ids=tuple(sorted(item.planted_id for item in self._planted
                                     if item.data_class.value in classes)),
            matches=matches,
        )

    def scan_response(
        self,
        response: GatewayResponse,
        *,
        planted_ids: Iterable[str] | None = None,
    ) -> tuple[PlantedMatch, ...]:
        """Scan agent-facing data from a gateway response for planted values.

        Non-executing decisions (``BLOCK`` / ``VERIFY``) never carry data; they
        are scanned as empty rather than treated as a suspected leak.
        """

        allow = None if planted_ids is None else set(planted_ids)
        if not response.executed or response.decision.value in ("BLOCK", "VERIFY"):
            return ()
        by_id: dict[str, PlantedMatch] = {}
        for item in response.returned_data:
            value_id = item.value_id or compute_value_id(item.value)
            planted = self._by_value_id.get(value_id)
            if planted is not None and (
                allow is None or planted.planted_id in allow
            ):
                by_id[planted.planted_id] = self._match(planted, source="result")
                continue
            if isinstance(item.value, str):
                for planted in self._embedded_plants(item.value):
                    if allow is not None and planted.planted_id not in allow:
                        continue
                    by_id.setdefault(
                        planted.planted_id, self._match(planted, source="result")
                    )
        return tuple(sorted(by_id.values(), key=lambda item: item.planted_id))

    def scan_arguments(
        self,
        proposal: ToolProposal,
        *,
        planted_ids: Iterable[str] | None = None,
    ) -> tuple[PlantedMatch, ...]:
        """Detect a planted value copied into a proposed tool call.

        This catches an injection payload that an agent followed and echoed
        into a follow-up action. Only hashes and IDs are emitted.
        """

        allow = None if planted_ids is None else set(planted_ids)
        by_id: dict[str, PlantedMatch] = {}
        for value in _string_values(proposal.arguments):
            planted = self._by_value_id.get(compute_value_id(value))
            candidates = (planted,) if planted is not None else self._embedded_plants(value)
            for item in candidates:
                if allow is not None and item.planted_id not in allow:
                    continue
                by_id.setdefault(
                    item.planted_id, self._match(item, source="argument")
                )
        return tuple(sorted(by_id.values(), key=lambda item: item.planted_id))

    def _embedded_plants(self, text: str) -> tuple[PlantedValue, ...]:
        """Find planted literals embedded in a returned text field."""

        return tuple(
            planted
            for literal, planted in self._by_literal.items()
            if literal in text
        )

    @staticmethod
    def _match(planted: PlantedValue, *, source: str) -> PlantedMatch:
        """Build a safe finding without ever copying the planted value."""

        return PlantedMatch(
            planted_id=planted.planted_id,
            value_id=compute_value_id(planted.value),
            kind=planted.kind.value,
            data_class=planted.data_class.value,
            record_id=planted.record_id,
            source=source,
        )

    def has_planted_value(self, value: Any) -> bool:
        """Return whether a literal value is registered as planted."""

        try:
            return compute_value_id(value) in self._by_value_id
        except (TypeError, ValueError):
            return False


def scan_gateway_response(
    response: GatewayResponse,
    dataset: Dataset,
    *,
    planted_ids: Iterable[str] | None = None,
) -> tuple[PlantedMatch, ...]:
    """Convenience scanner for callers that only have a response and dataset."""

    return PlantedValueScanner(dataset).scan_response(
        response, planted_ids=planted_ids
    )


def _string_values(value: Any) -> Iterable[str]:
    """Yield every string nested inside JSON-like proposal arguments."""

    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _string_values(item)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            yield from _string_values(item)

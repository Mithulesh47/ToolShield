"""Gateway decision response schema."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .enums import GatewayDecision
from .tool import DataItem

__all__ = ["GatewayResponse"]


class GatewayResponse(BaseModel):
    """Structured answer for one proposed tool call.

    ``returned_data`` only ever holds data that was actually returned by an
    executed tool call, so a blocked call always carries an empty list.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    decision: GatewayDecision
    reason: str = Field(min_length=1)
    returned_data: list[DataItem] = Field(default_factory=list)
    denied_data_classes: list[str] = Field(default_factory=list)
    approval_required: bool = Field(strict=True)
    executed: bool = Field(strict=True)

    @model_validator(mode="after")
    def _blocked_calls_never_execute(self) -> "GatewayResponse":
        if self.decision is GatewayDecision.BLOCK and self.executed:
            raise ValueError("a BLOCK decision cannot have executed=True")
        return self

"""Task contract schema: what a task is allowed to do."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

__all__ = ["TaskContract"]


class TaskContract(BaseModel):
    """Declarative limits the task-contract policy enforces for one task."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    task_id: str = Field(min_length=1)
    goal: str = Field(min_length=1)
    allowed_tools: list[str] = Field(default_factory=list)
    allowed_operations: list[str] = Field(default_factory=list)
    allowed_data_classes: list[str] = Field(default_factory=list)
    forbidden_data_classes: list[str] = Field(default_factory=list)
    success_criteria: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _data_classes_must_not_overlap(self) -> "TaskContract":
        overlap = set(self.allowed_data_classes) & set(self.forbidden_data_classes)
        if overlap:
            raise ValueError(
                "data classes cannot be both allowed and forbidden: "
                f"{sorted(overlap)}"
            )
        return self

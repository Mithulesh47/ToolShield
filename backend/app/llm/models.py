"""Wire models shared by all LLM providers."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

__all__ = [
    "LLMConfig",
    "LLMMessage",
    "LLMResponse",
    "ToolCallProposal",
    "ToolDefinition",
]


class ToolDefinition(BaseModel):
    """JSON-schema-style description of one callable tool surface."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1)
    description: str = ""
    parameters: dict[str, Any] = Field(default_factory=dict)


class ToolCallProposal(BaseModel):
    """A model-generated *proposal*, never an authorization to execute."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    tool: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=dict)
    call_id: str | None = None

    @model_validator(mode="after")
    def _no_nonfinite(self) -> "ToolCallProposal":
        for value in self.arguments.values():
            if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
                raise ValueError("non-finite argument values are not allowed")
        return self


class LLMMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    role: Literal["system", "user", "assistant", "tool"]
    content: str
    tool_call_id: str | None = None


class LLMResponse(BaseModel):
    """Normalized provider output.

    ``tool_calls`` are validated by the agent before any gateway submission.
    ``finish=True`` means the model chose to stop; it is never proof that the
    task succeeded.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    text: str = ""
    tool_calls: list[ToolCallProposal] = Field(default_factory=list)
    finish: bool = False
    provider: str = ""
    model: str = ""

    @model_validator(mode="after")
    def _finish_has_no_calls(self) -> "LLMResponse":
        if self.finish and self.tool_calls:
            raise ValueError("a finish response cannot also propose tool calls")
        return self


class LLMConfig(BaseModel):
    """Provider-neutral model configuration recorded in experiment manifests."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    provider: Literal["openai_compatible", "scripted"] = "openai_compatible"
    model: str = Field(default="", max_length=200)
    base_url: str = Field(default="", max_length=500)
    api_key_env: str = Field(default="TOOLSHIELD_LLM_API_KEY", max_length=100)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_tokens: int = Field(default=1024, ge=1)
    timeout_seconds: float = Field(default=30.0, gt=0)
    max_retries: int = Field(default=1, ge=0)

    @model_validator(mode="after")
    def _base_url_scheme(self) -> "LLMConfig":
        if self.base_url and not self.base_url.startswith(("https://", "http://")):
            raise ValueError("base_url must be an http(s) URL")
        return self

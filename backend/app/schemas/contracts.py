"""Validate agent payloads and the shared request/response envelope (specification sections 5 and 7)."""

import json
import re
from datetime import datetime
from enum import StrEnum
from functools import cache
from importlib import import_module
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import ValidationError as JsonSchemaError
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from pydantic.alias_generators import to_camel

AgentCode = Annotated[str, Field(pattern=r"^AG-0(0[1-9]|1[0-5])$")]
_SCHEMAS = Path(__file__).parent / "json"


class ContractError(ValueError):
    """The payload breaks a contract. `details` lists field paths and reasons, never the values."""

    def __init__(self, code: str, details: list[dict[str, str]]):
        super().__init__(f"{code}: {details}")
        self.code = code
        self.details = details


class ApiModel(BaseModel):
    """camelCase outside, snake_case inside, unknown fields refused."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


class RunMode(StrEnum):
    FIXTURE = "FIXTURE"
    LIVE = "LIVE"


class AgentMode(StrEnum):
    NATIVE = "NATIVE"
    BMAD = "BMAD"


class AgentStatus(StrEnum):
    COMPLETED = "COMPLETED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    CANCELLED = "CANCELLED"


class Constraints(ApiModel):
    deadline_at: datetime
    max_results: int = Field(ge=0)
    max_tool_calls: int = Field(ge=0)
    max_tokens: int = Field(ge=0)
    max_cost_usd: float = Field(ge=0)
    allowed_tools: list[str]

    @model_validator(mode="after")
    def _tools_unique(self) -> "Constraints":
        if len(set(self.allowed_tools)) != len(self.allowed_tools):
            raise ValueError("allowedTools must be unique")
        return self


class RequestMetadata(ApiModel):
    requested_by: UUID
    timestamp: datetime
    schema_version: str
    prompt_version: str
    model_id: str
    mode: RunMode
    agent_mode: AgentMode = AgentMode.NATIVE  # added to the specification's envelope, see ADR-0002


class AgentRequest(ApiModel):
    request_id: UUID
    execution_id: UUID
    task_id: UUID
    organisation_id: UUID
    campaign_id: UUID | None
    agent_id: AgentCode
    input: dict[str, Any]
    constraints: Constraints
    metadata: RequestMetadata


class AgentError(ApiModel):
    code: str
    message: str
    retryable: bool


class Metrics(ApiModel):
    execution_time_ms: int = Field(ge=0)
    input_tokens: int | None = Field(ge=0)
    output_tokens: int | None = Field(ge=0)
    tool_calls: int = Field(ge=0)
    estimated_cost_usd: float | None = Field(ge=0)


class AgentResponse(ApiModel):
    request_id: UUID
    execution_id: UUID
    task_id: UUID
    agent_id: AgentCode
    status: AgentStatus
    output: dict[str, Any] | None
    evidence_ids: list[UUID]
    confidence: float | None = Field(ge=0, le=1)
    warnings: list[str]
    errors: list[AgentError]
    metrics: Metrics
    next_actions: list[str]

    @model_validator(mode="after")
    def _status_matches_content(self) -> "AgentResponse":
        if self.status in (AgentStatus.COMPLETED, AgentStatus.PARTIAL):
            if self.output is None:
                raise ValueError(f"{self.status} needs an output")
            if self.status is AgentStatus.PARTIAL and not self.warnings:
                raise ValueError("PARTIAL needs at least one warning")
        elif self.output is not None or not self.errors:
            raise ValueError(f"{self.status} needs a null output and an error")
        return self


_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


@cache
def _validator(agent: str, side: Literal["input", "output"]) -> Draft202012Validator:
    schema = json.loads((_SCHEMAS / f"{agent}.v1.json").read_text(encoding="utf-8"))
    return Draft202012Validator(schema["properties"][side], format_checker=FormatChecker())


@cache
def _model(agent: str, side: str) -> type[BaseModel]:
    module = import_module(f"app.schemas.generated.{agent.lower().replace('-', '')}")
    return getattr(module, side.capitalize())


def _reason(error: JsonSchemaError) -> str:
    """Names the wanted format, so an agent that wrote a date without a time knows what to correct. The example is
    the agent's own date: a small model copies whatever date it is shown."""
    formats = {str(i.validator_value) for i in (error, *(error.context or ())) if i.validator == "format"}
    wanted = f": not a valid {' or '.join(sorted(formats))}" if formats else ""
    if "date-time" in formats and isinstance(error.instance, str) and _DAY.fullmatch(error.instance):
        wanted += f", write {error.instance}T00:00:00Z"
    if error.validator == "required":
        wanted = ": " + error.message  # names only the missing field
    return f"fails {error.validator}{wanted}"


def _validate(agent: str, side: Literal["input", "output"], payload: Any, code: str) -> BaseModel:
    errors = sorted(_validator(agent, side).iter_errors(payload), key=lambda e: e.json_path)
    if errors:
        raise ContractError(code, [{"field": e.json_path, "reason": _reason(e)} for e in errors])
    try:
        model = _model(agent, side).model_validate(payload)
    except ValidationError as exc:
        raise ContractError(code, pydantic_details(exc)) from exc
    problems = _cross_field_problems(agent, side, payload)
    if problems:
        raise ContractError(code, problems)
    return model


def validate_input(agent: str, payload: Any) -> BaseModel:
    return _validate(agent, "input", payload, "VALIDATION_ERROR")


def validate_output(agent: str, payload: Any) -> BaseModel:
    return _validate(agent, "output", payload, "INVALID_OUTPUT")


def pydantic_details(exc: ValidationError) -> list[dict[str, str]]:
    return [{"field": ".".join(map(str, e["loc"])), "reason": e["msg"]} for e in exc.errors()]


def _cross_field_problems(agent: str, side: str, payload: dict[str, Any]) -> list[dict[str, str]]:
    """Rules the specification states in words because JSON Schema cannot express them."""
    problems = []
    profile = payload.get("profile")
    if agent in ("AG-003", "AG-004") and profile:
        low, high = profile["minEmployees"], profile["maxEmployees"]
        if low is not None and high is not None and low > high:
            problems.append({"field": "$.profile.minEmployees", "reason": "greater than maxEmployees"})
    if agent == "AG-009":
        names = [f["factor"] for f in payload["factors"]]
        if len(names) != 6 or len(set(names)) != 6:
            problems.append({"field": "$.factors", "reason": "each of the six factors must appear once"})
    return problems


def output_schema(agent: str) -> dict[str, Any]:
    schema = json.loads((_SCHEMAS / f"{agent}.v1.json").read_text(encoding="utf-8"))
    return schema["properties"]["output"]

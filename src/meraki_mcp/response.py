from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


Severity = Literal["info", "warning", "critical"]


class Flag(BaseModel):
    code: str
    severity: Severity = "warning"
    status: str | None = None
    category: str | None = None
    summary: str | None = None
    entity_type: str | None = None
    entity_id: str | None = None
    value: str | int | float | bool | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)


class Insight(BaseModel):
    code: str
    summary: str | None = None
    confidence: float | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)


class ToolResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: dict[str, Any] = Field(default_factory=dict)
    metrics: dict[str, Any] = Field(default_factory=dict)
    top_entities: list[dict[str, Any]] = Field(default_factory=list)
    flags: list[Flag] = Field(default_factory=list)
    insights: list[Insight] = Field(default_factory=list)
    usage: dict[str, int] = Field(default_factory=dict)


def build_response(
    *,
    scope: dict[str, Any] | None = None,
    metrics: dict[str, Any] | None = None,
    top_entities: list[dict[str, Any]] | None = None,
    flags: list[Flag] | None = None,
    insights: list[Insight] | None = None,
    limit: int | None = None,
) -> ToolResponse:
    entities = list(top_entities or [])
    if limit is not None:
        entities = entities[:limit]

    return ToolResponse(
        scope=scope or {},
        metrics=metrics or {},
        top_entities=entities,
        flags=flags or [],
        insights=insights or [],
    )

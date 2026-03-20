from __future__ import annotations

import json
from math import ceil
from typing import Any

from meraki_mcp.response import ToolResponse

CHARS_PER_TOKEN = 4


def estimate_tokens(value: Any) -> int:
    serialized = _serialize(value)
    if not serialized:
        return 0
    return max(1, ceil(len(serialized) / CHARS_PER_TOKEN))


def attach_usage(
    payload: ToolResponse,
    *,
    raw_payload: Any,
) -> ToolResponse:
    data = payload.model_dump(mode="python")
    data["usage"] = {
        "structured_tokens": estimate_tokens(_payload_without_usage(data)),
        "raw_api_tokens": estimate_tokens(raw_payload),
    }
    return ToolResponse.model_validate(data)


def attach_usage_to_payload(
    payload: dict[str, Any],
    *,
    raw_payload: Any,
) -> dict[str, Any]:
    enriched = dict(payload)
    enriched["usage"] = {
        "structured_tokens": estimate_tokens(_payload_without_usage(enriched)),
        "raw_api_tokens": estimate_tokens(raw_payload),
    }
    return enriched


def _payload_without_usage(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in payload.items()
        if key != "usage"
    }


def _serialize(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(
        value,
        separators=(",", ":"),
        sort_keys=True,
        default=str,
    )

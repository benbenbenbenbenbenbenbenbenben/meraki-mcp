from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache

from mcp.server.fastmcp import Context
from mcp.server.session import ServerSession

from meraki_mcp.config import AppConfig
from meraki_mcp.meraki_client import MerakiDashboardClient, OrganizationSelection
from meraki_mcp.response import ToolResponse, build_response
from meraki_mcp.sanitization import Sanitizer


@dataclass(slots=True)
class AppContext:
    config: AppConfig
    dashboard: MerakiDashboardClient
    sanitizer: Sanitizer


@lru_cache(maxsize=1)
def build_app_context() -> AppContext:
    config = AppConfig.from_env()
    return AppContext(
        config=config,
        dashboard=MerakiDashboardClient(config),
        sanitizer=Sanitizer(config),
    )


def get_app_context(ctx: Context[ServerSession, AppContext]) -> AppContext:
    lifespan_context = ctx.request_context.lifespan_context
    if isinstance(lifespan_context, AppContext):
        return lifespan_context
    if isinstance(lifespan_context, dict):
        app_context = lifespan_context.get("app_context")
        if isinstance(app_context, AppContext):
            return app_context
    return build_app_context()


def normalize_limit(limit: int | None, *, default: int, maximum: int) -> int:
    if limit is None:
        return default
    if limit < 1:
        raise ValueError("limit must be greater than 0.")
    return min(limit, maximum)


def normalize_timespan(timespan: int | None, *, default: int, maximum: int) -> int:
    if timespan is None:
        return default
    if timespan < 60:
        raise ValueError("timespan must be at least 60 seconds.")
    return min(timespan, maximum)


def count_by(values: Iterable[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return counts


def resolve_organization_or_prompt(
    config: AppConfig,
    dashboard: MerakiDashboardClient,
    organization_id: str | None,
) -> OrganizationSelection | ToolResponse:
    try:
        return dashboard.resolve_organization(organization_id)
    except ValueError as exc:
        if "organization_id is required" not in str(exc):
            raise
        return build_organization_selection_response(config, dashboard.get_organizations())


def build_organization_selection_response(
    config: AppConfig,
    organizations: list[dict],
) -> ToolResponse:
    top_entities = [
        {
            "organization_id": organization.get("id"),
            "organization_name": organization.get("name"),
        }
        for organization in sorted(organizations, key=lambda item: item.get("name", ""))
    ]
    return build_response(
        scope={
            "mode": config.mode.value,
        },
        metrics={
            "total_organizations": len(top_entities),
        },
        top_entities=top_entities,
        flags=[],
        insights=[],
    )

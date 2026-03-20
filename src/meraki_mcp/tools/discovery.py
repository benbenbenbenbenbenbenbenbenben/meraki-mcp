from __future__ import annotations

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.session import ServerSession

from meraki_mcp.meraki_client import OrganizationSelection
from meraki_mcp.response import Flag, Insight, ToolResponse, build_response
from meraki_mcp.token_usage import attach_usage
from meraki_mcp.tool_support import (
    AppContext,
    get_app_context,
    normalize_limit,
    resolve_organization_or_prompt,
)


def register_discovery_tools(mcp: FastMCP) -> None:
    @mcp.tool()
    def list_organizations(
        ctx: Context[ServerSession, AppContext],
    ) -> ToolResponse:
        """List organizations accessible with the current Meraki API key."""
        app_context = get_app_context(ctx)
        organizations = app_context.dashboard.get_organizations()
        payload = build_response(
            scope={
                "mode": app_context.config.mode.value,
            },
            metrics={
                "total_organizations": len(organizations),
            },
            top_entities=[
                {
                    "organization_id": organization.get("id"),
                    "organization_name": organization.get("name"),
                }
                for organization in sorted(organizations, key=lambda item: item.get("name", ""))
            ],
        )
        payload = attach_usage(payload, raw_payload={"organizations": organizations})
        return app_context.sanitizer.sanitize_tool_response(payload)

    @mcp.tool()
    def list_networks(
        ctx: Context[ServerSession, AppContext],
        organization_id: str | None = None,
        limit: int | None = None,
    ) -> ToolResponse:
        """List accessible Meraki networks with compact metadata."""
        app_context = get_app_context(ctx)
        resolved_limit = normalize_limit(
            limit,
            default=app_context.config.default_top_n,
            maximum=app_context.config.tool_entity_limit,
        )
        organization = resolve_organization_or_prompt(
            app_context.config,
            app_context.dashboard,
            organization_id,
        )
        if not isinstance(organization, OrganizationSelection):
            return app_context.sanitizer.sanitize_tool_response(organization)
        networks = app_context.dashboard.get_organization_networks(organization.organization_id)

        normalized_networks = sorted(networks, key=lambda network: network.get("name", ""))
        top_entities = [
            {
                "network_id": network.get("id"),
                "network_name": network.get("name"),
                "product_types": network.get("productTypes", []),
                "timezone": network.get("timeZone"),
                "tags": network.get("tags", []),
            }
            for network in normalized_networks
        ]

        payload = build_response(
            scope={
                "mode": app_context.config.mode.value,
                "organization_id": organization.organization_id,
                "organization_name": organization.organization_name,
            },
            metrics={
                "total_networks": len(normalized_networks),
                "returned_networks": min(len(normalized_networks), resolved_limit),
                "wireless_networks": sum(
                    1 for network in normalized_networks if "wireless" in network.get("productTypes", [])
                ),
            },
            top_entities=top_entities,
            flags=[
                Flag(code="results_truncated", severity="info", value=len(normalized_networks))
            ]
            if len(normalized_networks) > resolved_limit
            else [],
            insights=[
                Insight(
                    code="wireless_networks_present",
                    confidence=1.0,
                    evidence={
                        "wireless_network_count": sum(
                            1
                            for network in normalized_networks
                            if "wireless" in network.get("productTypes", [])
                        )
                    },
                )
            ],
            limit=resolved_limit,
        )
        payload = attach_usage(payload, raw_payload={"networks": normalized_networks})
        return app_context.sanitizer.sanitize_tool_response(payload)

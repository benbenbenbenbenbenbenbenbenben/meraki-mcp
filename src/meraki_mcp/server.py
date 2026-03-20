from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.session import ServerSession
from mcp.server.transport_security import TransportSecuritySettings

from meraki_mcp.config import AppConfig
from meraki_mcp.meraki_client import OrganizationSelection
from meraki_mcp.response import ToolResponse
from meraki_mcp.tool_support import (
    AppContext,
    build_app_context,
    get_app_context,
    normalize_limit,
    resolve_organization_or_prompt,
)
from meraki_mcp.tools.audit import register_audit_tools
from meraki_mcp.tools.discovery import register_discovery_tools
from meraki_mcp.tools.health import build_device_health_response, build_network_health_response
from meraki_mcp.tools.internet import register_internet_tools
from meraki_mcp.tools.wifi import register_wifi_tools


@asynccontextmanager
async def app_lifespan(server: FastMCP) -> AsyncIterator[dict[str, AppContext]]:
    del server
    yield {"app_context": build_app_context()}


def _transport_security_for_config(config: AppConfig) -> TransportSecuritySettings | None:
    if config.http_host in {"127.0.0.1", "localhost", "::1"}:
        return None

    return TransportSecuritySettings(enable_dns_rebinding_protection=False)


def create_server() -> FastMCP:
    config = AppConfig.from_env()
    mcp = FastMCP(
        name="Context-Optimized Meraki MCP",
        instructions=(
            "Use these tools for compact, structured Meraki troubleshooting data. "
            "Outputs are compressed and sanitized in demo mode."
        ),
        host=config.http_host,
        port=config.http_port,
        json_response=True,
        stateless_http=True,
        lifespan=app_lifespan,
        transport_security=_transport_security_for_config(config),
    )

    register_discovery_tools(mcp)
    register_wifi_tools(mcp)
    register_audit_tools(mcp)
    register_internet_tools(mcp)

    @mcp.tool()
    def summarize_device_health(
        ctx: Context[ServerSession, AppContext],
        organization_id: str | None = None,
        limit: int | None = None,
    ) -> ToolResponse:
        """Summarize device status health for an organization."""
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
        devices = app_context.dashboard.get_organization_devices(organization.organization_id)
        device_availabilities = app_context.dashboard.get_organization_devices_availabilities(
            organization.organization_id
        )
        payload = build_device_health_response(
            mode=app_context.config.mode.value,
            organization_id=organization.organization_id,
            organization_name=organization.organization_name,
            devices=devices,
            device_availabilities=device_availabilities,
            limit=resolved_limit,
        )
        return app_context.sanitizer.sanitize_tool_response(payload)

    @mcp.tool()
    def summarize_network_health(
        ctx: Context[ServerSession, AppContext],
        organization_id: str | None = None,
        limit: int | None = None,
    ) -> ToolResponse:
        """Summarize network health using aggregated device statuses."""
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
        device_availabilities = app_context.dashboard.get_organization_devices_availabilities(
            organization.organization_id
        )
        payload = build_network_health_response(
            mode=app_context.config.mode.value,
            organization_id=organization.organization_id,
            organization_name=organization.organization_name,
            networks=networks,
            device_availabilities=device_availabilities,
            limit=resolved_limit,
        )
        return app_context.sanitizer.sanitize_tool_response(payload)

    return mcp


mcp = create_server()

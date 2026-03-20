from __future__ import annotations

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.session import ServerSession

from meraki_mcp.response import Flag, Insight, ToolResponse, build_response
from meraki_mcp.rules import STATUS_RANK, AuditFinding, evaluate_wireless_baseline
from meraki_mcp.token_usage import attach_usage
from meraki_mcp.tool_support import AppContext, get_app_context, normalize_limit, normalize_timespan


def _finding_to_entity(finding: AuditFinding) -> dict:
    return {
        "code": finding.code,
        "category": finding.category,
        "status": finding.status,
        "severity": finding.severity,
        "summary": finding.summary,
        "entity_type": finding.entity_type,
        "entity_id": finding.entity_id,
        "observed": finding.observed,
        "expected": finding.expected,
        "evidence": finding.evidence,
    }


def build_wireless_baseline_audit_response(
    *,
    mode: str,
    dashboard,
    network_id: str,
    organization_id: str | None = None,
    client_timespan: int = 3600,
    utilization_timespan: int = 86400,
    limit: int = 20,
) -> ToolResponse:
    network = dashboard.resolve_network(network_id, organization_id)
    ssids = dashboard.get_network_wireless_ssids(network.network_id)
    rf_profiles = dashboard.get_network_wireless_rf_profiles(network.network_id)
    wireless_settings = dashboard.get_network_wireless_settings(network.network_id)
    clients = dashboard.get_network_clients(
        network.network_id,
        timespan=client_timespan,
    )
    wireless_devices = dashboard.get_organization_devices(
        network.organization_id,
        network_ids=[network.network_id],
        product_types=["wireless"],
    )
    channel_utilization = dashboard.get_network_network_health_channel_utilization(
        network.network_id,
        timespan=utilization_timespan,
    )

    findings = evaluate_wireless_baseline(
        ssids=ssids,
        rf_profiles=rf_profiles,
        wireless_settings=wireless_settings,
        clients=clients,
        wireless_devices=wireless_devices,
        channel_utilization=channel_utilization,
    )
    top_findings = sorted(
        findings,
        key=lambda finding: (STATUS_RANK[finding.status], finding.code),
        reverse=True,
    )
    non_pass_findings = [finding for finding in findings if finding.status != "pass"]
    manual_review_findings = [finding for finding in findings if finding.status == "manual_review"]

    payload = build_response(
        scope={
            "mode": mode,
            "organization_id": network.organization_id,
            "organization_name": network.organization_name,
            "network_id": network.network_id,
            "network_name": network.network_name,
        },
        metrics={
            "checks_total": len(findings),
            "checks_passed": len([finding for finding in findings if finding.status == "pass"]),
            "checks_failed": len([finding for finding in findings if finding.status == "fail"]),
            "checks_warning": len([finding for finding in findings if finding.status == "warning"]),
            "checks_manual_review": len(manual_review_findings),
            "wireless_ap_count": len(wireless_devices),
            "enabled_ssid_count": len([ssid for ssid in ssids if ssid.get("enabled")]),
        },
        top_entities=[_finding_to_entity(finding) for finding in top_findings],
        flags=[
            Flag(
                code="wireless_baseline_audit_has_findings",
                severity="warning" if non_pass_findings else "info",
                summary="Wireless baseline audit produced actionable findings."
                if non_pass_findings
                else "Wireless baseline audit did not produce actionable findings.",
                value=len(non_pass_findings),
            ),
            Flag(
                code="manual_review_items_present",
                severity="info",
                summary="Some baseline checks remain manual-review-only.",
                value=len(manual_review_findings),
            ),
        ],
        insights=[
            Insight(
                code="audit_focus",
                summary="Primary audit focus areas with non-pass findings.",
                confidence=1.0 if non_pass_findings else None,
                evidence={
                    "categories": sorted({finding.category for finding in non_pass_findings}),
                },
            )
        ]
        if non_pass_findings
        else [],
        limit=limit,
    )
    return attach_usage(
        payload,
        raw_payload={
            "ssids": ssids,
            "rf_profiles": rf_profiles,
            "wireless_settings": wireless_settings,
            "clients": clients,
            "wireless_devices": wireless_devices,
            "channel_utilization": channel_utilization,
        },
    )


def register_audit_tools(mcp: FastMCP) -> None:
    @mcp.tool()
    def audit_wireless_baseline(
        ctx: Context[ServerSession, AppContext],
        network_id: str,
        organization_id: str | None = None,
        client_timespan: int | None = None,
        utilization_timespan: int | None = None,
        limit: int | None = None,
    ) -> ToolResponse:
        """Audit a wireless network against the initial MR baseline rule catalog."""
        app_context = get_app_context(ctx)
        resolved_client_timespan = normalize_timespan(client_timespan, default=3600, maximum=604800)
        resolved_utilization_timespan = normalize_timespan(utilization_timespan, default=86400, maximum=604800)
        resolved_limit = normalize_limit(
            limit,
            default=max(app_context.config.default_top_n, 20),
            maximum=max(app_context.config.tool_entity_limit, 25),
        )
        payload = build_wireless_baseline_audit_response(
            mode=app_context.config.mode.value,
            dashboard=app_context.dashboard,
            network_id=network_id,
            organization_id=organization_id,
            client_timespan=resolved_client_timespan,
            utilization_timespan=resolved_utilization_timespan,
            limit=resolved_limit,
        )
        return app_context.sanitizer.sanitize_tool_response(payload)

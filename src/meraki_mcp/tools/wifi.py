from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.session import ServerSession

from meraki_mcp.normalization import (
    aggregate_connection_stats,
    collapse_channel_utilization,
    failure_ratio,
    failure_total,
    normalize_connection_stats,
    rank_records,
    summarize_client_latency_history,
    summarize_latency_breakdown,
    summarize_latency_history,
)
from meraki_mcp.response import Flag, Insight, ToolResponse, build_response
from meraki_mcp.sanitization import build_stable_handle
from meraki_mcp.token_usage import attach_usage
from meraki_mcp.tool_support import AppContext, get_app_context, normalize_limit, normalize_timespan


def _client_identifier_candidates(client: dict[str, Any]) -> list[str]:
    candidates = []
    for key in ("mac", "id", "ip"):
        value = client.get(key)
        if value and value not in candidates:
            candidates.append(value)
    return candidates


def _primary_client_identifier(client: dict[str, Any]) -> str | None:
    candidates = _client_identifier_candidates(client)
    return candidates[0] if candidates else None


def _resolve_client_id(
    client_ref: str,
    recent_clients: list[dict[str, Any]],
) -> tuple[str, dict[str, Any] | None]:
    for client in recent_clients:
        for candidate in _client_identifier_candidates(client):
            if candidate == client_ref:
                return candidate, client
            if build_stable_handle("client", candidate) == client_ref:
                return candidate, client
    return client_ref, None


def _event_counts(events: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for event in events:
        event_type = str(event.get("type") or "unknown")
        counts[event_type] = counts.get(event_type, 0) + 1
    return counts


def _build_ap_issue_records(
    *,
    devices: list[dict[str, Any]],
    availabilities: list[dict[str, Any]],
    connection_stats: list[dict[str, Any]],
    latency_stats: list[dict[str, Any]],
    channel_utilization: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    device_by_serial = {device.get("serial"): device for device in devices}
    availability_by_serial = {availability.get("serial"): availability for availability in availabilities}
    connection_by_serial = {
        item.get("serial"): normalize_connection_stats(item.get("connectionStats"))
        for item in connection_stats
        if item.get("serial")
    }
    latency_by_serial = {
        item.get("serial"): summarize_latency_breakdown(item.get("latencyStats") or {})
        for item in latency_stats
        if item.get("serial")
    }
    utilization_by_serial = {
        item.get("serial"): item for item in collapse_channel_utilization(channel_utilization) if item.get("serial")
    }

    serials = {
        *device_by_serial.keys(),
        *availability_by_serial.keys(),
        *connection_by_serial.keys(),
        *latency_by_serial.keys(),
        *utilization_by_serial.keys(),
    }

    records = []
    for serial in serials:
        device = device_by_serial.get(serial, {})
        availability = availability_by_serial.get(serial, {})
        connection = connection_by_serial.get(serial, normalize_connection_stats(None))
        latency = latency_by_serial.get(serial, {})
        utilization = utilization_by_serial.get(serial, {})

        avg_latency = max(
            (summary.get("avg_ms") or 0) for summary in latency.values()
        ) if latency else 0
        p90_latency = max(
            (summary.get("p90_ms") or 0) for summary in latency.values()
        ) if latency else 0

        worst_total = 0.0
        worst_non_wifi = 0.0
        worst_wifi = 0.0
        for radio_summary in utilization.get("radios", {}).values():
            worst_total = max(worst_total, float(radio_summary.get("avg_total") or 0))
            worst_non_wifi = max(worst_non_wifi, float(radio_summary.get("avg_non_80211") or 0))
            worst_wifi = max(worst_wifi, float(radio_summary.get("avg_80211") or 0))

        status = availability.get("status", "unknown")
        status_penalty = {
            "offline": 80,
            "alerting": 45,
            "dormant": 10,
            "online": 0,
            "unknown": 5,
        }.get(status, 5)

        issue_score = (
            status_penalty
            + min(40, failure_ratio(connection) * 100)
            + max(0, avg_latency - 40) / 3
            + max(0, worst_total - 30)
            + max(0, worst_non_wifi - 15)
        )

        reasons = []
        if status in {"offline", "alerting"}:
            reasons.append(f"availability:{status}")
        if failure_ratio(connection) >= 0.1:
            reasons.append("failed_connections")
        if avg_latency >= 75:
            reasons.append("high_latency")
        if worst_total >= 30:
            reasons.append("high_channel_utilization")
        if worst_non_wifi >= 15 and worst_non_wifi > worst_wifi:
            reasons.append("high_non_wifi_interference")
        elif worst_wifi >= 15:
            reasons.append("high_wifi_contention")

        records.append(
            {
                "device_handle": build_stable_handle("device", serial),
                "serial": serial,
                "device_name": device.get("name") or availability.get("name"),
                "model": device.get("model"),
                "status": status,
                "connection_successes": connection["success"],
                "connection_failures": failure_total(connection),
                "connection_failure_ratio": failure_ratio(connection),
                "avg_latency_ms": round(avg_latency, 1) if avg_latency else None,
                "p90_latency_ms": round(p90_latency, 1) if p90_latency else None,
                "worst_avg_channel_utilization": round(worst_total, 1) if worst_total else None,
                "worst_avg_non_80211_utilization": round(worst_non_wifi, 1) if worst_non_wifi else None,
                "issue_score": round(issue_score, 1),
                "issue_reasons": reasons,
            }
        )

    return records


def build_wifi_connection_quality_response(
    *,
    mode: str,
    dashboard,
    network_id: str,
    organization_id: str | None = None,
    timespan: int = 86400,
    limit: int = 5,
) -> ToolResponse:
    network = dashboard.resolve_network(network_id, organization_id)
    network_connection_stats = dashboard.get_network_wireless_connection_stats(
        network.network_id,
        timespan=timespan,
    )
    latency_history = dashboard.get_network_wireless_latency_history(
        network.network_id,
        timespan=timespan,
    )
    devices = dashboard.get_organization_devices(
        network.organization_id,
        network_ids=[network.network_id],
        product_types=["wireless"],
    )
    availabilities = dashboard.get_organization_devices_availabilities(
        network.organization_id,
        network_ids=[network.network_id],
        product_types=["wireless"],
    )
    device_connection_stats = dashboard.get_network_wireless_devices_connection_stats(
        network.network_id,
        timespan=timespan,
    )
    device_latency_stats = dashboard.get_network_wireless_devices_latency_stats(
        network.network_id,
        timespan=timespan,
    )
    channel_utilization = dashboard.get_network_network_health_channel_utilization(
        network.network_id,
        timespan=timespan,
    )
    ranked_aps = _build_ap_issue_records(
        devices=devices,
        availabilities=availabilities,
        connection_stats=device_connection_stats,
        latency_stats=device_latency_stats,
        channel_utilization=channel_utilization,
    )
    latency_summary = summarize_latency_history(latency_history)
    aggregate_stats = aggregate_connection_stats([{"connectionStats": network_connection_stats}])

    flags = []
    if aggregate_stats["failure_ratio"] >= 0.1:
        flags.append(
            Flag(
                code="high_connection_failure_ratio",
                severity="warning",
                summary="Network connection failure ratio is elevated.",
                value=aggregate_stats["failure_ratio"],
            )
        )
    if (latency_summary.get("avg_ms") or 0) >= 75:
        flags.append(
            Flag(
                code="high_network_latency",
                severity="warning",
                summary="Average network WiFi latency is elevated.",
                value=latency_summary.get("avg_ms"),
            )
        )

    dominant_failure_stage = max(
        ("assoc", "auth", "dhcp", "dns"),
        key=lambda key: int(aggregate_stats.get(key, 0)),
    )
    degraded_count = sum(
        1
        for ap in ranked_aps
        if ap.get("status") in {"offline", "alerting"} or (ap.get("issue_score") or 0) >= 25
    )

    payload = build_response(
        scope={
            "mode": mode,
            "organization_id": network.organization_id,
            "organization_name": network.organization_name,
            "network_id": network.network_id,
            "network_name": network.network_name,
            "timespan_seconds": timespan,
        },
        metrics={
            "successful_connections": aggregate_stats["success"],
            "failed_associations": aggregate_stats["assoc"],
            "failed_authentications": aggregate_stats["auth"],
            "failed_dhcp": aggregate_stats["dhcp"],
            "failed_dns": aggregate_stats["dns"],
            "total_failures": aggregate_stats["failures"],
            "failure_ratio": aggregate_stats["failure_ratio"],
            "latency_avg_ms": latency_summary.get("avg_ms"),
            "latency_p90_ms": latency_summary.get("p90_ms"),
            "latency_samples": latency_summary.get("sample_count"),
            "wireless_ap_count": len(devices),
            "returned_aps": min(len(ranked_aps), limit),
            "degraded_aps": degraded_count,
        },
        top_entities=rank_records(
            ranked_aps,
            limit=limit,
            sort_key=lambda record: (
                record.get("issue_score", 0),
                record.get("connection_failures", 0),
            ),
        ),
        flags=flags,
        insights=[
            Insight(
                code="dominant_failure_stage",
                summary="Largest failed connection stage across the network.",
                confidence=1.0,
                evidence={
                    "stage": dominant_failure_stage,
                    "count": aggregate_stats.get(dominant_failure_stage, 0),
                },
            )
        ],
        limit=limit,
    )
    return attach_usage(
        payload,
        raw_payload={
            "network_connection_stats": network_connection_stats,
            "latency_history": latency_history,
            "devices": devices,
            "availabilities": availabilities,
            "device_connection_stats": device_connection_stats,
            "device_latency_stats": device_latency_stats,
            "channel_utilization": channel_utilization,
        },
    )


def build_wifi_failed_connections_response(
    *,
    mode: str,
    dashboard,
    network_id: str,
    organization_id: str | None = None,
    timespan: int = 86400,
    limit: int = 5,
) -> ToolResponse:
    network = dashboard.resolve_network(network_id, organization_id)
    devices = dashboard.get_organization_devices(
        network.organization_id,
        network_ids=[network.network_id],
        product_types=["wireless"],
    )
    device_by_serial = {device.get("serial"): device for device in devices}
    failed_connections = dashboard.get_network_wireless_failed_connections(
        network.network_id,
        timespan=timespan,
    )

    step_counts = {"assoc": 0, "auth": 0, "dhcp": 0, "dns": 0}
    hotspot_counts: dict[str, dict[str, Any]] = {}
    for event in failed_connections:
        step = event.get("failureStep", "unknown")
        if step in step_counts:
            step_counts[step] += 1
        serial = event.get("serial")
        hotspot = hotspot_counts.setdefault(
            serial or "unknown",
            {
                "device_handle": build_stable_handle("device", serial),
                "serial": serial,
                "device_name": (device_by_serial.get(serial) or {}).get("name"),
                "failure_count": 0,
                "assoc_failures": 0,
                "auth_failures": 0,
                "dhcp_failures": 0,
                "dns_failures": 0,
                "clients": set(),
                "top_failure_types": {},
            },
        )
        hotspot["failure_count"] += 1
        hotspot["clients"].add(build_stable_handle("client", event.get("clientMac")))
        if step in ("assoc", "auth", "dhcp", "dns"):
            hotspot[f"{step}_failures"] += 1
        failure_type = event.get("type") or "unknown"
        hotspot["top_failure_types"][failure_type] = hotspot["top_failure_types"].get(failure_type, 0) + 1

    hotspot_entities = []
    for hotspot in hotspot_counts.values():
        hotspot_entities.append(
            {
                **{key: value for key, value in hotspot.items() if key not in {"clients", "top_failure_types"}},
                "affected_clients": len(hotspot["clients"]),
                "top_failure_type": max(
                    hotspot["top_failure_types"],
                    key=hotspot["top_failure_types"].get,
                )
                if hotspot["top_failure_types"]
                else None,
            }
        )

    total_failures = len(failed_connections)
    dominant_step = max(step_counts, key=step_counts.get) if total_failures else None
    flags = []
    if step_counts["auth"] > step_counts["assoc"] and step_counts["auth"] >= 5:
        flags.append(
            Flag(
                code="authentication_failures_dominate",
                severity="warning",
                summary="Authentication failures are the dominant failed onboarding step.",
                value=step_counts["auth"],
            )
        )
    if step_counts["dhcp"] >= 5:
        flags.append(
            Flag(
                code="dhcp_failures_present",
                severity="warning",
                summary="DHCP failures are present in this time window.",
                value=step_counts["dhcp"],
            )
        )

    payload = build_response(
        scope={
            "mode": mode,
            "organization_id": network.organization_id,
            "organization_name": network.organization_name,
            "network_id": network.network_id,
            "network_name": network.network_name,
            "timespan_seconds": timespan,
        },
        metrics={
            "total_failed_connections": total_failures,
            "failed_assoc": step_counts["assoc"],
            "failed_auth": step_counts["auth"],
            "failed_dhcp": step_counts["dhcp"],
            "failed_dns": step_counts["dns"],
            "affected_access_points": len([serial for serial in hotspot_counts if serial != "unknown"]),
            "affected_clients": len(
                {
                    build_stable_handle("client", event.get("clientMac"))
                    for event in failed_connections
                    if event.get("clientMac")
                }
            ),
        },
        top_entities=rank_records(
            hotspot_entities,
            limit=limit,
            sort_key=lambda record: (record.get("failure_count", 0), record.get("auth_failures", 0)),
        ),
        flags=flags,
        insights=[
            Insight(
                code="dominant_failed_onboarding_step",
                summary="Most common failed onboarding step in the selected window.",
                confidence=1.0 if dominant_step else None,
                evidence={"step": dominant_step, "count": step_counts.get(dominant_step, 0) if dominant_step else 0},
            )
        ]
        if dominant_step
        else [],
        limit=limit,
    )
    return attach_usage(
        payload,
        raw_payload={
            "devices": devices,
            "failed_connections": failed_connections,
        },
    )


def build_rank_aps_by_wifi_issues_response(
    *,
    mode: str,
    dashboard,
    network_id: str,
    organization_id: str | None = None,
    timespan: int = 86400,
    limit: int = 5,
) -> ToolResponse:
    network = dashboard.resolve_network(network_id, organization_id)
    devices = dashboard.get_organization_devices(
        network.organization_id,
        network_ids=[network.network_id],
        product_types=["wireless"],
    )
    availabilities = dashboard.get_organization_devices_availabilities(
        network.organization_id,
        network_ids=[network.network_id],
        product_types=["wireless"],
    )
    device_connection_stats = dashboard.get_network_wireless_devices_connection_stats(
        network.network_id,
        timespan=timespan,
    )
    device_latency_stats = dashboard.get_network_wireless_devices_latency_stats(
        network.network_id,
        timespan=timespan,
    )
    channel_utilization = dashboard.get_network_network_health_channel_utilization(
        network.network_id,
        timespan=timespan,
    )

    records = _build_ap_issue_records(
        devices=devices,
        availabilities=availabilities,
        connection_stats=device_connection_stats,
        latency_stats=device_latency_stats,
        channel_utilization=channel_utilization,
    )
    ranked = rank_records(
        records,
        limit=limit,
        sort_key=lambda record: (record.get("issue_score", 0), record.get("connection_failures", 0)),
    )

    flags = []
    offline_aps = [record for record in records if record.get("status") == "offline"]
    if offline_aps:
        flags.append(
            Flag(
                code="offline_access_points_present",
                severity="critical",
                summary="At least one AP is currently offline.",
                value=len(offline_aps),
            )
        )
    congested_aps = [
        record for record in records if (record.get("worst_avg_channel_utilization") or 0) >= 30
    ]
    if congested_aps:
        flags.append(
            Flag(
                code="congested_access_points_present",
                severity="warning",
                summary="At least one AP shows elevated average channel utilization.",
                value=len(congested_aps),
            )
        )

    payload = build_response(
        scope={
            "mode": mode,
            "organization_id": network.organization_id,
            "organization_name": network.organization_name,
            "network_id": network.network_id,
            "network_name": network.network_name,
            "timespan_seconds": timespan,
        },
        metrics={
            "wireless_ap_count": len(records),
            "offline_ap_count": len(offline_aps),
            "congested_ap_count": len(congested_aps),
            "high_issue_score_ap_count": len([record for record in records if (record.get("issue_score") or 0) >= 50]),
        },
        top_entities=ranked,
        flags=flags,
        insights=[
            Insight(
                code="top_ranked_ap_issue_mix",
                summary="Primary issue drivers for the top-ranked AP.",
                confidence=1.0 if ranked else None,
                evidence={
                    "device_handle": ranked[0]["device_handle"] if ranked else None,
                    "issue_reasons": ranked[0]["issue_reasons"] if ranked else [],
                },
            )
        ]
        if ranked
        else [],
        limit=limit,
    )
    return attach_usage(
        payload,
        raw_payload={
            "devices": devices,
            "availabilities": availabilities,
            "device_connection_stats": device_connection_stats,
            "device_latency_stats": device_latency_stats,
            "channel_utilization": channel_utilization,
        },
    )


def build_wifi_client_experience_response(
    *,
    mode: str,
    dashboard,
    network_id: str,
    client_id: str,
    organization_id: str | None = None,
    timespan: int = 86400,
    limit: int = 5,
) -> ToolResponse:
    network = dashboard.resolve_network(network_id, organization_id)
    recent_clients = dashboard.get_network_clients(
        network.network_id,
        timespan=timespan,
    )
    resolved_client_id, client_inventory = _resolve_client_id(client_id, recent_clients)

    client_connection_stats = dashboard.get_network_wireless_client_connection_stats(
        network.network_id,
        resolved_client_id,
        timespan=timespan,
    )
    client_latency_history = dashboard.get_network_wireless_client_latency_history(
        network.network_id,
        resolved_client_id,
        timespan=timespan,
    )
    connectivity_events = dashboard.get_network_wireless_client_connectivity_events(
        network.network_id,
        resolved_client_id,
        timespan=timespan,
    )

    normalized_connection = normalize_connection_stats(client_connection_stats.get("connectionStats"))
    total_failures = failure_total(normalized_connection)
    connection_failure_ratio = failure_ratio(normalized_connection)
    latency_summary = summarize_client_latency_history(client_latency_history)
    worst_avg_latency = max(
        (category.get("avg_ms") or 0) for category in latency_summary.values()
    ) if latency_summary else 0
    worst_p90_latency = max(
        (category.get("p90_ms") or 0) for category in latency_summary.values()
    ) if latency_summary else 0
    event_type_counts = _event_counts(connectivity_events)
    recent_events = []
    for event in connectivity_events[:limit]:
        recent_events.append(
            {
                "occurred_at": event.get("occurredAt"),
                "type": event.get("type"),
                "subtype": event.get("subtype"),
                "severity": event.get("severity"),
                "band": event.get("band"),
                "ssid_number": event.get("ssidNumber"),
                "channel": event.get("channel"),
                "rssi": event.get("rssi"),
                "duration_ms": event.get("durationMs"),
                "device_handle": build_stable_handle("device", event.get("deviceSerial")),
                "device_serial": event.get("deviceSerial"),
            }
        )

    flags = []
    if connection_failure_ratio >= 0.2:
        flags.append(
            Flag(
                code="client_connection_failures_high",
                severity="warning",
                summary="Client has a high WiFi connection failure ratio.",
                entity_type="client",
                entity_id=build_stable_handle("client", resolved_client_id),
                value=connection_failure_ratio,
            )
        )
    if worst_avg_latency >= 75:
        flags.append(
            Flag(
                code="client_latency_high",
                severity="warning",
                summary="Client shows elevated WiFi latency.",
                entity_type="client",
                entity_id=build_stable_handle("client", resolved_client_id),
                value=worst_avg_latency,
            )
        )
    if event_type_counts.get("roam", 0) >= 5:
        flags.append(
            Flag(
                code="client_roaming_active",
                severity="info",
                summary="Client has multiple roaming events in the selected time window.",
                entity_type="client",
                entity_id=build_stable_handle("client", resolved_client_id),
                value=event_type_counts.get("roam", 0),
            )
        )

    dominant_event_type = max(event_type_counts, key=event_type_counts.get) if event_type_counts else None
    payload = build_response(
        scope={
            "mode": mode,
            "organization_id": network.organization_id,
            "organization_name": network.organization_name,
            "network_id": network.network_id,
            "network_name": network.network_name,
            "timespan_seconds": timespan,
            "client_handle": build_stable_handle("client", resolved_client_id),
            "requested_client_ref": client_id,
        },
        metrics={
            "successful_connections": normalized_connection["success"],
            "failed_associations": normalized_connection["assoc"],
            "failed_authentications": normalized_connection["auth"],
            "failed_dhcp": normalized_connection["dhcp"],
            "failed_dns": normalized_connection["dns"],
            "total_failures": total_failures,
            "failure_ratio": connection_failure_ratio,
            "connectivity_event_count": len(connectivity_events),
            "roam_event_count": event_type_counts.get("roam", 0),
            "worst_avg_latency_ms": round(worst_avg_latency, 1) if worst_avg_latency else None,
            "worst_p90_latency_ms": round(worst_p90_latency, 1) if worst_p90_latency else None,
        },
        top_entities=recent_events,
        flags=flags,
        insights=[
            Insight(
                code="dominant_client_event_type",
                summary="Most common connectivity event type for this client.",
                confidence=1.0 if dominant_event_type else None,
                evidence={
                    "type": dominant_event_type,
                    "count": event_type_counts.get(dominant_event_type, 0) if dominant_event_type else 0,
                },
            ),
            Insight(
                code="client_context",
                summary="Recent client inventory context used to enrich the drill-down.",
                confidence=0.8 if client_inventory else 0.2,
                evidence={
                    "ssid": client_inventory.get("ssid") if client_inventory else None,
                    "vlan": client_inventory.get("vlan") if client_inventory else None,
                    "recent_device_handle": build_stable_handle(
                        "device",
                        client_inventory.get("recentDeviceSerial") if client_inventory else None,
                    ),
                    "status": client_inventory.get("status") if client_inventory else None,
                },
            ),
        ],
        limit=limit,
    )
    return attach_usage(
        payload,
        raw_payload={
            "recent_clients": recent_clients,
            "client_connection_stats": client_connection_stats,
            "client_latency_history": client_latency_history,
            "connectivity_events": connectivity_events,
        },
    )


def register_wifi_tools(mcp: FastMCP) -> None:
    @mcp.tool()
    def summarize_wifi_connection_quality(
        ctx: Context[ServerSession, AppContext],
        network_id: str,
        organization_id: str | None = None,
        timespan: int | None = None,
        limit: int | None = None,
    ) -> ToolResponse:
        """Summarize WiFi connection quality for a network."""
        app_context = get_app_context(ctx)
        resolved_timespan = normalize_timespan(timespan, default=86400, maximum=604800)
        resolved_limit = normalize_limit(
            limit,
            default=app_context.config.default_top_n,
            maximum=app_context.config.tool_entity_limit,
        )
        payload = build_wifi_connection_quality_response(
            mode=app_context.config.mode.value,
            dashboard=app_context.dashboard,
            network_id=network_id,
            organization_id=organization_id,
            timespan=resolved_timespan,
            limit=resolved_limit,
        )
        return app_context.sanitizer.sanitize_tool_response(payload)

    @mcp.tool()
    def summarize_wifi_failed_connections(
        ctx: Context[ServerSession, AppContext],
        network_id: str,
        organization_id: str | None = None,
        timespan: int | None = None,
        limit: int | None = None,
    ) -> ToolResponse:
        """Summarize failed WiFi onboarding events for a network."""
        app_context = get_app_context(ctx)
        resolved_timespan = normalize_timespan(timespan, default=86400, maximum=604800)
        resolved_limit = normalize_limit(
            limit,
            default=app_context.config.default_top_n,
            maximum=app_context.config.tool_entity_limit,
        )
        payload = build_wifi_failed_connections_response(
            mode=app_context.config.mode.value,
            dashboard=app_context.dashboard,
            network_id=network_id,
            organization_id=organization_id,
            timespan=resolved_timespan,
            limit=resolved_limit,
        )
        return app_context.sanitizer.sanitize_tool_response(payload)

    @mcp.tool()
    def rank_aps_by_wifi_issues(
        ctx: Context[ServerSession, AppContext],
        network_id: str,
        organization_id: str | None = None,
        timespan: int | None = None,
        limit: int | None = None,
    ) -> ToolResponse:
        """Rank APs by WiFi issue severity using connection, latency, utilization, and availability signals."""
        app_context = get_app_context(ctx)
        resolved_timespan = normalize_timespan(timespan, default=86400, maximum=604800)
        resolved_limit = normalize_limit(
            limit,
            default=app_context.config.default_top_n,
            maximum=app_context.config.tool_entity_limit,
        )
        payload = build_rank_aps_by_wifi_issues_response(
            mode=app_context.config.mode.value,
            dashboard=app_context.dashboard,
            network_id=network_id,
            organization_id=organization_id,
            timespan=resolved_timespan,
            limit=resolved_limit,
        )
        return app_context.sanitizer.sanitize_tool_response(payload)

    @mcp.tool()
    def inspect_wifi_client_experience(
        ctx: Context[ServerSession, AppContext],
        network_id: str,
        client_id: str,
        organization_id: str | None = None,
        timespan: int | None = None,
        limit: int | None = None,
    ) -> ToolResponse:
        """Inspect one client's WiFi experience using connection, latency, and connectivity telemetry."""
        app_context = get_app_context(ctx)
        resolved_timespan = normalize_timespan(timespan, default=86400, maximum=604800)
        resolved_limit = normalize_limit(
            limit,
            default=app_context.config.default_top_n,
            maximum=app_context.config.tool_entity_limit,
        )
        payload = build_wifi_client_experience_response(
            mode=app_context.config.mode.value,
            dashboard=app_context.dashboard,
            network_id=network_id,
            client_id=client_id,
            organization_id=organization_id,
            timespan=resolved_timespan,
            limit=resolved_limit,
        )
        return app_context.sanitizer.sanitize_tool_response(payload)

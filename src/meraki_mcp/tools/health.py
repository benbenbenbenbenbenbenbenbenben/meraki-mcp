from __future__ import annotations

from typing import Any

from meraki_mcp.normalization import rank_records
from meraki_mcp.response import Flag, Insight, ToolResponse, build_response
from meraki_mcp.sanitization import build_stable_handle
from meraki_mcp.token_usage import attach_usage
from meraki_mcp.tool_support import count_by

STATUS_PRIORITY = {
    "offline": 3,
    "alerting": 2,
    "dormant": 1,
    "unknown": 0,
}


def build_device_health_response(
    *,
    mode: str,
    organization_id: str,
    organization_name: str | None,
    devices: list[dict],
    device_availabilities: list[dict],
    limit: int,
) -> ToolResponse:
    device_by_serial = {device.get("serial"): device for device in devices}
    status_counts = count_by(
        availability.get("status", "unknown") for availability in device_availabilities
    )

    degraded_devices = []
    for availability in device_availabilities:
        if availability.get("status") == "online":
            continue
        serial = availability.get("serial")
        device = device_by_serial.get(serial, {})
        degraded_devices.append(
            {
                "device_handle": build_stable_handle("device", serial),
                "serial": serial,
                "device_name": device.get("name") or availability.get("name"),
                "network_id": (availability.get("network") or {}).get("id") or device.get("networkId"),
                "status": availability.get("status", "unknown"),
                "model": device.get("model"),
                "mac": availability.get("mac") or device.get("mac"),
            }
        )

    flags = []
    if status_counts.get("offline", 0) > 0:
        flags.append(
            Flag(
                code="offline_devices_present",
                severity="critical",
                value=status_counts["offline"],
            )
        )
    if status_counts.get("alerting", 0) > 0:
        flags.append(
            Flag(
                code="alerting_devices_present",
                severity="warning",
                value=status_counts["alerting"],
            )
        )

    insights = []
    total_devices = len(device_availabilities)
    if total_devices:
        degraded_count = total_devices - status_counts.get("online", 0)
        insights.append(
            Insight(
                code="device_degradation_ratio",
                summary="Share of devices not currently online.",
                confidence=1.0,
                evidence={
                    "degraded_devices": degraded_count,
                    "total_devices": total_devices,
                    "degraded_ratio": round(degraded_count / total_devices, 4),
                },
            )
        )

    payload = build_response(
        scope={
            "mode": mode,
            "organization_id": organization_id,
            "organization_name": organization_name,
        },
        metrics={
            "total_devices": total_devices,
            "online_devices": status_counts.get("online", 0),
            "offline_devices": status_counts.get("offline", 0),
            "alerting_devices": status_counts.get("alerting", 0),
            "dormant_devices": status_counts.get("dormant", 0),
        },
        top_entities=rank_records(
            degraded_devices,
            sort_key=lambda record: (
                STATUS_PRIORITY.get(record.get("status", "unknown"), 0),
                record.get("device_name") or "",
            ),
            limit=limit,
        ),
        flags=flags,
        insights=insights,
        limit=limit,
    )
    return attach_usage(
        payload,
        raw_payload={
            "devices": devices,
            "device_availabilities": device_availabilities,
        },
    )


def build_network_health_response(
    *,
    mode: str,
    organization_id: str,
    organization_name: str | None,
    networks: list[dict],
    device_availabilities: list[dict],
    limit: int,
) -> ToolResponse:
    network_stats: dict[str, dict[str, Any]] = {
        network["id"]: {
            "network_id": network["id"],
            "network_name": network.get("name"),
            "product_types": network.get("productTypes", []),
            "total_devices": 0,
            "offline_devices": 0,
            "alerting_devices": 0,
            "healthy_devices": 0,
            "degraded_devices": 0,
        }
        for network in networks
        if network.get("id")
    }

    for availability in device_availabilities:
        network_id = (availability.get("network") or {}).get("id")
        if network_id not in network_stats:
            continue
        bucket = network_stats[network_id]
        bucket["total_devices"] += 1
        device_status = availability.get("status", "unknown")
        if device_status == "online":
            bucket["healthy_devices"] += 1
        else:
            bucket["degraded_devices"] += 1
        if device_status == "offline":
            bucket["offline_devices"] += 1
        if device_status == "alerting":
            bucket["alerting_devices"] += 1

    ranked_networks = sorted(
        network_stats.values(),
        key=lambda record: (record["degraded_devices"], record["offline_devices"], record["total_devices"]),
        reverse=True,
    )

    flags = []
    degraded_networks = [network for network in ranked_networks if network["degraded_devices"] > 0]
    if degraded_networks:
        flags.append(
            Flag(
                code="degraded_networks_present",
                severity="warning",
                value=len(degraded_networks),
            )
        )

    payload = build_response(
        scope={
            "mode": mode,
            "organization_id": organization_id,
            "organization_name": organization_name,
        },
        metrics={
            "total_networks": len(networks),
            "degraded_networks": len(degraded_networks),
            "networks_without_devices": sum(1 for network in ranked_networks if network["total_devices"] == 0),
            "offline_devices": sum(network["offline_devices"] for network in ranked_networks),
        },
        top_entities=ranked_networks,
        flags=flags,
        insights=[
            Insight(
                code="largest_network_health_impact",
                summary="Network with the most degraded devices.",
                confidence=1.0 if ranked_networks else None,
                evidence={
                    "network_id": ranked_networks[0]["network_id"] if ranked_networks else None,
                    "degraded_devices": ranked_networks[0]["degraded_devices"] if ranked_networks else 0,
                },
            )
        ]
        if ranked_networks
        else [],
        limit=limit,
    )
    return attach_usage(
        payload,
        raw_payload={
            "networks": networks,
            "device_availabilities": device_availabilities,
        },
    )

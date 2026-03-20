from __future__ import annotations

from collections import Counter
from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.session import ServerSession

from meraki_mcp.meraki_client import MerakiDashboardClient, NetworkSelection
from meraki_mcp.response import Flag, Insight, ToolResponse, build_response
from meraki_mcp.sanitization import build_stable_handle
from meraki_mcp.token_usage import attach_usage
from meraki_mcp.tool_support import AppContext, get_app_context, normalize_limit


def register_internet_tools(mcp: FastMCP) -> None:
    @mcp.tool()
    def diagnose_slow_internet(
        ctx: Context[ServerSession, AppContext],
        site_name: str | None = None,
        network_id: str | None = None,
        organization_id: str | None = None,
        uplink: str | None = None,
        limit: int | None = None,
    ) -> ToolResponse:
        """Check WAN loss, latency, and goodput for a site and compare today against the previous week."""
        app_context = get_app_context(ctx)
        resolved_limit = normalize_limit(
            limit,
            default=app_context.config.default_top_n,
            maximum=app_context.config.tool_entity_limit,
        )
        payload = build_slow_internet_response(
            mode=app_context.config.mode.value,
            dashboard=app_context.dashboard,
            site_name=site_name,
            network_id=network_id,
            organization_id=organization_id,
            uplink=uplink,
            limit=resolved_limit,
        )
        return app_context.sanitizer.sanitize_tool_response(payload)


def build_slow_internet_response(
    *,
    mode: str,
    dashboard: MerakiDashboardClient,
    site_name: str | None = None,
    network_id: str | None = None,
    organization_id: str | None = None,
    uplink: str | None = None,
    limit: int = 5,
) -> ToolResponse:
    network = _resolve_site_network(
        dashboard,
        site_name=site_name,
        network_id=network_id,
        organization_id=organization_id,
    )
    appliances = dashboard.get_organization_devices(
        network.organization_id,
        network_ids=[network.network_id],
        product_types=["appliance"],
    )
    appliance_by_serial = {device.get("serial"): device for device in appliances if device.get("serial")}
    if not appliance_by_serial:
        raise ValueError(
            f"Site '{network.network_name or network.network_id}' does not have an appliance device to inspect WAN health."
        )

    recent_records = dashboard.get_organization_devices_uplinks_loss_and_latency(
        network.organization_id,
        timespan=300,
        uplink=uplink,
    )
    site_records = [
        record
        for record in recent_records
        if record.get("networkId") == network.network_id and record.get("serial") in appliance_by_serial
    ]

    if uplink:
        site_records = [record for record in site_records if record.get("uplink") == uplink]

    if not site_records:
        payload = build_response(
            scope={
                "mode": mode,
                "organization_id": network.organization_id,
                "organization_name": network.organization_name,
                "network_id": network.network_id,
                "network_name": network.network_name,
                "uplink": uplink,
            },
            metrics={
                "appliance_count": len(appliance_by_serial),
                "evaluated_uplinks": 0,
                "issue_detected": False,
            },
            flags=[
                Flag(
                    code="no_recent_wan_telemetry",
                    severity="warning",
                    summary="No recent WAN loss and latency telemetry was available for this site.",
                )
            ],
            insights=[
                Insight(
                    code="follow_up_needed",
                    summary="Please share an affected user, device, or exact time window so the next check can drill deeper.",
                )
            ],
        )
        return attach_usage(
            payload,
            raw_payload={
                "appliances": appliances,
                "recent_uplink_records": recent_records,
            },
        )

    ip_counts = Counter(record.get("ip") for record in site_records if record.get("ip"))
    selected_ip = ip_counts.most_common(1)[0][0] if ip_counts else None
    ranked_links = []
    histories: list[dict[str, Any]] = []
    for record in site_records:
        serial = record.get("serial")
        target_ip = record.get("ip") or selected_ip
        if not serial or not target_ip:
            continue
        recent_summary = _summarize_recent_time_series(record.get("timeSeries") or [])
        history = dashboard.get_device_loss_and_latency_history(
            serial,
            target_ip,
            timespan=604800,
            resolution=86400,
            uplink=record.get("uplink"),
        )
        histories.append(
            {
                "serial": serial,
                "uplink": record.get("uplink"),
                "target_ip": target_ip,
                "history": history,
            }
        )
        history_summary = _summarize_history(history)
        issue_reasons = _build_issue_reasons(recent_summary, history_summary)
        appliance = appliance_by_serial.get(serial, {})
        ranked_links.append(
            {
                "device_handle": build_stable_handle("device", serial),
                "serial": serial,
                "device_name": appliance.get("name"),
                "model": appliance.get("model"),
                "uplink": record.get("uplink"),
                "target_ip": target_ip,
                "recent_loss_percent": recent_summary["loss_percent"],
                "baseline_loss_percent": history_summary["baseline_loss_percent"],
                "recent_latency_ms": recent_summary["latency_ms"],
                "baseline_latency_ms": history_summary["baseline_latency_ms"],
                "recent_goodput_kbps": history_summary["current_goodput_kbps"],
                "baseline_goodput_kbps": history_summary["baseline_goodput_kbps"],
                "recent_sample_count": recent_summary["sample_count"],
                "history_sample_count": history_summary["history_sample_count"],
                "issue_reasons": issue_reasons,
                "issue_score": _issue_score(recent_summary, history_summary),
            }
        )

    ranked_links.sort(
        key=lambda record: (
            record.get("issue_score", 0),
            record.get("recent_loss_percent") or 0,
            record.get("recent_latency_ms") or 0,
        ),
        reverse=True,
    )

    overall_recent_loss = _mean(
        [record.get("recent_loss_percent") for record in ranked_links if record.get("recent_loss_percent") is not None]
    )
    overall_baseline_loss = _mean(
        [record.get("baseline_loss_percent") for record in ranked_links if record.get("baseline_loss_percent") is not None]
    )
    overall_recent_latency = _mean(
        [record.get("recent_latency_ms") for record in ranked_links if record.get("recent_latency_ms") is not None]
    )
    overall_baseline_latency = _mean(
        [record.get("baseline_latency_ms") for record in ranked_links if record.get("baseline_latency_ms") is not None]
    )
    overall_recent_goodput = _mean(
        [record.get("recent_goodput_kbps") for record in ranked_links if record.get("recent_goodput_kbps") is not None]
    )
    overall_baseline_goodput = _mean(
        [record.get("baseline_goodput_kbps") for record in ranked_links if record.get("baseline_goodput_kbps") is not None]
    )

    issue_detected = any(record.get("issue_reasons") for record in ranked_links)
    flags = []
    if issue_detected:
        flags.append(
            Flag(
                code="wan_health_issue_detected",
                severity="warning",
                summary="The site's WAN telemetry looks worse than its recent weekly baseline.",
                value=sum(1 for record in ranked_links if record.get("issue_reasons")),
            )
        )
    else:
        flags.append(
            Flag(
                code="no_clear_wan_issue_detected",
                severity="info",
                summary="Site-level WAN telemetry does not show a clear degradation right now.",
            )
        )

    payload = build_response(
        scope={
            "mode": mode,
            "organization_id": network.organization_id,
            "organization_name": network.organization_name,
            "network_id": network.network_id,
            "network_name": network.network_name,
            "site_name": site_name or network.network_name,
            "uplink": uplink,
            "comparison_window": "today_vs_previous_6_days",
        },
        metrics={
            "appliance_count": len(appliance_by_serial),
            "evaluated_uplinks": len(ranked_links),
            "issue_detected": issue_detected,
            "current_loss_percent": overall_recent_loss,
            "baseline_loss_percent": overall_baseline_loss,
            "current_latency_ms": overall_recent_latency,
            "baseline_latency_ms": overall_baseline_latency,
            "current_goodput_kbps": overall_recent_goodput,
            "baseline_goodput_kbps": overall_baseline_goodput,
        },
        top_entities=ranked_links,
        flags=flags,
        insights=[
            Insight(
                code="comparison_summary",
                summary=(
                    "Compared the latest WAN telemetry against the previous week for the site's appliance uplinks."
                ),
                confidence=1.0 if ranked_links else None,
                evidence={
                    "target_ip": selected_ip,
                    "links_with_findings": sum(1 for record in ranked_links if record.get("issue_reasons")),
                },
            ),
            Insight(
                code="follow_up_needed",
                summary="If users still report slowness, ask which user, app, or exact time is affected next.",
            )
            if not issue_detected
            else Insight(
                code="suspected_wan_bottleneck",
                summary="Recent WAN loss, latency, or goodput is worse than the site's recent baseline.",
            ),
        ],
        limit=limit,
    )
    return attach_usage(
        payload,
        raw_payload={
            "appliances": appliances,
            "recent_uplink_records": site_records,
            "uplink_histories": histories,
        },
    )


def _resolve_site_network(
    dashboard: MerakiDashboardClient,
    *,
    site_name: str | None,
    network_id: str | None,
    organization_id: str | None,
) -> NetworkSelection:
    if network_id:
        return dashboard.resolve_network(network_id, organization_id)
    if site_name:
        return dashboard.resolve_network_by_name(site_name, organization_id)
    raise ValueError("site_name or network_id is required.")


def _summarize_recent_time_series(time_series: list[dict[str, Any]]) -> dict[str, float | int | None]:
    return {
        "loss_percent": _mean([sample.get("lossPercent") for sample in time_series]),
        "latency_ms": _mean([sample.get("latencyMs") for sample in time_series]),
        "sample_count": len(time_series),
    }


def _summarize_history(history: list[dict[str, Any]]) -> dict[str, float | int | None]:
    if not history:
        return {
            "current_loss_percent": None,
            "baseline_loss_percent": None,
            "current_latency_ms": None,
            "baseline_latency_ms": None,
            "current_goodput_kbps": None,
            "baseline_goodput_kbps": None,
            "history_sample_count": 0,
        }

    current = history[-1]
    baseline = history[:-1] or history[-1:]
    return {
        "current_loss_percent": _number(current.get("lossPercent")),
        "baseline_loss_percent": _mean([sample.get("lossPercent") for sample in baseline]),
        "current_latency_ms": _number(current.get("latencyMs")),
        "baseline_latency_ms": _mean([sample.get("latencyMs") for sample in baseline]),
        "current_goodput_kbps": _number(current.get("goodput")),
        "baseline_goodput_kbps": _mean([sample.get("goodput") for sample in baseline]),
        "history_sample_count": len(history),
    }


def _build_issue_reasons(
    recent_summary: dict[str, float | int | None],
    history_summary: dict[str, float | int | None],
) -> list[str]:
    reasons = []
    recent_loss = _number(recent_summary.get("loss_percent"))
    baseline_loss = _number(history_summary.get("baseline_loss_percent"))
    recent_latency = _number(recent_summary.get("latency_ms"))
    baseline_latency = _number(history_summary.get("baseline_latency_ms"))
    current_goodput = _number(history_summary.get("current_goodput_kbps"))
    baseline_goodput = _number(history_summary.get("baseline_goodput_kbps"))

    if recent_loss is not None and (
        recent_loss >= 5 or (baseline_loss is not None and recent_loss >= baseline_loss + 2)
    ):
        reasons.append("high_loss")
    if recent_latency is not None and (
        recent_latency >= 120 or (baseline_latency is not None and recent_latency >= baseline_latency + 25)
    ):
        reasons.append("high_latency")
    if (
        current_goodput is not None
        and baseline_goodput
        and baseline_goodput > 0
        and current_goodput <= baseline_goodput * 0.6
    ):
        reasons.append("low_goodput")
    return reasons


def _issue_score(
    recent_summary: dict[str, float | int | None],
    history_summary: dict[str, float | int | None],
) -> float:
    score = 0.0
    recent_loss = _number(recent_summary.get("loss_percent")) or 0.0
    baseline_loss = _number(history_summary.get("baseline_loss_percent")) or 0.0
    recent_latency = _number(recent_summary.get("latency_ms")) or 0.0
    baseline_latency = _number(history_summary.get("baseline_latency_ms")) or 0.0
    current_goodput = _number(history_summary.get("current_goodput_kbps"))
    baseline_goodput = _number(history_summary.get("baseline_goodput_kbps"))

    score += max(0.0, recent_loss - baseline_loss) * 8
    score += max(0.0, recent_latency - baseline_latency) / 2
    if current_goodput is not None and baseline_goodput and baseline_goodput > 0:
        score += max(0.0, 1 - (current_goodput / baseline_goodput)) * 40
    return round(score, 1)


def _mean(values: list[Any]) -> float | None:
    numeric_values = [_number(value) for value in values]
    usable_values = [value for value in numeric_values if value is not None]
    if not usable_values:
        return None
    return round(sum(usable_values) / len(usable_values), 2)


def _number(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None

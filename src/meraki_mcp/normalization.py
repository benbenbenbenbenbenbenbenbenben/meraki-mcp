from __future__ import annotations

import math
from statistics import mean
from typing import Any

CONNECTION_FIELDS = ("assoc", "auth", "dhcp", "dns", "success")


def average(values: list[float]) -> float | None:
    if not values:
        return None
    return round(mean(values), 1)


def percentile(values: list[float], quantile: float) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return round(values[0], 1)
    sorted_values = sorted(values)
    index = min(len(sorted_values) - 1, max(0, math.ceil(len(sorted_values) * quantile) - 1))
    return round(sorted_values[index], 1)


def weighted_percentile(distribution: dict[str, int], quantile: float) -> float | None:
    expanded: list[float] = []
    for bucket, sample_count in distribution.items():
        try:
            bucket_value = float(bucket)
        except (TypeError, ValueError):
            continue
        expanded.extend([bucket_value] * int(sample_count))
    return percentile(expanded, quantile)


def summarize_channel_utilization_samples(samples: list[dict[str, Any]]) -> dict[str, Any]:
    if not samples:
        return {
            "sample_count": 0,
            "avg_total": None,
            "max_total": None,
            "p90_total": None,
            "avg_80211": None,
            "avg_non_80211": None,
        }

    totals = [float(sample.get("utilizationTotal", 0) or 0) for sample in samples]
    wifi = [float(sample.get("utilization80211", 0) or 0) for sample in samples]
    non_wifi = [float(sample.get("utilizationNon80211", 0) or 0) for sample in samples]

    return {
        "sample_count": len(samples),
        "avg_total": average(totals),
        "max_total": round(max(totals), 1),
        "p90_total": percentile(totals, 0.9),
        "avg_80211": average(wifi),
        "avg_non_80211": average(non_wifi),
    }


def collapse_channel_utilization(raw_access_points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    collapsed = []
    for access_point in raw_access_points:
        radios: dict[str, dict[str, Any]] = {}
        for radio_key in ("wifi0", "wifi1", "wifi2"):
            if access_point.get(radio_key):
                radios[radio_key] = summarize_channel_utilization_samples(access_point[radio_key])

        collapsed.append(
            {
                "serial": access_point.get("serial"),
                "model": access_point.get("model"),
                "device_name": access_point.get("name"),
                "radios": radios,
            }
        )
    return collapsed


def normalize_connection_stats(connection_stats: dict[str, Any] | None) -> dict[str, int]:
    payload = connection_stats or {}
    return {field: int(payload.get(field, 0) or 0) for field in CONNECTION_FIELDS}


def failure_total(connection_stats: dict[str, Any] | None) -> int:
    normalized = normalize_connection_stats(connection_stats)
    return normalized["assoc"] + normalized["auth"] + normalized["dhcp"] + normalized["dns"]


def failure_ratio(connection_stats: dict[str, Any] | None) -> float:
    normalized = normalize_connection_stats(connection_stats)
    total_attempts = normalized["success"] + failure_total(normalized)
    if total_attempts == 0:
        return 0.0
    return round(failure_total(normalized) / total_attempts, 4)


def aggregate_connection_stats(
    records: list[dict[str, Any]],
    *,
    stats_key: str = "connectionStats",
) -> dict[str, int | float]:
    aggregate = {field: 0 for field in CONNECTION_FIELDS}
    for record in records:
        normalized = normalize_connection_stats(record.get(stats_key))
        for field, value in normalized.items():
            aggregate[field] += value

    failures = aggregate["assoc"] + aggregate["auth"] + aggregate["dhcp"] + aggregate["dns"]
    attempts = aggregate["success"] + failures
    aggregate["failures"] = failures
    aggregate["failure_ratio"] = round(failures / attempts, 4) if attempts else 0.0
    return aggregate


def summarize_latency_history(history: list[dict[str, Any]]) -> dict[str, Any]:
    values = [float(item.get("avgLatencyMs", 0) or 0) for item in history if item.get("avgLatencyMs") is not None]
    return {
        "sample_count": len(values),
        "avg_ms": average(values),
        "max_ms": round(max(values), 1) if values else None,
        "p90_ms": percentile(values, 0.9),
    }


def summarize_latency_breakdown(latency_stats: dict[str, Any]) -> dict[str, dict[str, Any]]:
    summary: dict[str, dict[str, Any]] = {}
    for category, payload in latency_stats.items():
        if not isinstance(payload, dict):
            continue
        distribution = payload.get("rawDistribution", {}) or {}
        sample_count = sum(int(count) for count in distribution.values()) if isinstance(distribution, dict) else 0
        summary[category] = {
            "avg_ms": round(float(payload.get("avg")), 1) if payload.get("avg") is not None else None,
            "p90_ms": weighted_percentile(distribution, 0.9) if isinstance(distribution, dict) else None,
            "sample_count": sample_count,
        }
    return summary


def summarize_client_latency_history(
    history: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    category_distributions: dict[str, dict[str, int]] = {}
    for bucket in history:
        categories = bucket.get("latencyBinsByCategory") or {}
        for category, distribution in categories.items():
            if not isinstance(distribution, dict):
                continue
            aggregate_distribution = category_distributions.setdefault(category, {})
            for latency_bucket, count in distribution.items():
                aggregate_distribution[latency_bucket] = aggregate_distribution.get(latency_bucket, 0) + int(count)

    summary: dict[str, dict[str, Any]] = {}
    for category, distribution in category_distributions.items():
        sample_count = sum(distribution.values())
        average_samples = []
        for latency_bucket, count in distribution.items():
            try:
                latency_value = float(latency_bucket)
            except (TypeError, ValueError):
                continue
            average_samples.extend([latency_value] * int(count))
        summary[category] = {
            "sample_count": sample_count,
            "p90_ms": weighted_percentile(distribution, 0.9),
            "avg_ms": average(average_samples),
        }
    return summary


def rank_records(
    records: list[dict[str, Any]],
    *,
    limit: int,
    sort_key,
) -> list[dict[str, Any]]:
    return sorted(records, key=sort_key, reverse=True)[:limit]

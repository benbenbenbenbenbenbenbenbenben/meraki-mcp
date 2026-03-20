from meraki_mcp.normalization import (
    aggregate_connection_stats,
    collapse_channel_utilization,
    summarize_client_latency_history,
    summarize_latency_breakdown,
)


def test_aggregate_connection_stats_computes_failures_and_ratio():
    aggregate = aggregate_connection_stats(
        [
            {"connectionStats": {"assoc": 1, "auth": 2, "dhcp": 0, "dns": 0, "success": 7}},
            {"connectionStats": {"assoc": 0, "auth": 1, "dhcp": 1, "dns": 0, "success": 1}},
        ]
    )

    assert aggregate["success"] == 8
    assert aggregate["failures"] == 5
    assert aggregate["failure_ratio"] == round(5 / 13, 4)


def test_collapse_channel_utilization_summarizes_radios():
    collapsed = collapse_channel_utilization(
        [
            {
                "serial": "Q2XX-1234-ABCD",
                "wifi0": [
                    {"utilizationTotal": 20, "utilization80211": 12, "utilizationNon80211": 4},
                    {"utilizationTotal": 40, "utilization80211": 20, "utilizationNon80211": 10},
                ],
            }
        ]
    )

    assert collapsed[0]["radios"]["wifi0"]["avg_total"] == 30.0
    assert collapsed[0]["radios"]["wifi0"]["max_total"] == 40.0


def test_summarize_latency_breakdown_includes_p90():
    summary = summarize_latency_breakdown(
        {
            "bestEffortTraffic": {
                "avg": 42.5,
                "rawDistribution": {"16": 2, "32": 3, "64": 1},
            }
        }
    )

    assert summary["bestEffortTraffic"]["avg_ms"] == 42.5
    assert summary["bestEffortTraffic"]["sample_count"] == 6
    assert summary["bestEffortTraffic"]["p90_ms"] == 64.0


def test_summarize_client_latency_history_aggregates_categories():
    summary = summarize_client_latency_history(
        [
            {
                "latencyBinsByCategory": {
                    "bestEffortTraffic": {"16.0": 2, "32.0": 3},
                    "voiceTraffic": {"1.0": 4},
                }
            },
            {
                "latencyBinsByCategory": {
                    "bestEffortTraffic": {"64.0": 1},
                }
            },
        ]
    )

    assert summary["bestEffortTraffic"]["sample_count"] == 6
    assert summary["bestEffortTraffic"]["p90_ms"] == 64.0
    assert summary["voiceTraffic"]["avg_ms"] == 1.0

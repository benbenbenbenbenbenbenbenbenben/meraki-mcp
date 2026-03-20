from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Literal

from meraki_mcp.normalization import collapse_channel_utilization

FindingStatus = Literal["pass", "warning", "fail", "manual_review"]
FindingSeverity = Literal["info", "warning", "critical"]

STATUS_RANK = {
    "fail": 3,
    "warning": 2,
    "manual_review": 1,
    "pass": 0,
}

SEVERITY_RANK = {
    "critical": 3,
    "warning": 2,
    "info": 1,
}


@dataclass(slots=True)
class AuditFinding:
    code: str
    category: str
    status: FindingStatus
    severity: FindingSeverity
    summary: str
    entity_type: str | None = None
    entity_id: str | None = None
    observed: Any = None
    expected: Any = None
    evidence: dict[str, Any] = field(default_factory=dict)


def _finding(
    code: str,
    category: str,
    status: FindingStatus,
    severity: FindingSeverity,
    summary: str,
    *,
    entity_type: str | None = None,
    entity_id: str | None = None,
    observed: Any = None,
    expected: Any = None,
    evidence: dict[str, Any] | None = None,
) -> AuditFinding:
    return AuditFinding(
        code=code,
        category=category,
        status=status,
        severity=severity,
        summary=summary,
        entity_type=entity_type,
        entity_id=entity_id,
        observed=observed,
        expected=expected,
        evidence=evidence or {},
    )


def _guest_like(name: str | None) -> bool:
    if not name:
        return False
    normalized = name.lower()
    return any(token in normalized for token in ("guest", "visitor", "public", "contractor"))


def _band_steering_enabled(value: Any) -> bool | None:
    if value is None:
        return None
    normalized = str(value).lower()
    if "steer" in normalized or "5" in normalized:
        return True
    if "dual" in normalized:
        return False
    return None


def _dot11_feature_enabled(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, dict):
        if value.get("enabled") is not None:
            return bool(value.get("enabled"))
        if value.get("adaptive") is not None:
            return bool(value.get("adaptive"))
    return None


def _highest_clients_per_ap(clients: list[dict[str, Any]]) -> tuple[int, list[tuple[str, int]]]:
    counts: Counter[str] = Counter()
    for client in clients:
        device_identifier = (
            client.get("recentDeviceSerial")
            or client.get("recentDeviceMac")
            or client.get("recentDeviceName")
        )
        if device_identifier:
            counts[device_identifier] += 1
    highest = counts.most_common(5)
    return (highest[0][1] if highest else 0, highest)


def evaluate_wireless_baseline(
    *,
    ssids: list[dict[str, Any]],
    rf_profiles: list[dict[str, Any]],
    wireless_settings: dict[str, Any],
    clients: list[dict[str, Any]],
    wireless_devices: list[dict[str, Any]],
    channel_utilization: list[dict[str, Any]],
) -> list[AuditFinding]:
    del wireless_settings

    findings: list[AuditFinding] = []
    enabled_ssids = [ssid for ssid in ssids if ssid.get("enabled")]
    enabled_count = len(enabled_ssids)

    if enabled_count > 5:
        findings.append(
            _finding(
                "ssid_count_exceeds_maximum",
                "ssid_design",
                "fail",
                "critical",
                "Enabled SSID count is above the recommended maximum of 5.",
                observed=enabled_count,
                expected="<=5",
            )
        )
    elif enabled_count > 3:
        findings.append(
            _finding(
                "ssid_count_above_high_density_target",
                "ssid_design",
                "warning",
                "warning",
                "Enabled SSID count is above the preferred high-density target of 3.",
                observed=enabled_count,
                expected="<=3",
            )
        )
    else:
        findings.append(
            _finding(
                "ssid_count_within_target",
                "ssid_design",
                "pass",
                "info",
                "Enabled SSID count is within the preferred high-density range.",
                observed=enabled_count,
                expected="<=3",
            )
        )

    if enabled_count > 3:
        findings.append(
            _finding(
                "per_ap_ssid_load_not_api_checkable",
                "ssid_design",
                "manual_review",
                "info",
                "Enabled SSID count is above 3, but per-AP SSID availability is not API-checkable.",
                observed=enabled_count,
                expected="<=3 per AP",
            )
        )

    vlan_usage: dict[int, list[str]] = {}
    for ssid in enabled_ssids:
        ssid_number = ssid.get("number")
        ssid_name = ssid.get("name")
        vlan_id = ssid.get("defaultVlanId")
        bridge_mode = str(ssid.get("ipAssignmentMode", "")).lower()

        steering = _band_steering_enabled(ssid.get("bandSelection"))
        if steering is True:
            findings.append(
                _finding(
                    f"band_steering_enabled_ssid_{ssid_number}",
                    "ssid_design",
                    "pass",
                    "info",
                    "Band steering is enabled for this SSID.",
                    entity_type="ssid",
                    entity_id=str(ssid_number),
                )
            )
        elif steering is False:
            findings.append(
                _finding(
                    f"band_steering_disabled_ssid_{ssid_number}",
                    "ssid_design",
                    "warning",
                    "warning",
                    "Band steering is not enabled for this SSID.",
                    entity_type="ssid",
                    entity_id=str(ssid_number),
                    observed=ssid.get("bandSelection"),
                )
            )
        else:
            findings.append(
                _finding(
                    f"band_steering_unknown_ssid_{ssid_number}",
                    "ssid_design",
                    "manual_review",
                    "info",
                    "Band steering state could not be confirmed from the API payload.",
                    entity_type="ssid",
                    entity_id=str(ssid_number),
                )
            )

        if vlan_id is not None:
            vlan_usage.setdefault(int(vlan_id), []).append(ssid_name or f"SSID {ssid_number}")
            if int(vlan_id) == 1:
                findings.append(
                    _finding(
                        f"vlan1_in_use_ssid_{ssid_number}",
                        "ssid_design",
                        "fail",
                        "critical",
                        "SSID is using VLAN 1, which should be avoided.",
                        entity_type="ssid",
                        entity_id=str(ssid_number),
                        observed=vlan_id,
                        expected="non-1 VLAN",
                    )
                )

        limit_down = ssid.get("perClientBandwidthLimitDown")
        limit_up = ssid.get("perClientBandwidthLimitUp")
        if limit_down is None and limit_up is None:
            findings.append(
                _finding(
                    f"per_client_bandwidth_unset_ssid_{ssid_number}",
                    "ssid_design",
                    "warning",
                    "warning",
                    "Per-client bandwidth limits are not set on this SSID.",
                    entity_type="ssid",
                    entity_id=str(ssid_number),
                    expected="<= 5000 Kbps",
                )
            )
        elif (limit_down or 0) > 5000 or (limit_up or 0) > 5000:
            findings.append(
                _finding(
                    f"per_client_bandwidth_above_target_ssid_{ssid_number}",
                    "ssid_design",
                    "warning",
                    "warning",
                    "Per-client bandwidth limits exceed the recommended high-density target.",
                    entity_type="ssid",
                    entity_id=str(ssid_number),
                    observed={"down": limit_down, "up": limit_up},
                    expected="<= 5000 Kbps",
                )
            )

        if not (ssid.get("speedBurst") or {}).get("enabled"):
            findings.append(
                _finding(
                    f"speed_burst_disabled_ssid_{ssid_number}",
                    "ssid_design",
                    "warning",
                    "warning",
                    "Speed burst is not enabled on this SSID.",
                    entity_type="ssid",
                    entity_id=str(ssid_number),
                )
            )

        if "nat" in bridge_mode and not _guest_like(ssid_name):
            findings.append(
                _finding(
                    f"internal_ssid_using_nat_ssid_{ssid_number}",
                    "ssid_design",
                    "fail",
                    "critical",
                    "An internal-looking SSID is using NAT mode instead of bridge mode.",
                    entity_type="ssid",
                    entity_id=str(ssid_number),
                    observed=ssid.get("ipAssignmentMode"),
                    expected="bridge mode for internal SSIDs",
                )
            )

        encryption = str(ssid.get("wpaEncryptionMode") or ssid.get("encryptionMode") or "").lower()
        auth_mode = str(ssid.get("authMode") or "").lower()
        if "wpa1" in encryption or encryption == "wpa" or "mixed" in auth_mode:
            findings.append(
                _finding(
                    f"legacy_wpa_mode_ssid_{ssid_number}",
                    "security",
                    "warning",
                    "warning",
                    "SSID appears to allow legacy or mixed WPA modes.",
                    entity_type="ssid",
                    entity_id=str(ssid_number),
                    observed={"auth_mode": auth_mode, "encryption": encryption},
                )
            )

        dot11w_enabled = _dot11_feature_enabled(ssid.get("dot11w"))
        if dot11w_enabled is False or dot11w_enabled is None:
            findings.append(
                _finding(
                    f"dot11w_not_enabled_ssid_{ssid_number}",
                    "security",
                    "warning",
                    "warning",
                    "802.11w is not enabled or could not be confirmed for this SSID.",
                    entity_type="ssid",
                    entity_id=str(ssid_number),
                )
            )

        dot11r_enabled = _dot11_feature_enabled(ssid.get("dot11r"))
        if dot11r_enabled is False or dot11r_enabled is None:
            findings.append(
                _finding(
                    f"dot11r_not_enabled_ssid_{ssid_number}",
                    "security",
                    "warning",
                    "warning",
                    "802.11r is not enabled or adaptive mode is not confirmed for this SSID.",
                    entity_type="ssid",
                    entity_id=str(ssid_number),
                )
            )

    shared_vlans = {vlan: names for vlan, names in vlan_usage.items() if len(names) > 1}
    for vlan_id, names in shared_vlans.items():
        findings.append(
            _finding(
                f"shared_vlan_{vlan_id}",
                "ssid_design",
                "warning",
                "warning",
                "Multiple SSIDs share the same VLAN.",
                observed={"vlan_id": vlan_id, "ssids": names},
            )
        )

    if rf_profiles:
        for profile in rf_profiles:
            profile_name = profile.get("name") or profile.get("id")
            two_four = profile.get("twoFourGhzSettings") or {}
            five = profile.get("fiveGhzSettings") or {}
            band_settings = profile.get("apBandSettings") or {}

            if band_settings.get("bandSteeringEnabled") is False:
                findings.append(
                    _finding(
                        f"rf_band_steering_disabled_{profile_name}",
                        "rf_profile",
                        "warning",
                        "warning",
                        "RF profile has AP-level band steering disabled.",
                        entity_type="rf_profile",
                        entity_id=str(profile_name),
                    )
                )

            if str(two_four.get("channelWidth")) not in {"20", "20.0"}:
                findings.append(
                    _finding(
                        f"rf_24ghz_channel_width_{profile_name}",
                        "rf_profile",
                        "warning",
                        "warning",
                        "2.4 GHz channel width is not set to 20 MHz.",
                        entity_type="rf_profile",
                        entity_id=str(profile_name),
                        observed=two_four.get("channelWidth"),
                        expected="20",
                    )
                )
            if (two_four.get("minBitrate") or 0) < 11:
                findings.append(
                    _finding(
                        f"rf_24ghz_min_bitrate_{profile_name}",
                        "rf_profile",
                        "warning",
                        "warning",
                        "2.4 GHz minimum bitrate is below the recommended floor.",
                        entity_type="rf_profile",
                        entity_id=str(profile_name),
                        observed=two_four.get("minBitrate"),
                        expected=">=11 Mbps",
                    )
                )
            if (two_four.get("minPower") or 0) < 5:
                findings.append(
                    _finding(
                        f"rf_24ghz_min_power_{profile_name}",
                        "rf_profile",
                        "warning",
                        "warning",
                        "2.4 GHz minimum power is below the recommended floor.",
                        entity_type="rf_profile",
                        entity_id=str(profile_name),
                        observed=two_four.get("minPower"),
                        expected=">=5 dBm",
                    )
                )
            if two_four.get("rxsop") is None:
                findings.append(
                    _finding(
                        f"rf_24ghz_rxsop_unset_{profile_name}",
                        "rf_profile",
                        "warning",
                        "warning",
                        "2.4 GHz RX-SOP is not set.",
                        entity_type="rf_profile",
                        entity_id=str(profile_name),
                    )
                )

            if str(five.get("channelWidth")) not in {"20", "40"}:
                findings.append(
                    _finding(
                        f"rf_5ghz_channel_width_{profile_name}",
                        "rf_profile",
                        "warning",
                        "warning",
                        "5 GHz channel width is wider than the preferred baseline.",
                        entity_type="rf_profile",
                        entity_id=str(profile_name),
                        observed=five.get("channelWidth"),
                        expected="20 or 40 MHz",
                    )
                )
            if (five.get("minBitrate") or 0) < 12:
                findings.append(
                    _finding(
                        f"rf_5ghz_min_bitrate_{profile_name}",
                        "rf_profile",
                        "warning",
                        "warning",
                        "5 GHz minimum bitrate is below the recommended floor.",
                        entity_type="rf_profile",
                        entity_id=str(profile_name),
                        observed=five.get("minBitrate"),
                        expected=">=12 Mbps",
                    )
                )
            if (five.get("minPower") or 0) < 8:
                findings.append(
                    _finding(
                        f"rf_5ghz_min_power_{profile_name}",
                        "rf_profile",
                        "warning",
                        "warning",
                        "5 GHz minimum power is below the recommended floor.",
                        entity_type="rf_profile",
                        entity_id=str(profile_name),
                        observed=five.get("minPower"),
                        expected=">=8 dBm",
                    )
                )
            if five.get("rxsop") is None:
                findings.append(
                    _finding(
                        f"rf_5ghz_rxsop_unset_{profile_name}",
                        "rf_profile",
                        "warning",
                        "warning",
                        "5 GHz RX-SOP is not set.",
                        entity_type="rf_profile",
                        entity_id=str(profile_name),
                    )
                )
    else:
        findings.append(
            _finding(
                "rf_profile_not_available",
                "rf_profile",
                "manual_review",
                "info",
                "RF profile configuration is not available from the network payload returned here.",
            )
        )

    highest_clients, top_counts = _highest_clients_per_ap(clients)
    if highest_clients > 30:
        findings.append(
            _finding(
                "client_density_high",
                "capacity",
                "warning",
                "warning",
                "At least one AP exceeds the preferred client density threshold.",
                observed={"top_ap_client_counts": top_counts},
                expected="<=30 clients per AP",
            )
        )

    collapsed_utilization = collapse_channel_utilization(channel_utilization)
    for access_point in collapsed_utilization:
        worst_total = 0.0
        worst_non_wifi = 0.0
        worst_wifi = 0.0
        for radio in access_point.get("radios", {}).values():
            worst_total = max(worst_total, float(radio.get("avg_total") or 0))
            worst_non_wifi = max(worst_non_wifi, float(radio.get("avg_non_80211") or 0))
            worst_wifi = max(worst_wifi, float(radio.get("avg_80211") or 0))

        if worst_total > 30:
            findings.append(
                _finding(
                    f"channel_utilization_high_{access_point.get('serial')}",
                    "capacity",
                    "warning",
                    "warning",
                    "AP has average channel utilization above the recommended threshold.",
                    entity_type="device",
                    entity_id=access_point.get("serial"),
                    observed=round(worst_total, 1),
                    expected="<=30%",
                )
            )
        if worst_non_wifi >= 15 and worst_non_wifi > worst_wifi:
            findings.append(
                _finding(
                    f"non_wifi_interference_high_{access_point.get('serial')}",
                    "capacity",
                    "warning",
                    "warning",
                    "AP shows elevated non-802.11 interference relative to WiFi contention.",
                    entity_type="device",
                    entity_id=access_point.get("serial"),
                    observed={"avg_non_80211": round(worst_non_wifi, 1), "avg_80211": round(worst_wifi, 1)},
                )
            )
        elif worst_wifi >= 15 and worst_wifi >= worst_non_wifi:
            findings.append(
                _finding(
                    f"wifi_contention_high_{access_point.get('serial')}",
                    "capacity",
                    "warning",
                    "warning",
                    "AP shows elevated WiFi contention.",
                    entity_type="device",
                    entity_id=access_point.get("serial"),
                    observed={"avg_80211": round(worst_wifi, 1), "avg_non_80211": round(worst_non_wifi, 1)},
                )
            )

    for code, summary in [
        ("manual_channel_plan_review", "Channel plan validation is not API-checkable."),
        ("manual_gateway_mode_review", "Repeater or gateway mode validation is not API-checkable."),
        ("manual_poe_review", "PoE budget validation is not API-checkable."),
        ("manual_switch_trunk_review", "802.1Q switch-port validation is not API-checkable."),
        ("manual_antenna_review", "Antenna placement and ceiling-height validation is not API-checkable."),
        ("manual_site_survey_review", "RF site survey quality is not API-checkable."),
    ]:
        findings.append(_finding(code, "manual_review", "manual_review", "info", summary))

    findings.sort(
        key=lambda finding: (
            STATUS_RANK[finding.status],
            SEVERITY_RANK[finding.severity],
            finding.code,
        ),
        reverse=True,
    )
    return findings

from meraki_mcp.rules import evaluate_wireless_baseline


def test_wireless_baseline_returns_manual_review_and_actionable_findings():
    findings = evaluate_wireless_baseline(
        ssids=[
            {
                "number": 0,
                "name": "Corp",
                "enabled": True,
                "bandSelection": "Dual band operation",
                "defaultVlanId": 1,
                "ipAssignmentMode": "NAT mode",
                "perClientBandwidthLimitDown": 10000,
                "perClientBandwidthLimitUp": 10000,
                "speedBurst": {"enabled": False},
                "dot11w": {"enabled": False},
                "dot11r": {"enabled": False},
                "encryptionMode": "wpa",
            }
        ],
        rf_profiles=[
            {
                "name": "Default",
                "apBandSettings": {"bandSteeringEnabled": False},
                "twoFourGhzSettings": {
                    "channelWidth": "40",
                    "minBitrate": 1,
                    "minPower": 2,
                    "rxsop": None,
                },
                "fiveGhzSettings": {
                    "channelWidth": "80",
                    "minBitrate": 6,
                    "minPower": 2,
                    "rxsop": None,
                },
            }
        ],
        wireless_settings={},
        clients=[
            {"recentDeviceSerial": "Q2XX-1234-ABCD"} for _ in range(31)
        ],
        wireless_devices=[{"serial": "Q2XX-1234-ABCD"}],
        channel_utilization=[
            {
                "serial": "Q2XX-1234-ABCD",
                "wifi0": [
                    {"utilizationTotal": 45, "utilization80211": 10, "utilizationNon80211": 22}
                ],
            }
        ],
    )

    codes = {finding.code for finding in findings}

    assert "vlan1_in_use_ssid_0" in codes
    assert "internal_ssid_using_nat_ssid_0" in codes
    assert "manual_channel_plan_review" in codes

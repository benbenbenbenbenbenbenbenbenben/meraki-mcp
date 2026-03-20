from meraki_mcp.config import AppConfig, MerakiMode
from meraki_mcp.response import build_response
from meraki_mcp.sanitization import Sanitizer, build_stable_handle


def test_sanitizer_masks_sensitive_fields_and_aliases_names():
    config = AppConfig(
        mode=MerakiMode.DEMO,
        api_key="demo-key",
        preferred_organization_id=None,
        sanitize_local=False,
        alias_entity_names=True,
        default_top_n=5,
        tool_entity_limit=10,
        cache_ttl_seconds=300,
        http_host="0.0.0.0",
        http_port=8000,
        transport="streamable-http",
        log_level="INFO",
    )
    sanitizer = Sanitizer(config)

    payload = build_response(
        top_entities=[
            {
                "network_name": "HQ Wireless",
                "device_name": "AP-Lobby",
                "serial": "Q2XX-1234-ABCD",
                "lan_ip": "10.10.10.25",
                "mac": "aa:bb:cc:dd:ee:ff",
            }
        ]
    )

    sanitized = sanitizer.sanitize_tool_response(payload)
    entity = sanitized.top_entities[0]

    assert entity["network_name"].startswith("network-")
    assert entity["device_name"].startswith("device-")
    assert entity["serial"].endswith("ABCD")
    assert entity["lan_ip"] == "10.x.x.25"
    assert entity["mac"] == "xx:xx:xx:xx:ee:ff"


def test_stable_handles_are_deterministic():
    handle_a = build_stable_handle("device", "Q2XX-1234-ABCD")
    handle_b = build_stable_handle("device", "Q2XX-1234-ABCD")

    assert handle_a == handle_b
    assert handle_a.startswith("device_")

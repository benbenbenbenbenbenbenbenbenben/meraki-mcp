from meraki_mcp.sanitization import build_stable_handle
from meraki_mcp.tools.wifi import _resolve_client_id


def test_resolve_client_id_accepts_stable_handle():
    recent_clients = [
        {
            "mac": "aa:bb:cc:dd:ee:ff",
            "id": "k123",
            "ip": "10.0.0.7",
            "ssid": "Corp",
        }
    ]

    client_id, client = _resolve_client_id(
        build_stable_handle("client", "aa:bb:cc:dd:ee:ff"),
        recent_clients,
    )

    assert client_id == "aa:bb:cc:dd:ee:ff"
    assert client["ssid"] == "Corp"

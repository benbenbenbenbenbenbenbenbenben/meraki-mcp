from __future__ import annotations

from hashlib import sha1
import re
from typing import Any

from meraki_mcp.config import AppConfig
from meraki_mcp.response import ToolResponse

IP_KEYS = {
    "ip",
    "ip_address",
    "lan_ip",
    "public_ip",
    "gateway_ip",
    "client_ip",
    "dhcp_server",
}
MAC_KEYS = {"mac", "mac_address", "client_mac", "bssid"}
SERIAL_KEYS = {"serial", "device_serial", "ap_serial"}
NETWORK_NAME_KEYS = {"network_name"}
DEVICE_NAME_KEYS = {"device_name", "recent_device_name"}
SSID_NAME_KEYS = {"ssid_name"}
USERNAME_KEYS = {"username", "user_name", "owner_name", "owner", "login"}
DESCRIPTION_KEYS = {"description", "client_description", "notes", "note"}
CONTACT_KEYS = {"email", "phone", "alert_email", "alert_phone", "destination_email", "destination_phone"}
HOST_KEYS = {"radius_hostname", "radius_host", "radius_server", "server_name", "host_name"}

IPV4_PATTERN = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")
MAC_PATTERN = re.compile(r"^(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_PATTERN = re.compile(r"^[+()0-9\-\s]{7,}$")


def build_stable_handle(prefix: str, raw_value: str | None) -> str | None:
    if not raw_value:
        return None
    digest = sha1(raw_value.encode("utf-8")).hexdigest()[:10]
    return f"{prefix}_{digest}"


class Sanitizer:
    def __init__(self, config: AppConfig) -> None:
        self._config = config

    def sanitize_tool_response(self, payload: ToolResponse) -> ToolResponse:
        if not self._config.sanitization_enabled:
            return payload
        data = payload.model_dump(mode="python")
        sanitized = self._sanitize_value(data)
        return ToolResponse.model_validate(sanitized)

    def _sanitize_value(self, value: Any, key: str | None = None) -> Any:
        if isinstance(value, dict):
            return {item_key: self._sanitize_value(item_value, item_key) for item_key, item_value in value.items()}
        if isinstance(value, list):
            return [self._sanitize_value(item, key) for item in value]
        if not isinstance(value, str):
            return value

        normalized_key = (key or "").lower()
        if normalized_key in IP_KEYS or IPV4_PATTERN.match(value):
            return self._mask_ip(value)
        if normalized_key in MAC_KEYS or MAC_PATTERN.match(value):
            return self._mask_mac(value)
        if normalized_key in SERIAL_KEYS:
            return self._mask_serial(value)
        if self._config.alias_entity_names and normalized_key in NETWORK_NAME_KEYS:
            return self._alias(value, prefix="network")
        if self._config.alias_entity_names and normalized_key in DEVICE_NAME_KEYS:
            return self._alias(value, prefix="device")
        if self._config.alias_entity_names and normalized_key in SSID_NAME_KEYS:
            return self._alias(value, prefix="ssid")
        if normalized_key in USERNAME_KEYS:
            return self._alias(value, prefix="user")
        if normalized_key in DESCRIPTION_KEYS:
            return self._alias(value, prefix="text")
        if normalized_key in CONTACT_KEYS or EMAIL_PATTERN.match(value) or PHONE_PATTERN.match(value):
            return self._alias(value, prefix="contact")
        if normalized_key in HOST_KEYS:
            return self._alias(value, prefix="host")
        return value

    @staticmethod
    def _mask_ip(ip_address: str) -> str:
        if not IPV4_PATTERN.match(ip_address):
            return ip_address
        parts = ip_address.split(".")
        return f"{parts[0]}.x.x.{parts[-1]}"

    @staticmethod
    def _mask_mac(mac_address: str) -> str:
        if not MAC_PATTERN.match(mac_address):
            return mac_address
        segments = mac_address.split(":")
        return "xx:xx:xx:xx:" + ":".join(segment.lower() for segment in segments[-2:])

    @staticmethod
    def _mask_serial(serial: str) -> str:
        if len(serial) <= 4:
            return "*" * len(serial)
        return "*" * (len(serial) - 4) + serial[-4:]

    @staticmethod
    def _alias(value: str, *, prefix: str) -> str:
        digest = sha1(value.encode("utf-8")).hexdigest()[:8]
        return f"{prefix}-{digest}"

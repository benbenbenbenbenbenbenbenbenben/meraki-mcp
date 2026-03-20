from __future__ import annotations

import os
from dataclasses import dataclass
from enum import StrEnum

from dotenv import load_dotenv


class MerakiMode(StrEnum):
    LOCAL = "local"
    DEMO = "demo"


def _read_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _read_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    return int(raw)


@dataclass(frozen=True, slots=True)
class AppConfig:
    mode: MerakiMode
    api_key: str
    preferred_organization_id: str | None
    sanitize_local: bool
    alias_entity_names: bool
    default_top_n: int
    tool_entity_limit: int
    cache_ttl_seconds: int
    http_host: str
    http_port: int
    transport: str
    log_level: str

    @property
    def sanitization_enabled(self) -> bool:
        return self.mode is MerakiMode.DEMO or self.sanitize_local

    @classmethod
    def from_env(cls) -> "AppConfig":
        load_dotenv()
        mode = MerakiMode(os.getenv("MERAKI_MODE", MerakiMode.LOCAL.value).strip().lower())
        api_key = cls._read_api_key(mode)
        return cls(
            mode=mode,
            api_key=api_key,
            preferred_organization_id=os.getenv("MERAKI_ORGANIZATION_ID") or None,
            sanitize_local=_read_bool("MERAKI_SANITIZE_LOCAL", False),
            alias_entity_names=_read_bool("MERAKI_ALIAS_ENTITY_NAMES", mode is MerakiMode.DEMO),
            default_top_n=_read_int("MERAKI_TOP_N", 5),
            tool_entity_limit=_read_int("MERAKI_TOOL_ENTITY_LIMIT", 10),
            cache_ttl_seconds=_read_int("MERAKI_CACHE_TTL_SECONDS", 300),
            http_host=os.getenv("MERAKI_HTTP_HOST", "127.0.0.1"),
            http_port=_read_int("MERAKI_HTTP_PORT", 8000),
            transport=os.getenv("MCP_TRANSPORT", "streamable-http"),
            log_level=os.getenv("MERAKI_LOG_LEVEL", "INFO").upper(),
        )

    @staticmethod
    def _read_api_key(mode: MerakiMode) -> str:
        if mode is MerakiMode.DEMO:
            api_key = os.getenv("DEMO_MERAKI_API_KEY")
            if not api_key:
                raise ValueError("DEMO_MERAKI_API_KEY is required when MERAKI_MODE=demo.")
            return api_key

        api_key = os.getenv("MERAKI_API_KEY") or os.getenv("MERAKI_DASHBOARD_API_KEY")
        if not api_key:
            raise ValueError(
                "MERAKI_API_KEY is required when MERAKI_MODE=local. "
                "MERAKI_DASHBOARD_API_KEY is also supported."
            )
        return api_key

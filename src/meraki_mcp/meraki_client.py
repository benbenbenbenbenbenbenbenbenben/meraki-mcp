from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from time import monotonic
from typing import Any

import meraki

from meraki_mcp.config import AppConfig


@dataclass(slots=True)
class OrganizationSelection:
    organization_id: str
    organization_name: str | None = None


@dataclass(slots=True)
class NetworkSelection:
    organization_id: str
    organization_name: str | None
    network_id: str
    network_name: str | None
    product_types: list[str] = field(default_factory=list)


@dataclass(slots=True)
class CacheEntry:
    value: Any
    expires_at: float


class MerakiDashboardClient:
    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._cache_ttl_seconds = max(0, config.cache_ttl_seconds)
        self._cache: dict[tuple[Any, ...], CacheEntry] = {}
        self._now: Callable[[], float] = monotonic
        self._dashboard = meraki.DashboardAPI(
            api_key=config.api_key,
            suppress_logging=True,
            print_console=False,
            output_log=False,
            caller="MerakiMCP OpenAI",
            wait_on_rate_limit=True,
            maximum_retries=2,
        )

    def get_organizations(self) -> list[dict[str, Any]]:
        return self._get_cached_value(
            ("organizations",),
            self._dashboard.organizations.getOrganizations,
            cacheable=True,
        )

    def resolve_organization(self, organization_id: str | None) -> OrganizationSelection:
        configured_id = self._config.preferred_organization_id
        if organization_id and configured_id and organization_id == configured_id:
            return OrganizationSelection(organization_id=organization_id)

        if organization_id is None and configured_id:
            return OrganizationSelection(organization_id=configured_id)

        organizations = self.get_organizations()
        if organization_id:
            for organization in organizations:
                if organization.get("id") == organization_id:
                    return OrganizationSelection(
                        organization_id=organization_id,
                        organization_name=organization.get("name"),
                    )
            raise ValueError(f"Organization '{organization_id}' is not accessible with the current API key.")

        if len(organizations) == 1:
            organization = organizations[0]
            return OrganizationSelection(
                organization_id=organization["id"],
                organization_name=organization.get("name"),
            )

        raise ValueError(
            "organization_id is required when the API key has access to multiple organizations."
        )

    def resolve_default_organization(self) -> OrganizationSelection:
        organizations = self.get_organizations()
        if not organizations:
            raise ValueError("No organizations are accessible with the current API key.")

        selected = sorted(
            organizations,
            key=lambda organization: (
                organization.get("name", "").lower(),
                organization.get("id", ""),
            ),
        )[0]
        return OrganizationSelection(
            organization_id=selected["id"],
            organization_name=selected.get("name"),
        )

    def get_organization_networks(self, organization_id: str) -> list[dict[str, Any]]:
        return self._get_cached_value(
            ("organization_networks", organization_id),
            lambda: self._dashboard.organizations.getOrganizationNetworks(
                organization_id,
                total_pages="all",
            ),
            cacheable=True,
        )

    def resolve_network(
        self,
        network_id: str,
        organization_id: str | None = None,
    ) -> NetworkSelection:
        configured_id = self._config.preferred_organization_id
        if organization_id:
            organization = self.resolve_organization(organization_id)
            networks = self.get_organization_networks(organization.organization_id)
            for network in networks:
                if network.get("id") == network_id:
                    return NetworkSelection(
                        organization_id=organization.organization_id,
                        organization_name=organization.organization_name,
                        network_id=network_id,
                        network_name=network.get("name"),
                        product_types=list(network.get("productTypes", [])),
                    )
            raise ValueError(f"Network '{network_id}' is not accessible in organization '{organization_id}'.")

        if configured_id:
            networks = self.get_organization_networks(configured_id)
            for network in networks:
                if network.get("id") == network_id:
                    return NetworkSelection(
                        organization_id=configured_id,
                        organization_name=None,
                        network_id=network_id,
                        network_name=network.get("name"),
                        product_types=list(network.get("productTypes", [])),
                    )

        for organization in self.get_organizations():
            networks = self.get_organization_networks(organization["id"])
            for network in networks:
                if network.get("id") == network_id:
                    return NetworkSelection(
                        organization_id=organization["id"],
                        organization_name=organization.get("name"),
                        network_id=network_id,
                        network_name=network.get("name"),
                        product_types=list(network.get("productTypes", [])),
                    )

        raise ValueError(f"Network '{network_id}' is not accessible with the current API key.")

    def resolve_network_by_name(
        self,
        network_name: str,
        organization_id: str | None = None,
    ) -> NetworkSelection:
        normalized_name = network_name.strip().casefold()
        if not normalized_name:
            raise ValueError("network_name is required.")

        if organization_id:
            organization = self.resolve_organization(organization_id)
            return self._select_network_by_name(
                self.get_organization_networks(organization.organization_id),
                network_name=network_name,
                organization_id=organization.organization_id,
                organization_name=organization.organization_name,
            )

        configured_id = self._config.preferred_organization_id
        if configured_id:
            return self._select_network_by_name(
                self.get_organization_networks(configured_id),
                network_name=network_name,
                organization_id=configured_id,
                organization_name=None,
            )

        matches: list[NetworkSelection] = []
        for organization in self.get_organizations():
            try:
                matches.append(
                    self._select_network_by_name(
                        self.get_organization_networks(organization["id"]),
                        network_name=network_name,
                        organization_id=organization["id"],
                        organization_name=organization.get("name"),
                    )
                )
            except ValueError:
                continue

        if not matches:
            raise ValueError(f"Network '{network_name}' is not accessible with the current API key.")
        if len(matches) > 1:
            raise ValueError(
                f"Network name '{network_name}' matches multiple accessible networks. Use network_id instead."
            )
        return matches[0]

    def get_organization_devices(
        self,
        organization_id: str,
        *,
        network_ids: list[str] | None = None,
        product_types: list[str] | None = None,
        serials: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        kwargs: dict[str, Any] = {"total_pages": "all"}
        if network_ids:
            kwargs["networkIds"] = network_ids
        if product_types:
            kwargs["productTypes"] = product_types
        if serials:
            kwargs["serials"] = serials
        return self._dashboard.organizations.getOrganizationDevices(organization_id, **kwargs)

    def get_organization_devices_availabilities(
        self,
        organization_id: str,
        *,
        network_ids: list[str] | None = None,
        product_types: list[str] | None = None,
        serials: list[str] | None = None,
        statuses: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        kwargs: dict[str, Any] = {"total_pages": "all"}
        if network_ids:
            kwargs["networkIds"] = network_ids
        if product_types:
            kwargs["productTypes"] = product_types
        if serials:
            kwargs["serials"] = serials
        if statuses:
            kwargs["statuses"] = statuses
        return self._dashboard.organizations.getOrganizationDevicesAvailabilities(organization_id, **kwargs)

    def get_organization_devices_availabilities_change_history(
        self,
        organization_id: str,
        *,
        network_ids: list[str] | None = None,
        product_types: list[str] | None = None,
        serials: list[str] | None = None,
        timespan: int | None = None,
    ) -> list[dict[str, Any]]:
        kwargs: dict[str, Any] = {"total_pages": "all"}
        if network_ids:
            kwargs["networkIds"] = network_ids
        if product_types:
            kwargs["productTypes"] = product_types
        if serials:
            kwargs["serials"] = serials
        if timespan is not None:
            kwargs["timespan"] = timespan
        return self._dashboard.organizations.getOrganizationDevicesAvailabilitiesChangeHistory(
            organization_id,
            **kwargs,
        )

    def get_organization_devices_uplinks_loss_and_latency(
        self,
        organization_id: str,
        *,
        timespan: int = 300,
        uplink: str | None = None,
        ip: str | None = None,
    ) -> list[dict[str, Any]]:
        kwargs: dict[str, Any] = {"timespan": timespan}
        if uplink:
            kwargs["uplink"] = uplink
        if ip:
            kwargs["ip"] = ip
        return self._dashboard.organizations.getOrganizationDevicesUplinksLossAndLatency(
            organization_id,
            **kwargs,
        )

    def get_network_clients(self, network_id: str, *, timespan: int = 3600) -> list[dict[str, Any]]:
        return self._dashboard.networks.getNetworkClients(network_id, timespan=timespan)

    def get_device_loss_and_latency_history(
        self,
        serial: str,
        ip: str,
        *,
        timespan: int = 86400,
        resolution: int = 60,
        uplink: str | None = None,
    ) -> list[dict[str, Any]]:
        kwargs: dict[str, Any] = {
            "timespan": timespan,
            "resolution": resolution,
        }
        if uplink:
            kwargs["uplink"] = uplink
        return self._dashboard.devices.getDeviceLossAndLatencyHistory(
            serial,
            ip,
            **kwargs,
        )

    def get_network_wireless_settings(self, network_id: str) -> dict[str, Any]:
        return self._get_cached_value(
            ("network_wireless_settings", network_id),
            lambda: self._dashboard.wireless.getNetworkWirelessSettings(network_id),
            cacheable=True,
        )

    def get_network_wireless_ssids(self, network_id: str) -> list[dict[str, Any]]:
        return self._get_cached_value(
            ("network_wireless_ssids", network_id),
            lambda: self._dashboard.wireless.getNetworkWirelessSsids(network_id),
            cacheable=True,
        )

    def get_network_wireless_rf_profiles(self, network_id: str) -> list[dict[str, Any]]:
        return self._get_cached_value(
            ("network_wireless_rf_profiles", network_id),
            lambda: self._dashboard.wireless.getNetworkWirelessRfProfiles(network_id),
            cacheable=True,
        )

    def get_network_network_health_channel_utilization(
        self,
        network_id: str,
        *,
        timespan: int = 86400,
        resolution: int = 600,
    ) -> list[dict[str, Any]]:
        return self._dashboard.networks.getNetworkNetworkHealthChannelUtilization(
            network_id,
            timespan=timespan,
            resolution=resolution,
            total_pages="all",
        )

    def get_network_wireless_connection_stats(
        self,
        network_id: str,
        *,
        timespan: int,
    ) -> dict[str, Any]:
        return self._dashboard.wireless.getNetworkWirelessConnectionStats(
            network_id,
            timespan=timespan,
        )

    def get_network_wireless_devices_connection_stats(
        self,
        network_id: str,
        *,
        timespan: int,
    ) -> list[dict[str, Any]]:
        return self._dashboard.wireless.getNetworkWirelessDevicesConnectionStats(
            network_id,
            timespan=timespan,
        )

    def get_network_wireless_clients_connection_stats(
        self,
        network_id: str,
        *,
        timespan: int,
    ) -> list[dict[str, Any]]:
        return self._dashboard.wireless.getNetworkWirelessClientsConnectionStats(
            network_id,
            timespan=timespan,
        )

    def get_network_wireless_failed_connections(
        self,
        network_id: str,
        *,
        timespan: int,
        serial: str | None = None,
        client_id: str | None = None,
    ) -> list[dict[str, Any]]:
        kwargs: dict[str, Any] = {"timespan": timespan}
        if serial:
            kwargs["serial"] = serial
        if client_id:
            kwargs["clientId"] = client_id
        return self._dashboard.wireless.getNetworkWirelessFailedConnections(network_id, **kwargs)

    def get_network_wireless_latency_history(
        self,
        network_id: str,
        *,
        timespan: int,
        resolution: int = 3600,
    ) -> list[dict[str, Any]]:
        return self._dashboard.wireless.getNetworkWirelessLatencyHistory(
            network_id,
            timespan=timespan,
            resolution=resolution,
        )

    def get_network_wireless_devices_latency_stats(
        self,
        network_id: str,
        *,
        timespan: int,
        fields: str = "avg,rawDistribution",
    ) -> list[dict[str, Any]]:
        return self._dashboard.wireless.getNetworkWirelessDevicesLatencyStats(
            network_id,
            timespan=timespan,
            fields=fields,
        )

    def get_network_wireless_client_connection_stats(
        self,
        network_id: str,
        client_id: str,
        *,
        timespan: int,
    ) -> dict[str, Any]:
        return self._dashboard.wireless.getNetworkWirelessClientConnectionStats(
            network_id,
            client_id,
            timespan=timespan,
        )

    def get_network_wireless_client_connectivity_events(
        self,
        network_id: str,
        client_id: str,
        *,
        timespan: int,
        included_severities: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        kwargs: dict[str, Any] = {
            "timespan": timespan,
            "sortOrder": "descending",
            "total_pages": "all",
        }
        if included_severities:
            kwargs["includedSeverities"] = included_severities
        return self._dashboard.wireless.getNetworkWirelessClientConnectivityEvents(
            network_id,
            client_id,
            **kwargs,
        )

    def get_network_wireless_client_latency_history(
        self,
        network_id: str,
        client_id: str,
        *,
        timespan: int,
        resolution: int = 86400,
    ) -> list[dict[str, Any]]:
        return self._dashboard.wireless.getNetworkWirelessClientLatencyHistory(
            network_id,
            client_id,
            timespan=timespan,
            resolution=resolution,
        )

    def _get_cached_value(
        self,
        key: tuple[Any, ...],
        fetcher: Callable[[], Any],
        *,
        cacheable: bool,
    ) -> Any:
        if not cacheable or self._cache_ttl_seconds <= 0:
            return fetcher()

        now = self._now()
        entry = self._cache.get(key)
        if entry and entry.expires_at > now:
            return entry.value

        value = fetcher()
        self._cache[key] = CacheEntry(
            value=value,
            expires_at=now + self._cache_ttl_seconds,
        )
        return value

    def _select_network_by_name(
        self,
        networks: list[dict[str, Any]],
        *,
        network_name: str,
        organization_id: str,
        organization_name: str | None,
    ) -> NetworkSelection:
        normalized_name = network_name.strip().casefold()
        exact_matches = [
            network for network in networks if str(network.get("name") or "").strip().casefold() == normalized_name
        ]
        partial_matches = [
            network for network in networks if normalized_name in str(network.get("name") or "").strip().casefold()
        ]
        matches = exact_matches or partial_matches
        if not matches:
            raise ValueError(f"Network '{network_name}' is not accessible in organization '{organization_id}'.")
        if len(matches) > 1:
            raise ValueError(
                f"Network name '{network_name}' matches multiple networks in organization '{organization_id}'."
            )

        selected = matches[0]
        return NetworkSelection(
            organization_id=organization_id,
            organization_name=organization_name,
            network_id=selected["id"],
            network_name=selected.get("name"),
            product_types=list(selected.get("productTypes", [])),
        )

from __future__ import annotations

from types import SimpleNamespace

from meraki_mcp.config import AppConfig, MerakiMode
from meraki_mcp.meraki_client import MerakiDashboardClient


def build_config(
    *,
    preferred_organization_id: str | None = None,
    cache_ttl_seconds: int = 300,
) -> AppConfig:
    return AppConfig(
        mode=MerakiMode.LOCAL,
        api_key="demo",
        preferred_organization_id=preferred_organization_id,
        sanitize_local=False,
        alias_entity_names=False,
        default_top_n=5,
        tool_entity_limit=10,
        cache_ttl_seconds=cache_ttl_seconds,
        http_host="0.0.0.0",
        http_port=8000,
        transport="streamable-http",
        log_level="INFO",
    )


def test_resolve_organization_uses_configured_org_id_without_fetching_orgs():
    client = object.__new__(MerakiDashboardClient)
    client._config = build_config(preferred_organization_id="org-1")
    client._cache_ttl_seconds = 300
    client._cache = {}
    client._now = lambda: 0.0
    client._dashboard = SimpleNamespace(
        organizations=SimpleNamespace(
            getOrganizations=lambda: (_ for _ in ()).throw(AssertionError("should not fetch organizations"))
        )
    )

    organization = client.resolve_organization(None)

    assert organization.organization_id == "org-1"
    assert organization.organization_name is None


def test_get_organizations_uses_ttl_cache():
    calls = {"count": 0}

    def fetch_organizations():
        calls["count"] += 1
        return [{"id": "org-1", "name": "Demo Org"}]

    client = object.__new__(MerakiDashboardClient)
    client._config = build_config()
    client._cache_ttl_seconds = 300
    client._cache = {}
    now = {"value": 100.0}
    client._now = lambda: now["value"]
    client._dashboard = SimpleNamespace(
        organizations=SimpleNamespace(getOrganizations=fetch_organizations)
    )

    first = client.get_organizations()
    second = client.get_organizations()
    now["value"] = 401.0
    third = client.get_organizations()

    assert first == second == third
    assert calls["count"] == 2


def test_get_organization_networks_uses_ttl_cache_per_org():
    calls = {"count": 0}

    def fetch_networks(organization_id, *, total_pages):
        assert total_pages == "all"
        calls["count"] += 1
        return [{"id": f"net-{organization_id}", "name": f"Network {organization_id}"}]

    client = object.__new__(MerakiDashboardClient)
    client._config = build_config()
    client._cache_ttl_seconds = 300
    client._cache = {}
    now = {"value": 10.0}
    client._now = lambda: now["value"]
    client._dashboard = SimpleNamespace(
        organizations=SimpleNamespace(getOrganizationNetworks=fetch_networks)
    )

    org_1_first = client.get_organization_networks("org-1")
    org_1_second = client.get_organization_networks("org-1")
    org_2 = client.get_organization_networks("org-2")
    now["value"] = 311.0
    org_1_third = client.get_organization_networks("org-1")

    assert org_1_first == org_1_second == org_1_third
    assert org_2 == [{"id": "net-org-2", "name": "Network org-2"}]
    assert calls["count"] == 3

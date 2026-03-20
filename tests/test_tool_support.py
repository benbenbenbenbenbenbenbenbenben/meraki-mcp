from meraki_mcp.config import AppConfig, MerakiMode
from meraki_mcp.tool_support import resolve_organization_or_prompt


class MultiOrgDashboard:
    def resolve_organization(self, organization_id):
        raise ValueError("organization_id is required when the API key has access to multiple organizations.")

    def get_organizations(self):
        return [
            {"id": "org-2", "name": "Zulu Org"},
            {"id": "org-1", "name": "Alpha Org"},
        ]


def build_config() -> AppConfig:
    return AppConfig(
        mode=MerakiMode.LOCAL,
        api_key="demo",
        preferred_organization_id=None,
        sanitize_local=False,
        alias_entity_names=False,
        default_top_n=5,
        tool_entity_limit=10,
        cache_ttl_seconds=300,
        http_host="0.0.0.0",
        http_port=8000,
        transport="streamable-http",
        log_level="INFO",
    )


def test_resolve_organization_or_prompt_returns_org_list_payload():
    result = resolve_organization_or_prompt(
        build_config(),
        MultiOrgDashboard(),
        None,
    )

    assert result.metrics["total_organizations"] == 2
    assert result.top_entities[0]["organization_name"] == "Alpha Org"

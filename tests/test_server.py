from meraki_mcp.config import AppConfig, MerakiMode
from meraki_mcp.tool_support import AppContext


class DummyDashboard:
    pass


class DummySanitizer:
    pass


def build_app_context(preferred_organization_id: str | None) -> AppContext:
    return AppContext(
        config=AppConfig(
            mode=MerakiMode.LOCAL,
            api_key="demo",
            preferred_organization_id=preferred_organization_id,
            sanitize_local=False,
            alias_entity_names=False,
            default_top_n=5,
            tool_entity_limit=10,
            cache_ttl_seconds=300,
            http_host="0.0.0.0",
            http_port=8000,
            transport="streamable-http",
            log_level="INFO",
        ),
        dashboard=DummyDashboard(),
        sanitizer=DummySanitizer(),
    )


def test_build_app_context_keeps_preferred_organization_id():
    app_context = build_app_context("org-env")

    assert app_context.config.preferred_organization_id == "org-env"
